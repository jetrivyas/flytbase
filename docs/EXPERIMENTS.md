# Experiments

One change at a time, fixed seeds, same scenarios. Numbers only from a command output (paste the command).

Command run for baseline & benchmark:
```powershell
.\.venv\Scripts\python.exe -m eval.run --bench-100k
.\.venv\Scripts\python.exe -m eval.experiments
```
Baseline eval (`eval/results/20261218T172758Z.md`): `scenarios=11, alert_P=0.830, alert_R=1.000, benign_high_FP=0, entity_acc=1.000, visit_acc=1.000, query_recall@10=0.955, max_p95_ms=5.93, llm_calls=0, llm_tokens=0` (held-out `held_out_night_yard`: `alert_P=0.75, alert_R=1.00, benign_high_FP=0, entity_acc=1.00, visit_acc=1.00, recall@10=1.00`).
100k-frame FTS5 benchmark: `bulk_ingest=126,473 frames/s (0.79s), p95_query_ms=8.58 ms`.

| ID | Hypothesis | Change | Metric before | Metric after | Decision | Why |
|---|---|---|---|---|---|---|
| E1 | Ontology-expanded FTS5 and hybrid RRF beat raw FTS5 on synonym queries (`pickup`/`lorry` -> `truck`). | Search mode: `fts_raw` -> `expanded` -> `hybrid` (`.\.venv\Scripts\python.exe -m eval.experiments`) | `fts_raw` recall@10 = `0.485` | `expanded` recall@10 = `0.955` (`hybrid` = `0.955`) | Keep `expanded` FTS5 as default | Captures synonyms and time tags with 0 extra model dependency; `hybrid` tied |
| E2 | Too-low merge threshold (`0.35`) causes false merges; `0.55` balances repeat-visit recall vs look-alike precision. | `MemoryConfig.merge_threshold` sweep: `0.35` -> `0.55` -> `0.75` -> `0.90` (`.\.venv\Scripts\python.exe -m eval.experiments`) | `t=0.35`: `ent=1.000 / vis=1.000` | `t=0.55..0.90`: `ent=1.000 / vis=1.000` | Select `0.55` with hard attribute gates | Hard conflict gates blocked look-alike merges regardless of threshold |
| E3 | Context modifiers eliminate high-severity false positives on daytime delivery activity without hurting emergency recall. | `RulesEngine(context_modifiers=False -> True)` (`.\.venv\Scripts\python.exe -m eval.experiments`) | `benign_FP=2`, `alert_P=0.739` | `benign_FP=0`, `alert_P=0.830`, `alert_R=1.000` | Ship `context_modifiers=True` | Eliminates daytime uniform false alarms while preserving `1.000` recall |
| E4 | Flash-Lite VLM variants beat full Flash on live single-frame latency without losing structured JSON extraction. | Live Vision probe across 7 Gemini models (`.\.venv\Scripts\python.exe -m tools.probe_gemini`) | `gemini-3.8-flash`: timeout (`>20.08s`) | `gemini-3.1-flash-lite`: `1.91s` (`gemini-flash-latest`: `3.27s`) | Default to `gemini-3.1-flash-lite` + failover chain | >10x faster Vision inference and avoids 503/timeout stalls |
| E5 | A larger detector or input finds more objects. | YOLO26 nano/640, small/640, small/1280 on three VisDrone clips (`python -m eval.vision`) | nano/640 mean F1: vehicles `0.83`, people `0.40`, `42 ms` | small/1280: `0.85`, `0.50`, `433 ms` | small/1280 for the prepared patrol, nano/640 for uploads | Resolution mostly helps people; nano is fast enough for a small server |
| E6 | Removing the drone's own movement keeps identities stable. | No correction -> affine -> homography (`python -m eval.vision`) | Identity switches, gate/car park/night: `323 / 443 / 16` | affine `59 / 109 / 9`; homography `48 / 65 / 6` | Homography | It models a flat ground seen in perspective |
| E7 | One alert per situation is easier to act on than one per object. | `RulesEngine(roll_up=False -> True)` (`python -m eval.publish`) | `50` alerts on the real patrol | `3` alerts | Keep roll-up | Same information, grouped; each alert still lists its objects |
| E8 | Long uploads can be sampled more thinly without losing track of objects. | Nano model, homography, 5 -> 2.5 -> 1 -> 0.5 frames/s (`python -m eval.vision`) | Identity switches per 100 sightings at 5 frames/s: `2.9` | `5.9` at 2.5, `16.6` at 1, `19.4` at 0.5 | Rejected: scan at 5 frames/s, warn when a video needs fewer than 2.5 | Objects move too far between frames to be matched |

## Negative results and surprises
- **E2 flat threshold sweep (`1.000` across `0.35..0.90`):** Hard attribute conflict gates (`color`, `make`, `model`, `plate`, `clothing`) plus full-attribute repeat-vehicle descriptions made the soft score bimodal (`None` vs `>=0.85`). Needs an explicit partial-attribute noisy re-ID scenario to stress the `[0.35, 0.75)` ambiguous band in evals.
- **`telemetry_faults` retrieval miss (`Recall@10 = 0.50`):** Query `"north fence patrol"` matched Frame 1 (`"Routine patrol along north fence."`) via strict `AND`, missing Frame 2 (`"Drone hovering near north fence."`) which lacked `"patrol"`.
- **SQLite per-call connection overhead on Windows:** Closing SQLite connections on every call fixed Windows `WinError 32` cleanup locks, but dropped `long_day` streaming ingest to `99.6 frames/s` (vs `126,473 frames/s` for batched SQLite inserts).

- **SIFT fallback for large camera jumps:** changed no E6 number, so it was removed.
- **Tracks are still split:** with homography, 133 tracks for 90 real objects at the gate. The dashboard reports the most seen at once instead of a total.
- **Tuned by eye on this footage, no accuracy measured:** vehicle colours, and the four-person limit for `GROUP_AT_VEHICLE`. Three people walking past a parked car at night had raised a HIGH alert.
- **Flickering queue:** a looped 3-minute upload raised 15 alerts, because the gate alert closed whenever a truck was missed for a moment. Scene alerts now stay open for 10 quiet seconds; the same upload raises 1.
- **Storage fixed:** one shared connection raised `long_day` ingest from `99.6` to `2033.0` frames/s (`python -m eval.run`, `eval/results/20261225T164109Z.md`).
- **`long_day` alert precision is `0.33`:** correct-looking after-hours alerts are missing from its answer key. The key was left unchanged.

## Cut for time (goes in "next steps")
- Visual re-identification, so a vehicle that leaves the video and returns keeps its identity.
- Dense neural embeddings (`frame_embeddings`) vs FTS5 hybrid comparison.
- Automated closed-loop drone dispatch execution (kept as `drone_task` text recommendations).
