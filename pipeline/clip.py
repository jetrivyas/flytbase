from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from pipeline.detector import Box
from pipeline.models import Detection
from pipeline.tracker import IDENTITY, Track, Tracker
from pipeline.vehicle_color import PAINT_HUES, vehicle_color

MOVING_SPEED = 0.25  # object lengths per second, after removing camera motion
MEMORY_S = 2.0  # how long a hidden object keeps its identity
MIN_SIDE = 0.025  # ignore objects smaller than 2.5% of the image: too few pixels to describe
CONFIRM_HITS = 3  # an object must be seen this often; one-frame ghosts are dropped


class ClipTracker:
    """Follows every object through one video and decides, at the end, what each one was.

    Frames go in one by one. Type and colour are majority votes over an object's whole life, so
    descriptions are only read once the last frame is in. Used for the prepared patrol and for uploads.
    """

    def __init__(self, name: str, fps: float) -> None:
        self.name = name
        self.fps = fps
        self.size: tuple[int, int] | None = None
        self.tracker = Tracker(max_misses=max(1, round(MEMORY_S * fps)))
        self.frames: list[list[tuple[Track, Box]]] = []
        self._moving: list[dict[int, bool]] = []
        self._colors: dict[int, Counter[str]] = defaultdict(Counter)
        self._speeds: dict[int, list[float]] = defaultdict(list)

    def add(self, image: Any, boxes: list[Box], warp: tuple[float, ...] = IDENTITY) -> list[tuple[Track, Box]]:
        """Track one frame's boxes. `warp` is the camera's own motion since the previous frame."""
        if self.size is None:
            self.size = image.size
        elif self.size != image.size:
            raise ValueError("Every frame of a video must have the same size.")
        pairs = self.tracker.update(boxes, warp)
        state: dict[int, bool] = {}
        for track, box in pairs:
            speeds = self._speeds[track.track_id]
            speeds.append(track.speed)
            recent = sorted(speeds[-5:])
            state[track.track_id] = recent[len(recent) // 2] >= MOVING_SPEED / self.fps
            if box.canonical_type in {"car", "van", "truck", "bus"}:
                color = vehicle_color(image, box)
                if color:
                    self._colors[track.track_id][color] += 1
        self.frames.append(pairs)
        self._moving.append(state)
        return pairs

    def confirmed(self) -> dict[int, Track]:
        needed = CONFIRM_HITS if len(self.frames) >= 2 * CONFIRM_HITS else 1  # a very short clip has no time to confirm
        return {t.track_id: t for pairs in self.frames for t, _ in pairs if t.hits >= needed}

    def _color_of(self, track: Track) -> str | None:
        votes = self._colors[track.track_id]
        total = sum(votes.values())
        if track.canonical_type == "truck" and total < 3:
            return None
        for color, n in votes.most_common():
            # Paint is only visible from some angles, so it needs fewer votes than a plain brightness guess.
            if n >= (0.25 if color in PAINT_HUES else 0.5) * total:
                return color
        return None

    def _fraction(self, box: Box) -> tuple[float, float, float, float]:
        width, height = self.size or (1, 1)
        return (round(box.x1 / width, 4), round(box.y1 / height, 4), round(box.x2 / width, 4), round(box.y2 / height, 4))

    def overlay(self) -> dict[str, Any]:
        """Everything the dashboard needs to draw boxes over the playing video."""
        confirmed = self.confirmed()
        return {
            "fps": self.fps,
            "tracks": {i: [t.canonical_type, self._color_of(t)] for i, t in confirmed.items()},
            "frames": [[[t.track_id, *self._fraction(b)] for t, b in pairs if t.track_id in confirmed] for pairs in self.frames],
        }

    def detections(self, n: int, zone: str) -> list[Detection]:
        """The objects of frame n, in the form the memory and rules read."""
        width, height = self.size or (1, 1)
        confirmed = self.confirmed()
        found = []
        for track, box in self.frames[n]:
            if track.track_id not in confirmed or max((box.x2 - box.x1) / width, (box.y2 - box.y1) / height) < MIN_SIDE:
                continue
            color = self._color_of(track)
            found.append(
                Detection(
                    canonical_type=track.canonical_type,
                    raw_label=box.label,
                    attrs={"color": color} if color else {},
                    activity="moving" if self._moving[n][track.track_id] else "stationary",
                    zone_mentioned=zone,
                    confidence=round(box.conf, 2),
                    track_id=f"{self.name}:{track.track_id}",
                    box=self._fraction(box),
                )
            )
        return found
