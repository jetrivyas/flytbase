"""Run every benchmark and save the numbers the dashboard's "What I measured" tab shows.

Usage: python -m eval.publish     (about 5 seconds)
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from data.gen import DEFAULT_SCENARIOS_DIR
from eval.run import evaluate_all
from eval.vision import CLIPS, MODELS, f1, load, score_clip
from pipeline.ingest import load_scenario_jsonl
from pipeline.perception import DeterministicPerceptionProvider
from pipeline.rules import RulesEngine
from pipeline.runner import process_ticks
from storage.db import Database

OUT_PATH = Path(__file__).resolve().parent.parent / "static" / "results.json"


def alerts_on_real_patrol(roll_up: bool) -> int:
    """E7: how many alerts the same footage raises with and without one-alert-per-situation."""
    with tempfile.TemporaryDirectory() as folder:
        db = Database(Path(folder) / "e7.db")
        process_ticks(
            load_scenario_jsonl(DEFAULT_SCENARIOS_DIR / "real_patrol.jsonl"),
            db=db,
            perception=DeterministicPerceptionProvider(),
            rules=RulesEngine(db=db, roll_up=roll_up),
        )
        count = len(db.fetch_alerts())
        db.close()
    return count


def collect() -> dict[str, Any]:
    truth, motion = load("truth"), load("camera_motion")
    best = load(f"det_{MODELS[-1]}")
    tracking = []
    for clip in CLIPS:
        row: dict[str, Any] = {"clip": clip}
        for name in ("none", "affine", "homography"):
            scored = score_clip(best[clip], truth[clip], motion[name][clip] if name != "none" else None)
            row[name] = scored["switches"]
        tracking.append(row)
    detectors = []
    for model in MODELS:
        detections = load(f"det_{model}")
        scored = [score_clip(detections[c], truth[c], motion["homography"][c]) for c in CLIPS]
        detectors.append(
            {
                "model": model,
                "f1_vehicle": round(sum(f1(s, "vehicle") for s in scored) / len(scored), 2),
                "f1_person": round(sum(f1(s, "person") for s in scored) / len(scored), 2),
                "ms": round(sum(s["ms"] for s in scored) / len(scored)),
            }
        )
    text = evaluate_all(output_dir=None)["summary"]
    return {
        "tracking": tracking,
        "detectors": detectors,
        "alerts": {"per_object": alerts_on_real_patrol(False), "rolled_up": alerts_on_real_patrol(True)},
        "scenarios": {k: round(v, 3) if isinstance(v, float) else v for k, v in text.items()},
    }


if __name__ == "__main__":
    results = collect()
    OUT_PATH.write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=1))
