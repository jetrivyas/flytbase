from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field, replace

from pipeline.detector import Box, iou

IDENTITY: tuple[float, ...] = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
# A car may flicker to "van" between frames, but it never becomes a person.
FAMILY: dict[str, str] = {"person": "person", "bike": "bike"}


def _family(box: Box) -> str:
    return FAMILY.get(box.canonical_type, "vehicle")


def _center(box: Box) -> tuple[float, float]:
    return (box.x1 + box.x2) / 2, (box.y1 + box.y2) / 2


def warp_box(box: Box, warp: tuple[float, ...]) -> Box:
    """Move a box by the camera's own motion, a 3x3 homography given as nine numbers.

    A homography is exact for a flat ground seen by a moving camera, so parked cars stay put
    even while the drone flies forward.
    """
    a, b, tx, c, d, ty, p, q, w0 = warp

    def move(x: float, y: float) -> tuple[float, float]:
        w = p * x + q * y + w0
        return (a * x + b * y + tx) / w, (c * x + d * y + ty) / w

    cx, cy = _center(box)
    nx, ny = move(cx, cy)
    left, right = move(box.x1, box.y2), move(box.x2, box.y2)
    scale = math.dist(left, right) / max(box.x2 - box.x1, 1e-6)
    hw, hh = (box.x2 - box.x1) / 2 * scale, (box.y2 - box.y1) / 2 * scale
    return replace(box, x1=nx - hw, y1=ny - hh, x2=nx + hw, y2=ny + hh)


@dataclass
class Track:
    track_id: int
    box: Box
    vx: float = 0.0
    vy: float = 0.0
    hits: int = 1
    misses: int = 0
    votes: Counter[str] = field(default_factory=Counter)

    @property
    def canonical_type(self) -> str:
        """Majority vote over the track's life, so one bad frame cannot rename a truck."""
        return self.votes.most_common(1)[0][0]

    @property
    def speed(self) -> float:
        """Movement per update in units of the object's own size, after removing camera motion."""
        size = max(self.box.x2 - self.box.x1, self.box.y2 - self.box.y1, 1.0)
        return math.hypot(self.vx, self.vy) / size


class Tracker:
    """Greedy IoU tracker: predict each track forward, then match the best overlaps first."""

    def __init__(self, min_iou: float = 0.2, max_misses: int = 10, max_center_gap: float = 0.6) -> None:
        self.min_iou = min_iou
        self.max_misses = max_misses
        self.max_center_gap = max_center_gap
        self.tracks: list[Track] = []
        self._next_id = 1

    def update(self, boxes: list[Box], camera_warp: tuple[float, ...] = IDENTITY) -> list[tuple[Track, Box]]:
        """Return (track, box) for every box in this frame."""
        for t in self.tracks:
            stabilised = warp_box(t.box, camera_warp)
            t.box = replace(
                stabilised, x1=stabilised.x1 + t.vx, x2=stabilised.x2 + t.vx, y1=stabilised.y1 + t.vy, y2=stabilised.y2 + t.vy
            )

        candidates = [
            (score, ti, bi)
            for ti, t in enumerate(self.tracks)
            for bi, box in enumerate(boxes)
            if _family(t.box) == _family(box) and (score := self._similarity(t.box, box)) > 0
        ]
        matched: dict[int, int] = {}  # box index -> track index
        used: set[int] = set()
        for _, ti, bi in sorted(candidates, reverse=True):
            if ti not in used and bi not in matched:
                matched[bi] = ti
                used.add(ti)

        for ti, t in enumerate(self.tracks):
            if ti not in used:
                t.misses += 1

        out: list[tuple[Track, Box]] = []
        for bi, box in enumerate(boxes):
            if bi in matched:
                t = self.tracks[matched[bi]]
                (px, py), (nx, ny) = _center(t.box), _center(box)
                # t.box already includes the old velocity, so the residual is the correction to it.
                t.vx += 0.5 * (nx - px)
                t.vy += 0.5 * (ny - py)
                t.box, t.hits, t.misses = box, t.hits + 1, 0
            else:
                t = Track(track_id=self._next_id, box=box)
                self._next_id += 1
                self.tracks.append(t)
            t.votes[box.canonical_type] += 1
            out.append((t, box))

        self.tracks = [t for t in self.tracks if t.misses <= self.max_misses]
        return out

    def _similarity(self, a: Box, b: Box) -> float:
        overlap = iou(a, b)
        if overlap >= self.min_iou:
            return 1.0 + overlap
        # Small objects can miss an overlap entirely; accept a near neighbour of similar size.
        size_a, size_b = math.hypot(a.x2 - a.x1, a.y2 - a.y1), math.hypot(b.x2 - b.x1, b.y2 - b.y1)
        if min(size_a, size_b) < 0.6 * max(size_a, size_b):
            return 0.0
        (ax, ay), (bx, by) = _center(a), _center(b)
        gap = math.hypot(ax - bx, ay - by) / max(size_a, size_b)
        return 1.0 - gap if gap < self.max_center_gap else 0.0
