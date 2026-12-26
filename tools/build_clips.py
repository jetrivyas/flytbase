"""Turn real drone footage into a replayable patrol: detect -> stabilise -> track -> describe.

Runs offline on a laptop (needs opencv, onnxruntime, ffmpeg). The deployed app only reads the output:
  static/media/<clip>.mp4 + thumbnails + <clip>.json   what the dashboard draws
  data/scenarios/real_patrol.jsonl                     what the pipeline reads
  eval/vision_cache/*.json.gz                          detections, camera motion and human labels for eval.vision

Usage: python -m tools.build_clips --frames <dir with VisDrone sequences> --models <dir with .onnx files>
"""
from __future__ import annotations

import argparse
import gzip
import json
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from PIL import Image

from pipeline.camera import ground_motion, shrink_to_gray
from pipeline.caption import describe_detections
from pipeline.clip import ClipTracker
from pipeline.detector import VISDRONE_CLASSES, Box, OnnxDetector
from pipeline.tracker import IDENTITY

ROOT = Path(__file__).resolve().parent.parent
MEDIA_DIR = ROOT / "static" / "media"
CACHE_DIR = ROOT / "eval" / "vision_cache"
SCENARIO_PATH = ROOT / "data" / "scenarios" / "real_patrol.jsonl"

SOURCE_FPS = 25  # VisDrone ships JPEG sequences without a frame rate; 25 fps is an assumption
STRIDE = 5  # detect and track at 5 fps
KEYFRAME_EVERY = 5  # tracked frames per indexed frame: one per second
CONF = 0.30
MODELS = ("26n-det-fp32-640", "26s-det-fp32-640", "26s-det-fp32-1280")
BEST_MODEL = MODELS[-1]


@dataclass(frozen=True)
class Clip:
    """A real sequence placed on the simulated property at a simulated time."""

    name: str
    sequence: str
    zone: str
    start: str
    battery: float
    position: tuple[float, float]


CLIPS = (
    Clip("gate", "uav0000077_00720_v", "main_gate", "2026-12-18T17:10:00+05:30", 91, (15, 13)),
    Clip("carpark", "uav0000009_03358_v", "car_park", "2026-12-18T17:40:00+05:30", 74, (24, 49)),
    Clip("night", "uav0000119_02301_v", "access_road", "2026-12-19T00:01:00+05:30", 88, (45, 12)),
)


def frame_paths(frames_dir: Path, clip: Clip) -> list[Path]:
    return sorted((frames_dir / clip.sequence).glob("*.jpg"))


def load_gz(path: Path) -> Any:
    return json.loads(gzip.decompress(path.read_bytes()))


def save_gz(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(json.dumps(payload, separators=(",", ":")).encode(), mtime=0))


