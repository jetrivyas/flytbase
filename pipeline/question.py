from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from pipeline.perception import COLOR_MAP, TYPE_SYNONYMS, ZONE_ALIASES, without_car_park

VEHICLES: tuple[str, ...] = ("truck", "van", "car", "bus")

# First match wins, so the most specific intents come first.
INTENTS: tuple[tuple[str, str], ...] = (
    ("actions", r"\b(should i|what do i do|recommend\w*|next step|action)\b"),
    ("visits", r"\b(how many times|how often|visits?|entered|enter|re-?enter\w*|twice|repeat\w*|came back|return\w*)\b"),
    ("alerts", r"\b(alerts?|why|alarm\w*|incident\w*|threat\w*|suspicious|unusual|urgent|loiter\w*|hazard\w*|emergenc\w*|conflict\w*|wrong)\b"),
    ("summary", r"\b(summar\w+|overview|what happened|recap|brief me)\b"),
    ("objects", r"\b(what objects|which objects|how many|count|list|what vehicles|what was seen|what did you see|who)\b"),
)
NAMED_TIMES: tuple[tuple[str, int, int], ...] = (
    ("after midnight", 0, 6 * 60 - 1),
    ("midnight", 23 * 60 + 30, 59),
    ("overnight", 19 * 60, 6 * 60 - 1),
    ("at night", 19 * 60, 6 * 60 - 1),
    ("tonight", 19 * 60, 6 * 60 - 1),
    ("after hours", 19 * 60, 8 * 60 - 1),
    ("morning", 6 * 60, 12 * 60 - 1),
    ("noon", 12 * 60, 13 * 60 - 1),
    ("afternoon", 12 * 60, 17 * 60 - 1),
    ("evening", 17 * 60, 20 * 60 - 1),
)
CLOCK = r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?"


@dataclass(frozen=True)
class Plan:
    """What the question asks for: one intent plus structured filters for the index."""

    intent: str
    types: tuple[str, ...] = ()
    color: str | None = None
    zone: str | None = None
    minutes: tuple[int, int] | None = None  # minutes of the day; may wrap past midnight
    words: tuple[str, ...] = field(default=())

    @property
    def has_filters(self) -> bool:
        return bool(self.types or self.color or self.zone or self.minutes)


def in_window(minute: int, window: tuple[int, int]) -> bool:
    start, end = window
    return start <= minute <= end if start <= end else minute >= start or minute <= end


def _has(text: str, term: str) -> bool:
    return re.search(rf"\b{re.escape(term)}s?\b", text) is not None


def _clock(hour: str, minute: str | None, half: str | None) -> int | None:
    h, m = int(hour), int(minute or 0)
    if half == "pm" and h < 12:
        h += 12
    if half == "am" and h == 12:
        h = 0
    return h * 60 + m if h < 24 and m < 60 else None


def _parse_window(text: str) -> tuple[int, int] | None:
    between = re.search(rf"\b(?:between|from)\s+{CLOCK}\s+(?:and|to|until)\s+{CLOCK}", text)
    if between:
        g = between.groups()
        start, end = _clock(g[0], g[1], g[2] or g[5]), _clock(g[3], g[4], g[5])
        return (start, end) if start is not None and end is not None else None
    for name, start, end in NAMED_TIMES:
        if name in text:
            return start, end
    single = re.search(rf"\b(after|since|before|until|at|around)\s+{CLOCK}\b", text)
    if not single:
        return None
    moment = _clock(single[2], single[3], single[4])
    if moment is None:
        return None
    if single[1] in {"after", "since"}:
        return moment, 24 * 60 - 1
    if single[1] in {"before", "until"}:
        return 0, moment
    return (moment - 5) % 1440, (moment + 5) % 1440


def parse_question(question: str, previous: Plan | None = None) -> Plan:
    """Turn a question into a plan. "What about the car park?" keeps the previous question's filters."""
    text = question.lower().strip()
    subject = without_car_park(text)
    types = [t for t, terms in TYPE_SYNONYMS.items() if any(_has(subject, term) for term in terms)]
    if re.search(r"\bpeople\b|\banyone\b|\banybody\b", text) and "person" not in types:
        types.append("person")
    if re.search(r"\bvehicles?\b", text):
        types.extend(t for t in VEHICLES if t not in types)
    zone = next((z for z, names in ZONE_ALIASES.items() if any(_has(text, n) for n in names)), None)
    if zone is None and _has(text, "gate"):
        zone = "main_gate"
    intent = next((name for name, pattern in INTENTS if re.search(pattern, text)), "search")
    plan = Plan(
        intent=intent,
        types=tuple(types),
        color=next((norm for term, norm in COLOR_MAP.items() if _has(text, term)), None),
        zone=zone,
        minutes=_parse_window(text),
        words=tuple(re.findall(r"[a-z0-9]+", text)),
    )
    if previous and re.match(r"(and|what about|how about|only|just)\b", text):
        plan = replace(
            plan,
            intent=previous.intent if intent == "search" else intent,
            types=plan.types or previous.types,
            color=plan.color or previous.color,
            zone=plan.zone or previous.zone,
            minutes=plan.minutes or previous.minutes,
        )
    return plan
