from __future__ import annotations

from collections import Counter
from typing import Any

from pipeline.models import Detection

PLURALS = {"person": "people", "bus": "buses", "hazard": "hazards"}


def plural(kind: str, count: int) -> str:
    return kind if count == 1 else PLURALS.get(kind, f"{kind}s")


def join_list(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


def peak_in_view(frames: list[dict[str, Any]]) -> Counter[str]:
    """Most objects of each type visible in any single frame.

    A tracker that loses and re-finds a car counts it twice, so for footage this is the number to trust.
    """
    peak: Counter[str] = Counter()
    for frame in frames:
        peak |= Counter(d["canonical_type"] for d in frame["detections"])
    return peak


def describe_detections(zone: str, detections: list[Detection]) -> str:
    """Caption a video frame from its detections only, so it cannot mention something undetected."""
    place = zone.replace("_", " ")
    if not detections:
        return f"Nothing large enough to identify at {place}."
    counts = Counter(d.canonical_type for d in detections)
    listing = join_list([f"{n} {plural(kind, n)}" for kind, n in counts.most_common()])
    text = f"{listing} at {place}."
    for state in ("moving", "stationary"):
        heavy = Counter(
            f"{d.attrs.get('color', '')} {d.canonical_type}".strip()
            for d in detections
            if d.canonical_type in {"truck", "bus"} and d.activity == state
        )
        if heavy:
            text += f" {state.capitalize()}: {join_list([f'{n} {plural(k, n)}' for k, n in heavy.most_common(4)])}."
    return text
