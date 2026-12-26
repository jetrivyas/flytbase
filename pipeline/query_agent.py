from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from collections import Counter
from typing import Any

from pipeline.caption import join_list, peak_in_view, plural
from pipeline.question import Plan, in_window, parse_question
from storage.db import Database
from storage.index import FrameIndex

SEVERITY_ORDER = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1, "INFO": 0}
MAX_CITED = 12


def entity_label(ent: dict[str, Any]) -> str:
    """Name an entity the way a guard would: 'blue Ford F150', 'person in dark hoodie'."""
    attrs = ent.get("attrs", {})
    named = [attrs.get("color", ""), attrs.get("make", ""), attrs.get("model", "")]
    if not attrs.get("model"):
        named.append(ent["canonical_type"])
    label = " ".join(p for p in named if p)
    if attrs.get("clothing"):
        label += f" in {attrs['clothing']}"
    if attrs.get("plate"):
        label += f" [{attrs['plate']}]"
    return label


def _minute_of_day(ts: str) -> int:
    return int(ts[11:13]) * 60 + int(ts[14:16])


def _place(zone: str) -> str:
    return zone.replace("_", " ")


class QueryAgent:
    """Answers follow-up questions in three steps: plan the lookup, run it on the index, phrase the result.

    The facts always come from SQLite. Gemini may only reword them, and its wording is thrown away
    if it contains a number that the facts do not.
    """

    def __init__(
        self,
        db: Database,
        index: FrameIndex,
        property_tz: str = "Asia/Kolkata",
        api_key: str | None = None,
        model: str | None = None,
        timeout_s: float = 8.0,
    ) -> None:
        self.db = db
        self.index = index
        self.property_tz = property_tz
        self.api_key = os.environ.get("GEMINI_API_KEY", "").strip() if api_key is None else api_key.strip()
        self.model = model or os.environ.get("GEMINI_MODEL", "gemini-3.1-flash-lite")
        self.timeout_s = timeout_s
        self.previous_plan: Plan | None = None

    def answer(self, question: str) -> dict[str, Any]:
        question = question.strip()
        plan = parse_question(question, self.previous_plan)
        self.previous_plan = plan
        handler = {
            "actions": self._answer_alerts,
            "alerts": self._answer_alerts,
            "visits": self._answer_visits,
            "summary": self._answer_objects,
            "objects": self._answer_objects,
        }.get(plan.intent, self._answer_search)
        facts, cited, tools = handler(plan, question)
        cited = list(dict.fromkeys(cited))[:MAX_CITED]
        text, mode = self.phrase(question, facts)
        return {
            "answer": text,
            "cited_frame_ids": cited,
            "tools_used": ["stats", *tools],
            "plan": {
                "intent": plan.intent,
                "types": list(plan.types),
                "color": plan.color,
                "zone": plan.zone,
                "minutes": list(plan.minutes) if plan.minutes else None,
            },
            "mode": mode,
            "context_tokens_est": max(1, len(facts) // 4),
        }

    def _scope(self, plan: Plan) -> str:
        """Say which filters were applied, so a narrow answer is never mistaken for a complete one."""
        parts = []
        if plan.zone:
            parts.append(f"at the {_place(plan.zone)}")
        if plan.minutes:
            start, end = plan.minutes
            parts.append(f"between {start // 60:02d}:{start % 60:02d} and {end // 60:02d}:{end % 60:02d}")
        return " ".join(["", *parts])

    def _answer_alerts(self, plan: Plan, _: str) -> tuple[str, list[int], list[str]]:
        entities = {e["entity_id"]: e for e in self.db.fetch_entities()}
        alerts = [
            a
            for a in self.db.fetch_alerts()
            if (not plan.zone or a["zone"] == plan.zone)
            and (not plan.minutes or in_window(_minute_of_day(a["ts"]), plan.minutes))
            and (not plan.types or a["entity_id"] not in entities or entities[a["entity_id"]]["canonical_type"] in plan.types)
        ]
        # "Why did the loitering alert fire?" is about one rule, not all of them.
        named = [a for a in alerts if any(len(w) > 3 and a["rule_id"].lower().startswith(w[:6]) for w in plan.words)]
        alerts = named or alerts
        if not alerts:
            return f"No alerts were raised{self._scope(plan)} in {self.db.count_frames()} indexed frames.", [], ["alerts"]
        alerts.sort(key=lambda a: -SEVERITY_ORDER.get(a["severity"], 0))
        lines, cited = [], []
        for a in alerts[:4]:
            frames = [int(x) for x in a["evidence_frame_ids"]]
            cited.extend(frames[:4])
            if plan.intent == "actions":
                lines.append(f"{len(lines) + 1}. {a['recommended_action']} ({a['severity']}: {a['explanation']})")
            else:
                lines.append(f"{a['severity']} {a['rule_id']}: {a['explanation']} Recommended: {a['recommended_action']}")
        more = f" {len(alerts) - 4} lower-priority alert(s) not listed." if len(alerts) > 4 else ""
        intro = "1 alert" if len(alerts) == 1 else f"{len(alerts)} alerts, most serious first"
        return f"{intro}{self._scope(plan)}.\n" + "\n".join(lines) + more, cited, ["alerts"]

    def _matching_entities(self, plan: Plan) -> list[dict[str, Any]]:
        entities = [
            e
            for e in self.db.fetch_entities()
            if (not plan.types or e["canonical_type"] in plan.types)
            and (not plan.color or e["attrs"].get("color") == plan.color)
        ]
        names = [e for e in entities if any(str(e["attrs"].get(k, "-")).lower() in plan.words for k in ("model", "make"))]
        return names or entities

    def _answer_visits(self, plan: Plan, _: str) -> tuple[str, list[int], list[str]]:
        entities = self._matching_entities(plan)
        if not entities:
            return "No tracked person or vehicle matches that description.", [], ["entities", "visits"]
        if len(entities) > 6:
            repeat = [e for e in entities if len(self.db.fetch_visits(e["entity_id"])) > 1]
            if not repeat:
                return (
                    f"{len(entities)} matching entities were tracked and none of them came back for a second visit.",
                    [],
                    ["entities", "visits"],
                )
            entities = repeat[:6]
        lines, cited = [], []
        for ent in entities:
            visits = self.db.fetch_visits(entity_id=ent["entity_id"])
            cited.extend(int(s["frame_id"]) for s in self.db.fetch_sightings(ent["entity_id"])[:6])
            arrivals = join_list([f"{v['enter_ts'][11:16]} at the {_place(v['zones'][0])}" for v in visits])
            label = entity_label(ent)
            lines.append(f"{label[0].upper()}{label[1:]}: {len(visits)} visit{'s' if len(visits) != 1 else ''} ({arrivals}).")
        return "\n".join(lines), cited, ["entities", "visits"]

    def _answer_objects(self, plan: Plan, _: str) -> tuple[str, list[int], list[str]]:
        frames = self._filtered_frames(plan)
        seen: dict[str, dict[str, Any]] = {}
        first_frame: dict[str, int] = {}
        for frame in frames:
            for det in frame["detections"]:
                if self._detection_matches(det, plan):
                    seen.setdefault(det["entity_id"], det)
                    first_frame.setdefault(det["entity_id"], int(frame["frame_id"]))
        if not seen:
            return f"Nothing matching that was seen{self._scope(plan)}.", [], ["entities", "frames"]
        span = f"{self._scope(plan)} across {len(frames)} indexed frame{'s' if len(frames) != 1 else ''}"
        counts = Counter(d["canonical_type"] for d in seen.values())
        listing = join_list([f"{n} {plural(k, n)}" for k, n in counts.most_common()])
        if any(d["track_id"] for d in seen.values()):
            matching = [{"detections": [d for d in f["detections"] if self._detection_matches(d, plan)]} for f in frames]
            peak = join_list([f"{n} {plural(k, n)}" for k, n in peak_in_view(matching).most_common()])
            text = f"Up to {peak} in view at once{span}. The tracker followed {listing}; one lost and found again counts twice."
        else:
            text = f"{listing} seen{span}."
        labels = Counter(entity_label(d) for d in seen.values() if d["attrs"])
        if labels:
            text += " Described as: " + ", ".join(f"{n} x {k}" if n > 1 else k for k, n in labels.most_common(8)) + "."
        if plan.intent == "summary":
            alerts = [
                a
                for a in self.db.fetch_alerts()
                if (not plan.zone or a["zone"] == plan.zone)
                and (not plan.minutes or in_window(_minute_of_day(a["ts"]), plan.minutes))
            ]
            text += f" {len(alerts)} alert{'s' if len(alerts) != 1 else ''} raised."
        return text, list(first_frame.values()), ["entities", "frames"]

    def _answer_search(self, plan: Plan, question: str) -> tuple[str, list[int], list[str]]:
        if plan.has_filters:
            frames, tool = self._filtered_frames(plan), "frames(filters)"
        else:
            frames, tool = self.index.search(question, k=10, mode="expanded"), "search(full text)"
        if not frames:
            return f"No indexed frame matches that{self._scope(plan)}.", [], [tool]
        lines = [f"#{f['frame_id']} {f['ts'][11:19]}: {f['caption']}" for f in frames[:5]]
        more = f"\n{len(frames) - 5} more in the index." if len(frames) > 5 else ""
        found = "1 matching frame" if len(frames) == 1 else f"{len(frames)} matching frames"
        return f"{found}{self._scope(plan)}.\n" + "\n".join(lines) + more, [int(f["frame_id"]) for f in frames], [tool]

    @staticmethod
    def _detection_matches(det: dict[str, Any], plan: Plan) -> bool:
        return (not plan.types or det["canonical_type"] in plan.types) and (
            not plan.color or det["attrs"].get("color") == plan.color
        )

    def _filtered_frames(self, plan: Plan) -> list[dict[str, Any]]:
        return [
            f
            for f in self.index.all_frames()
            if (not plan.zone or f["zone"] == plan.zone)
            and (not plan.minutes or in_window(_minute_of_day(f["ts"]), plan.minutes))
            and (not (plan.types or plan.color) or any(self._detection_matches(d, plan) for d in f["detections"]))
        ]

    def phrase(self, question: str, facts: str) -> tuple[str, str]:
        """Let Gemini reword the facts. Keep our own wording if it fails or changes a number."""
        if self.api_key:
            try:
                wording = self._polish_with_gemini(question, facts)
                if set(re.findall(r"\d+", wording)) <= set(re.findall(r"\d+", facts)):
                    return wording, "gemini"
            except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError):
                pass
        return facts, "deterministic_fallback"

    def _polish_with_gemini(self, question: str, facts: str) -> str:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}"
            f":generateContent?key={self.api_key}"
        )
        prompt = (
            "Answer the property security question in 1-3 concise sentences using ONLY the verified facts below. "
            "Copy every number, time and count exactly as digits and add none of your own. "
            "Name the recommended action if the facts include one.\n"
            f"Question: {question}\n"
            f"Verified facts: {facts}"
        )
        body = json.dumps(
            {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.0, "maxOutputTokens": 400},
            }
        ).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        text_out = str(payload["candidates"][0]["content"]["parts"][0]["text"]).strip()
        if not text_out:
            raise ValueError("Empty Gemini answer")
        return text_out
