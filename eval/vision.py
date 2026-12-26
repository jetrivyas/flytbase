"""Score the detector and tracker on real footage against VisDrone's human labels.

Reads only eval/vision_cache, so it runs in seconds without a GPU, the videos or onnxruntime.
Usage: python -m eval.vision
"""
from __future__ import annotations

import gzip
import json
from collections import Counter
from pathlib import Path
from typing import Any

from pipeline.detector import Box, iou
from pipeline.tracker import IDENTITY, Tracker

CACHE = Path(__file__).resolve().parent / "vision_cache"
MODELS = ("26n-det-fp32-640", "26s-det-fp32-640", "26s-det-fp32-1280")
CLIPS = ("gate", "carpark", "night")
CONF = 0.30
CONFIRM_HITS = 3


def load(name: str) -> Any:
    return json.loads(gzip.decompress((CACHE / f"{name}.json.gz").read_bytes()))


def family(box: Box) -> str:
    return {"person": "person", "bike": "bike"}.get(box.canonical_type, "vehicle")


def in_ignored_region(box: Box, regions: list[list[int]]) -> bool:
    """VisDrone marks crowds nobody labelled one by one; detections there are neither right nor wrong."""
    area = (box.x2 - box.x1) * (box.y2 - box.y1)
    return any(
        max(0, min(box.x2, r[2]) - max(box.x1, r[0])) * max(0, min(box.y2, r[3]) - max(box.y1, r[1])) > 0.5 * area
        for r in regions
    )


def match(truth: list[Box], found: list[Box]) -> dict[int, int]:
    """Pair labels with detections one-to-one, best overlap first, IoU >= 0.5, same family."""
    pairs = sorted(
        ((iou(t, f), i, j) for i, t in enumerate(truth) for j, f in enumerate(found) if family(t) == family(f)), reverse=True
    )
    matched: dict[int, int] = {}
    used: set[int] = set()
    for score, i, j in pairs:
        if score >= 0.5 and i not in matched and j not in used:
            matched[i] = j
            used.add(j)
    return matched


def score_clip(
    detections: dict[str, Any], truth: dict[str, Any], warps: list[list[float]] | None, max_misses: int = 10
) -> dict[str, Any]:
    tracker = Tracker(max_misses=max_misses)
    tp: Counter[str] = Counter()
    fp: Counter[str] = Counter()
    fn: Counter[str] = Counter()
    last_track: dict[int, int] = {}
    switches = same_type = 0
    real_objects: set[int] = set()
    confirmed: set[int] = set()
    for n, rows in enumerate(detections["frames"]):
        found = [Box(*r) for r in rows if r[1] >= CONF]
        found = [b for b in found if not in_ignored_region(b, truth["ignored"][n])]
        tracks = tracker.update(found, tuple(warps[n]) if warps else IDENTITY)
        labels = [(t, Box(label, 1.0, *xyxy)) for t, label, *xyxy in truth["objects"][n]]
        matched = match([b for _, b in labels], found)
        for i, (object_id, box) in enumerate(labels):
            real_objects.add(object_id)
            if i not in matched:
                fn[family(box)] += 1
                continue
            tp[family(box)] += 1
            same_type += box.canonical_type == found[matched[i]].canonical_type
            track_id = tracks[matched[i]][0].track_id
            switches += last_track.get(object_id, track_id) != track_id
            last_track[object_id] = track_id
        for j, box in enumerate(found):
            fp[family(box)] += j not in matched.values()
        confirmed |= {t.track_id for t, _ in tracks if t.hits >= CONFIRM_HITS}
    return {
        "tp": tp, "fp": fp, "fn": fn, "same_type": same_type, "switches": switches,
        "tracks": len(confirmed), "real": len(real_objects), "ms": detections["ms_p50"],
    }  # fmt: skip


def f1(row: dict[str, Any], kind: str | None = None) -> float:
    tp, fp, fn = ((row[k][kind] if kind else sum(row[k].values())) for k in ("tp", "fp", "fn"))
    return 2 * tp / max(1, 2 * tp + fp + fn)


def multiply(a: list[float], b: list[float]) -> list[float]:
    """Product of two 3x3 matrices stored as nine numbers."""
    return [sum(a[3 * r + k] * b[3 * k + c] for k in range(3)) for r in range(3) for c in range(3)]


def thin_out(detections: dict[str, Any], truth: dict[str, Any], warps: list[list[float]], step: int) -> tuple[Any, Any, Any]:
    """Keep every step-th frame and chain the camera motion across the frames that were dropped."""
    joined = []
    for n in range(0, len(warps), step):
        total = list(IDENTITY)
        for m in range(max(1, n - step + 1), n + 1):
            total = multiply(warps[m], total)
        joined.append(total)
    kept_truth = {key: truth[key][::step] for key in ("objects", "ignored")}
    return {**detections, "frames": detections["frames"][::step]}, kept_truth, joined


def scan_rates() -> list[dict[str, Any]]:
    """E8: how well uploads are tracked (nano model) when a longer video has to be sampled more thinly."""
    truth, motion, detections = load("truth"), load("camera_motion")["homography"], load(f"det_{MODELS[0]}")
    rows = []
    for step in (1, 2, 5, 10):
        switches = sightings = 0
        for clip in CLIPS:
            r = score_clip(*thin_out(detections[clip], truth[clip], motion[clip], step), max_misses=max(1, round(10 / step)))
            switches += r["switches"]
            sightings += sum(r["tp"].values())
        rows.append({"fps": 5 / step, "switches": switches, "sightings": sightings, "per_100": round(100 * switches / sightings, 1)})
    return rows


def run() -> str:
    truth, motion = load("truth"), load("camera_motion")
    lines = [
        "## E5 Detector choice (IoU 0.5, confidence 0.30, homography tracking)",
        "",
        "| Model @ input size | Clip | Precision | Recall | F1 | F1 vehicles | F1 people | Vehicle type correct | CPU ms/frame |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for model in MODELS:
        detections = load(f"det_{model}")
        for clip in CLIPS:
            r = score_clip(detections[clip], truth[clip], motion["homography"][clip])
            tp, fp, fn = (sum(r[k].values()) for k in ("tp", "fp", "fn"))
            lines.append(
                f"| yolo{model} | {clip} | {tp / (tp + fp):.2f} | {tp / (tp + fn):.2f} | {f1(r):.2f} | {f1(r, 'vehicle'):.2f} | "
                f"{f1(r, 'person'):.2f} | {r['same_type'] / max(1, tp):.2f} | {r['ms']:.0f} |"
            )
    lines += [
        "",
        f"## E6 Camera-motion compensation (yolo{MODELS[-1]})",
        "",
        "| Clip | Motion model | Identity switches | Tracks kept | Real objects |",
        "|---|---|---:|---:|---:|",
    ]
    detections = load(f"det_{MODELS[-1]}")
    for clip in CLIPS:
        for name in ("none", "affine", "homography"):
            r = score_clip(detections[clip], truth[clip], motion[name][clip] if name != "none" else None)
            lines.append(f"| {clip} | {name} | {r['switches']} | {r['tracks']} | {r['real']} |")
    lines += [
        "",
        "## E8 Sampling rate for uploads (yolo26n-det-fp32-640, three clips together)",
        "",
        "| Frames per second | Identity switches | Matched sightings | Switches per 100 sightings |",
        "|---:|---:|---:|---:|",
    ]
    lines += [f"| {r['fps']:g} | {r['switches']} | {r['sightings']} | {r['per_100']} |" for r in scan_rates()]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    print(run())