def detect_all(frames_dir: Path, models_dir: Path) -> None:
    """Cache every model's raw boxes (conf >= 0.1) so experiments never need the pixels again."""
    import time

    for model in MODELS:
        out_path = CACHE_DIR / f"det_{model}.json.gz"
        if out_path.exists():
            continue
        detector = OnnxDetector(models_dir / f"visdrone-yolo{model}.onnx", conf=0.1, threads=4)
        cache: dict[str, Any] = {}
        for clip in CLIPS:
            rows, times = [], []
            for path in frame_paths(frames_dir, clip)[::STRIDE]:
                image = Image.open(path).convert("RGB")
                started = time.perf_counter()
                boxes = detector.detect(image)
                times.append((time.perf_counter() - started) * 1000)
                rows.append([[b.label, round(b.conf, 3), *(round(v, 1) for v in (b.x1, b.y1, b.x2, b.y2))] for b in boxes])
            cache[clip.name] = {"size": image.size, "ms_p50": round(sorted(times)[len(times) // 2], 1), "frames": rows}
        save_gz(out_path, cache)


def camera_motion(paths: list[Path], model: str) -> list[list[float]]:
    """The ground's motion between consecutive frames; the first frame has none."""
    warps: list[list[float]] = []
    previous = None
    for path in paths:
        gray, scale = shrink_to_gray(Image.open(path))
        warps.append(list(ground_motion(previous, gray, scale, model) if previous is not None else IDENTITY))
        previous = gray
    return warps


def export_labels(frames_dir: Path) -> None:
    """Human labels, for scoring only. The pipeline and the dashboard never read this file."""
    labels: dict[str, Any] = {}
    for clip in CLIPS:
        wanted = {i + 1: n for n, i in enumerate(range(0, len(frame_paths(frames_dir, clip)), STRIDE))}
        objects: list[list[Any]] = [[] for _ in wanted]
        ignored: list[list[Any]] = [[] for _ in wanted]
        for line in (frames_dir / f"{clip.sequence}.txt").read_text().splitlines():
            frame, track, x, y, w, h, score, category = (int(v) for v in line.split(",")[:8])
            if frame not in wanted:
                continue
            if category in (0, 11) or score == 0:
                ignored[wanted[frame]].append([x, y, x + w, y + h])
            else:
                objects[wanted[frame]].append([track, VISDRONE_CLASSES[category - 1], x, y, x + w, y + h])
        labels[clip.name] = {"objects": objects, "ignored": ignored}
    save_gz(CACHE_DIR / "truth.json.gz", labels)


def write_video(frames_dir: Path, clip: Clip) -> None:
    pattern = str(frames_dir / clip.sequence / "%07d.jpg")
    command = ["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(SOURCE_FPS), "-i", pattern]
    command += ["-vf", "scale=1120:-2", "-c:v", "libx264", "-crf", "27", "-preset", "slow", "-g", str(SOURCE_FPS)]
    command += ["-pix_fmt", "yuv420p", "-movflags", "+faststart", str(MEDIA_DIR / f"{clip.name}.mp4")]
    subprocess.run(command, check=True)


def build_clip(clip: Clip, frames_dir: Path, detections: dict[str, Any], warps: list[list[float]]) -> list[dict[str, Any]]:
    """Track one clip, write its overlay file and thumbnails, and return its pipeline ticks."""
    paths = frame_paths(frames_dir, clip)[::STRIDE]
    tracked = ClipTracker(clip.name, SOURCE_FPS / STRIDE)
    for n, path in enumerate(paths):
        boxes = [Box(*row) for row in detections["frames"][n] if row[1] >= CONF]
        tracked.add(Image.open(path).convert("RGB"), boxes, tuple(warps[n]))
    (MEDIA_DIR / f"{clip.name}.json").write_text(json.dumps(tracked.overlay(), separators=(",", ":")), encoding="utf-8")

    ticks: list[dict[str, Any]] = []
    start = datetime.fromisoformat(clip.start)
    for n in range(0, len(paths), KEYFRAME_EVERY):
        second = n * STRIDE / SOURCE_FPS
        objects = tracked.detections(n, clip.zone)
        thumb = f"{clip.name}_{int(second):03d}.jpg"
        image = Image.open(paths[n]).convert("RGB")
        image.thumbnail((480, 480))
        image.save(MEDIA_DIR / thumb, quality=72)
        ticks.append(
            {
                "ts": (start + timedelta(seconds=second)).isoformat(),
                "telemetry": {
                    "zone": clip.zone,
                    "x": clip.position[0],
                    "y": clip.position[1],
                    "alt_m": 28.0,
                    "battery_pct": round(clip.battery - second * 0.05, 1),
                    "gps_ok": True,
                    "docked": False,
                },
                "frame_text": describe_detections(clip.zone, objects),
                "media": {"clip": clip.name, "t": second, "thumb": thumb},
                "detections": [d.to_dict() for d in objects],
            }
        )
    return ticks


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--frames", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--skip-video", action="store_true")
    args = parser.parse_args()

    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    detect_all(args.frames, args.models)
    warp_path = CACHE_DIR / "camera_motion.json.gz"
    if not warp_path.exists():
        motion = {
            model: {c.name: camera_motion(frame_paths(args.frames, c)[::STRIDE], model) for c in CLIPS}
            for model in ("affine", "homography")
        }
        save_gz(warp_path, motion)
    export_labels(args.frames)

    detections, warps = load_gz(CACHE_DIR / f"det_{BEST_MODEL}.json.gz"), load_gz(warp_path)["homography"]
    ticks: list[dict[str, Any]] = []
    for clip in CLIPS:
        if not args.skip_video:
            write_video(args.frames, clip)
        ticks.extend(build_clip(clip, args.frames, detections[clip.name], warps[clip.name]))
    lines = [json.dumps({"frame_id": i, **tick}, separators=(",", ":")) for i, tick in enumerate(ticks, start=1)]
    SCENARIO_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"Wrote {len(ticks)} indexed frames to {SCENARIO_PATH}")


if __name__ == "__main__":
    main()
