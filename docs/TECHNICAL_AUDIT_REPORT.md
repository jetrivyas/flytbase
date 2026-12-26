# Technical Audit & Submission Report Reference: Drone Security Analyst Agent

**Live Deployed URL:** https://flytbase-kit.onrender.com/  
**Repository:** https://github.com/Lunar0769/flytbase-kit  

---

## Executive Summary

**Drone Security Analyst Agent** is a containerized Python/FastAPI prototype that monitors a fixed property (`Northyard Logistics Compound`, `Asia/Kolkata`) from simulated drone telemetry and frame descriptions—plus an optional live image/VOD Vision ingestion path—converting raw ticks into persistent entity memory, streaming context-sensitive security/safety alerts with recommended actions, a frame-by-frame SQLite FTS5 index, and a grounded Q&A interface served alongside a single-page dark ops dashboard.

**Key architectural differentiators verified in code:**
1. **Cross-frame Entity Memory with Look-alike Isolation & Visit Segmentation:** Tracks `entities`, `sightings`, and `visits` in SQLite (`pipeline/memory.py`), separating `"blue Ford F150"` from `"blue Ford Ranger"` and two distinct white vans (`VN-101` vs `VN-202`) via hard conflict gates while segmenting absences `> 900s` into distinct visits (`"visit #2 today"`).
2. **Context-Sensitive Streaming Rules & Sensor Cross-Checking:** Evaluates 10 declarative rules (`pipeline/rules.py`) per frame, modulating severity by business hours (`08:00–19:00`), zone sensitivity, familiarity, uniform attributes, and dwell duration, while flagging `SENSOR_CONFLICT` when telemetry zone disagrees with visual zone.
3. **Zero-Key Deterministic Resilience:** Every LLM-dependent path (`GeminiPerceptionProvider`, `VisionPerceptionProvider`, `QueryAgent`) automatically degrades to a functional deterministic fallback when `GEMINI_API_KEY` is absent, rate-limited, or times out.

**Honest Audit Caveats:**
- **Test Currency:** All **28 tests** across Slices 1–7 (`tests/test_slice1.py`–`tests/test_slice7.py`) passed in `255.10s` prior to adding Slice 8 (`pipeline/vision.py`, `POST /frames/inject-image`, `POST /reset`). The **4 tests** in `tests/test_slice8_vision.py` (and a post-edit full 32-test `pytest -v` run) remain unverified after the latest model/reset edits and should be executed before final submission.
- **Not Implemented:** Multi-drone orchestration, autonomous flight control, dense neural embeddings (`pgvector`/`sqlite-vec`), delivery-completion reconciliation (`completed`/`pending`/`uncertain`), and live RTSP streaming.
- **Known Edge-Case Bug Observed in Audit:** In `noon_loiter_benign` Frame 4 (`telemetry.zone="main_gate"`, `frame_text="...walking toward loading dock."`), `_extract_zone()` extracts `"loading_dock"` as `zone_mentioned`, causing `SENSOR_CONFLICT` to fire on a directional preposition.

---

## 1. Project Overview

- **What the application does:** Ingests timestamped drone telemetry (`zone, x, y, alt_m, battery_pct, gps_ok, docked`) and visual observations (simulated text frames or uploaded JPEG/PNG/MP4 keyframes), extracts normalized objects/activities/hazards, resolves persistent entity identities and visits, evaluates streaming security/safety/health rules, indexes every frame in SQLite + FTS5, and serves a live ops dashboard with replay, live frame/VOD injection, search, and grounded Q&A.
- **Specific problem solved:** Raw drone feeds create alert fatigue (treating a daytime delivery driver the same as a midnight intruder) and context blindness (failing to notice a vehicle returning twice in one day or telemetry contradicting visual location). The agent turns isolated frames into stateful, explainable security decisions.
- **Target user:** A property or commercial yard operations manager overseeing a warehouse yard, equipment compound, or perimeter monitored by a dock-based drone.
- **Key implemented features:**
  - 11 deterministic seeded scenarios (10 dev + 1 held-out `held_out_night_yard`).
  - Chronological frame sorting (`TimeOrderBuffer`) using frame timestamps in `Asia/Kolkata` (`PROPERTY_TZ`), never host wall clock.
  - Synonym-normalized perception (`pickup`/`F-150`/`lorry` -> `truck`) + optional Gemini Vision (`gemini-3.1-flash-lite`) image/VOD ingestion.
  - Persistent SQLite-backed `EntityMemory` with visit segmentation and dwell tracking.
  - Streaming deduplicated `RulesEngine` with `why_not_higher` and `recommended_action` / `drone_task`.
  - Frame-by-frame SQLite FTS5 index (`by_time`, `by_object`, `timeline`, `search`, `stats`).
  - Grounded `QueryAgent` (`POST /chat`) and hierarchical `1-min -> hour -> day` summaries.
  - Single-page dark ops dashboard (`static/index.html`) deployed in one Docker container on Render (`https://flytbase-kit.onrender.com/`).
- **Complete user workflow:**
  1. Dashboard loads `normal_day` automatically on startup (`lifespan` auto-seed) and plays through frames on the SVG property map.
  2. Operator switches scenarios (e.g., `midnight_loiter`, `noon_loiter_benign`, `repeat_vehicle`, `emergency`, `sensor_conflict`) via **Replay Scenario** or scrubs frame-by-frame.
  3. Operator clicks alert `Frame #...` evidence buttons to inspect frame captions, telemetry, and `why_not_higher` explanations.
  4. Operator queries the index (`"show all truck events"`) or asks follow-up questions (`"What objects were in the video?"`) in **Ask the Agent**.
  5. Operator tests dynamic inputs via **Inject Text Frame** (with presets) or clicks **Clear Memory** and uploads a `.jpg`/`.png`/`.mp4` via **Analyze Image / VOD**.

---

## 2. Technology Stack

| Layer | Exact Implementation | Notes / Evidence |
|---|---|---|
| **Language** | Python `3.15.2` (local `.venv`), `python:3.11-slim` (Docker container) | `Dockerfile` pins `python:3.11-slim` |
| **Backend Framework** | FastAPI (`>=0.115.0`, `0.168.3` locally) + Uvicorn (`>=0.30.0`) + Pydantic (`2.14.4`) | `api/app.py`, `requirements.txt` |
| **Frontend** | Vanilla HTML5 / CSS3 / JavaScript + inline SVG (`<video>` + `<canvas>` for browser VOD keyframe capture) | `static/index.html`; zero external CDNs or JS frameworks |
| **AI / LLM & VLM** | Google Gemini REST `v1beta` `generateContent` via stdlib `urllib.request`; default model `gemini-3.1-flash-lite` (env override `GEMINI_MODEL`) with failover chain `["gemini-3.1-flash-lite", "gemini-flash-latest", "gemini-flash-lite-latest"]` in Vision | `pipeline/vision.py`, `pipeline/perception.py`, `pipeline/query_agent.py` |
| **Deterministic Perception** | Regex + word-boundary ontology (`TYPE_SYNONYMS`, `COLOR_MAP`, `MAKE_MAP`, `MODEL_MAP`, `CLOTHING_PHRASES`, `HAZARD_PATTERNS`, `ZONE_ALIASES`) | `pipeline/perception.py`; no YOLO/CLIP/OpenCV weights |
| **Database & Search** | SQLite 3 (`PRAGMA journal_mode=WAL`, `busy_timeout=5000`, `foreign_keys=ON`) + SQLite `FTS5` (`tokenize='porter unicode61'`) | `storage/db.py`, `storage/index.py` |
| **Embeddings / Vector DB** | **Not implemented** (cut for time; planned `pgvector` for scale path) | Lexical FTS5 + perception-time synonyms + RRF hybrid implemented instead |
| **CLI / Media Helpers** | `ffmpeg` subprocess (`shutil.which` or optional `imageio_ffmpeg`) for offline `.mp4` -> `.jsonl` conversion | `tools/ingest_vod.py`, `tools/probe_gemini.py` |
| **Testing & Timezone** | `pytest>=9.0.0`, `httpx>=0.27.0` (`TestClient`), `tzdata>=2025.1` (required for `ZoneInfo("Asia/Kolkata")` on Windows) | `requirements.txt`, `pyproject.toml` |
| **Deployment** | Single Docker container on Render Web Service (`plan: free`, `/healthz` health check, `/tmp/drone_agent.db`) | `Dockerfile`, `render.yaml` |

---

## 3. System Architecture

### Data Flow Diagram

```mermaid
flowchart TD
    FS["FrameSource (JSONL Scenarios / Text Inject / Image-VOD Inject)"] --> TB["TimeOrderBuffer (pipeline/ingest.py - sort by frame ts in PROPERTY_TZ)"]
    TB --> PER["PerceptionProvider (Gemini JSON Extractor / Deterministic Ontology)"]
    VID["VisionPerceptionProvider (pipeline/vision.py - Gemini Vision + Fallback)"] --> PER
    PER --> EM["EntityMemory (pipeline/memory.py - Hard Gates, Soft Score, Visits, Dwell)"]
    EM --> EL["EventLog (pipeline/runner.py - Human-readable Facts)"]
    EM --> RE["RulesEngine (pipeline/rules.py - Streaming State Machine + Context)"]
    TB --> RE
    PER --> IDX["SQLite WAL + FTS5 (storage/db.py - frames, detections, entities, visits, alerts, frames_fts)"]
    EM --> IDX
    EL --> IDX
    RE --> IDX
    IDX --> SUM["Hierarchical Summaries (pipeline/summaries.py - 1m -> 1h -> 1d)"]
    IDX --> QA["QueryAgent (pipeline/query_agent.py - Parameterized Tools + Gemini Polish)"]
    SUM --> QA
    IDX --> API["FastAPI Server (api/app.py - Rate Limiter, Size Caps, Auto-Seed)"]
    QA --> API
    API --> UI["Single-Page Ops Dashboard (static/index.html - SVG Map, Replay, Chat, Inject)"]
```

### Module-by-Module Pipeline Trace
1. **Scenario Generation & Config:** `data/gen.py` (`generate_all`) deterministically generates 11 `.jsonl` input streams + isolated `.truth.json` files using fixed `random.Random(seed)` (`101..111`). Property polygons, zone sensitivities, business hours (`8..19`), timezone (`Asia/Kolkata`), and allowlisted vehicles live in `data/property.json`.
2. **Ingestion & Time Normalization:** `pipeline/ingest.py` (`load_scenario_jsonl`, `TimeOrderBuffer.sort_and_dedupe`) + `pipeline/time_utils.py` (`parse_frame_ts`, `format_hhmm`, `is_business_hours`) parse ISO timestamps into `ZoneInfo(PROPERTY_TZ)` and sort out-of-order ticks by `(ts_epoch, frame_id)` while dropping duplicate `frame_id`s.
3. **Perception:**
   - Text frames pass through `GeminiPerceptionProvider.extract` (`pipeline/perception.py`), which delegates to `DeterministicPerceptionProvider` when `GEMINI_API_KEY` is empty or on API failure. Clauses split on `[;.]|,\s+(?:and\s+)?` so `"smoke and fire"` stays one hazard while semicolon-separated objects parse independently. Clearance phrases (`now clear`, `area clear`, `sector clear`, `no motion`, `no anomalies`, `departed`) without hazards are skipped so departures do not spawn phantom entities.
   - Image/VOD frames enter via `POST /frames/inject-image` -> `VisionPerceptionProvider.analyze_image` (`pipeline/vision.py`) -> wrapped in `PrecomputedPerceptionProvider` so the rest of the pipeline runs identically.
4. **Entity Memory:** `EntityMemory.assign_and_record` (`pipeline/memory.py`) matches each detection against persisted `entities` rows in SQLite, opens/updates/closes `visits`, and logs `sightings`.
5. **Event Formatting & FTS5 Indexing:** `process_ticks` (`pipeline/runner.py`) writes human-readable `EventRecord`s (including `memory:repeat_visit` when `visits_today >= 2`) and streams each frame + `canonical_types` + attributes + `_time_tags(local_dt)` (`midnight`, `night`, `morning`, `noon`, `afternoon`, `evening`) into `frames_fts`.
6. **Streaming Rules Evaluation:** `RulesEngine.evaluate_frame` (`pipeline/rules.py`) evaluates drone health, `SENSOR_CONFLICT`, `HAZARD`, `LOITER`, `AFTER_HOURS_PRESENCE`, `REPEAT_VISIT`, and `UNKNOWN_VEHICLE_NIGHT`, deduplicating/escalating/closing rows in `alerts`.
7. **Hierarchical Summarization:** `build_hierarchical_summaries` (`pipeline/summaries.py`) rolls frames into `minute -> hour -> day` buckets in `summaries` after scenario replay or frame injection.
8. **Index Querying & Q&A:** `FrameIndex` (`storage/index.py`) powers `/query`; `QueryAgent.answer` (`pipeline/query_agent.py`) routes `/chat` questions across structured tools.
9. **API & Dashboard:** `create_app` (`api/app.py`) coordinates thread-safe writes (`write_lock`), IP sliding-window rate limiting (`SlidingWindowRateLimiter`), auto-seeding on cold start, and serves `static/index.html`.

---

## 4. Agentic Reasoning

**Honest Assessment — Hybrid Deterministic State Machine + Tool-Grounded LLM Wrapper (NOT an Autonomous ReAct Loop):**  
The system is **not** an open-ended autonomous ReAct/multi-step planning loop that dynamically writes code or controls drone motors. Rather, it qualifies as a **stateful domain agent** because it combines cross-temporal memory (`EntityMemory`), context-modulated decision rules (`RulesEngine`), sensor cross-verification (`SENSOR_CONFLICT`), concrete operational recommendations (`recommended_action`, `drone_task`), and tool-grounded Q&A (`QueryAgent`)—rather than stateless per-frame keyword matching.

- **Reasoning Flow:**
  1. *Ingest & Normalize:* Convert raw/noisy inputs + frame timestamp to canonical detections.
  2. *Cross-Frame Reconciliation:* Resolve whether a detection is a continuing sighting, a new visit (`visits_today += 1`), a distinct look-alike, or an uncertain match (`maybe_same_as`).
  3. *Contextual Risk Assessment:* Compute severity as `f(dwell_seconds, business_hours, zone_sensitivity, is_familiar, clothing, telemetry_health)`.
  4. *Tool-Routed Q&A:* `QueryAgent` selects structured tools before synthesis (`stats`, `alerts`, `entities`, `visits`, `summaries(hour)`, `search(expanded)`).
- **LLM Prompts & Purposes (3 exact prompts in codebase):**
  1. `GeminiPerceptionProvider._call_gemini` (`pipeline/perception.py`): Extracts a JSON array of detections (`canonical_type, raw_label, attrs, activity, zone_mentioned, hazard_flags, confidence`) from noisy frame text (`temperature=0.0`, `responseMimeType="application/json"`).
  2. `VisionPerceptionProvider._call_gemini_vision` (`pipeline/vision.py`): Inspects base64 JPEG/PNG/WebP bytes (`inline_data`) and returns `{"caption": ..., "detections": [...]}` (`temperature=0.0`, `maxOutputTokens=1024`).
  3. `QueryAgent._polish_with_gemini` (`pipeline/query_agent.py`): Converts pre-computed `grounded_facts` and `cited_ids` into 1–3 concise natural-language sentences without changing any numbers or frame IDs (`temperature=0.0`, `maxOutputTokens=180`).
- **Deterministic vs LLM Split:**
  - *100% Deterministic:* Timezone math, entity matching/visits, all 10 alert rules, severity escalation, FTS5 indexing/search, hierarchical summaries, and fallback Q&A.
  - *Optional LLM:* Text extraction (if key set), Vision frame captioning/detection, and Q&A prose polishing.
- **Uncertainty Handling:**
  - Ambiguous entity similarity scores in `[split_threshold=0.35, merge_threshold=0.55)` refuse to merge silently and instead spawn a new entity with `maybe_same_as` set.
  - `SENSOR_CONFLICT` clamps detection confidence (`MIN(confidence, 0.5)`).
  - Every alert records `why_not_higher` explaining why severity was capped or mitigated.
  - If Gemini fails (`404`/`429`/`500`/`503`/`TimeoutError`/JSON error), Vision chains across 3 models before falling back cleanly and returning `vision_error` + `provider_mode="deterministic_fallback"`.
- **Recommendations Generated:** Every alert carries an actionable `recommended_action` (e.g., `"Dispatch guard to main_gate; keep drone on station; flag clip for review."`) and a concrete `drone_task` string (e.g., `"Hold station over main_gate at 25m and capture close-up frames."`), though **no closed-loop flight actuation** is executed.

---

## 5. Entity Memory

Implemented in `pipeline/memory.py` (`EntityMemory`, `MemoryConfig`) backed by SQLite `entities`, `sightings`, and `visits` tables in `storage/db.py`.

- **Familiar vs Unfamiliar People/Vehicles:**
  - Allowlisted vehicles in `data/property.json` (`silver Honda Civic`, `white Mercedes Sprinter`) are immediately marked `is_familiar = True` on creation (`_is_allowlisted`).
  - Any entity seen on a prior calendar date (`visit_date != local_date` and gap `> visit_gap_s`) is promoted to `is_familiar = True`. *(People are never biometrically identified; familiarity relies on observed non-biometric continuity across days or uniform attributes at rule time.)*
- **Vehicle Identification & Attributes:** Tracks `canonical_type` (`truck`, `van`, `car`, `person`, `hazard`), `color`, `make`, `model`, `plate` (regex excluding `F-150`), and `clothing`.
- **Matching Mechanism (`_score_candidate`):**
  1. **Hard Gates (return `None`, blocking merge):**
     - Entity already assigned in the same `frame_id` (`excluded_ids`).
     - Mismatched `canonical_type`.
     - Conflicting non-empty values on any `STRONG_CONFLICT_KEYS = ("plate", "color", "make", "model", "clothing")`.
     - Physical teleport check: `dt_s <= 30.0` across non-adjacent zones (`ADJACENT_ZONES`).
  2. **Soft Score (`[0.0, 1.0]`):**
     - Baseline same type: `+0.15`
     - Attribute agreement weights: `plate (+0.50)`, `model (+0.30)`, `clothing (+0.30)`, `color (+0.28)`, `make (+0.20)`
     - Exponential recency bonus: `0.15 * exp(-dt_s / 1800.0)`
     - Zone proximity: same zone `+0.15`, adjacent zone `+0.07`
  3. **Three-Band Decision (`MemoryConfig` defaults):**
     - `score >= 0.55` (`merge_threshold`): merges into existing `entity_id`, updating `attrs` and `last_seen`.
     - `0.35 <= score < 0.55`: creates new entity with `maybe_same_as` pointing to best candidate.
     - `score < 0.35`: creates independent new entity.
- **Visit Segmentation & Midnight Continuity:**
  - `visit_gap_s = 900.0` (15 minutes). An absence `> 900s` closes the open visit (`exit_ts`, `exit_epoch`), opens a new `visits` row, and increments `visits_today` (resetting to `1` only when a **new** visit starts on a new `local_date`; a continuous midnight loiter from `23:59:50` -> `00:00:50` remains **1 visit**).
  - `dwell_seconds(entity_id, zone)` walks backward through `sightings` while `zone` matches and inter-frame gaps stay `<= visit_gap_s`.
- **Limitations:**
  - **Same-color generic look-alikes across frames:** Two identical unplated white vans arriving >30s apart with no make/model/plate mentioned will merge (`0.15 + 0.28 + recency + zone >= 0.55`).
  - **Missing attribute false splits:** If frame 1 detects `"Blue Ford F150"` and frame 2 at `north_fence` 20 min later only detects `"Blue pickup"`, the score (`~0.58` at default `0.55` or `maybe_same_as` at `0.75`) is sensitive to threshold and recency.
  - **Non-biometric people:** Two different people both wearing `"dark hoodie"` sequentially at the same gate will merge into one track.

---

## 6. Security and Safety Alerts

All 10 rules are declared in `RULES_CATALOG` and evaluated streaming per frame in `RulesEngine.evaluate_frame` (`pipeline/rules.py`). Open alerts are deduplicated on `(rule_id, entity_id, zone)`, accumulate `evidence_frame_ids`, escalate severity via `_max_severity`, and close (`status='closed'`) when the zone is observed clear, the entity moves to another zone, or a drone health fault recovers.

| Rule ID | Trigger Condition & Logic | Severity | Example Input | Expected Output | Tested |
|---|---|---|---|---|---|
| `LOITER` | Person `dwell_seconds >= 60s`. Base `LOW`; `+2` after hours; `+1` high-sensitivity zone; `+1` if `dwell >= 150s` after hours; `-2` & capped at `LOW` during biz hours if `delivery uniform` or `familiar`. | `INFO` / `LOW` (noon uniform) to `HIGH` / `CRITICAL` (midnight) | `midnight_loiter` Frames 2–5 (`main_gate`, `23:59:59`–`00:02:30`) | `CRITICAL` `LOITER` at `main_gate`, `evidence_frame_ids=[2,3,4,5]`, closed on Frame 6 | Yes (`test_alert_raised_at_midnight`, `test_same_behaviour_noon_not_high_severity`, `test_no_alert_spam_on_dwell_and_escalates_streaming`) |
| `AFTER_HOURS_PRESENCE` | Outside `08:00–19:00`, `!is_familiar`, `sensitivity == "high"`, object in `{person, truck, van, car}`. | `HIGH` (person), `MEDIUM` (vehicle) | `midnight_loiter` Frame 2 (`23:59:59`, `main_gate`) | Immediate `HIGH` alert on arrival | Yes (`eval.run`, `midnight_loiter`, `held_out_night_yard`) |
| `REPEAT_VISIT` | Vehicle `visits_today >= 2` on `is_new_visit`. | `INFO` (daytime/familiar), `MEDIUM` (after-hours & unfamiliar) | `repeat_vehicle` Frame 4 (`14:30`, 2nd arrival) | `INFO` alert noting visit #2 | Yes (`eval.run`, `repeat_vehicle`, `held_out_night_yard`) |
| `UNKNOWN_VEHICLE_NIGHT` | Vehicle outside business hours and `!is_familiar`. | `HIGH` (`high` zone) / `MEDIUM` (else) | Mocked night truck image (`Black Toyota Hilux` at `00:12`) | `HIGH` alert at `main_gate` | Yes (written in `tests/test_slice8_vision.py`; pending post-edit re-run) |
| `HAZARD` | Non-empty `det.hazard_flags` (`fire`, `smoke`, `person_down`, `forced_gate`). Never waits on LLM. | Always `CRITICAL` (`0` frame latency) | `emergency` Frame 1 (`"Heavy smoke and fire near garage bay."`) | Immediate `CRITICAL` `HAZARD` at `garage` | Yes (`test_emergency_critical_immediate`) |
| `BATTERY_LOW` | `telemetry.battery_pct <= 20` and `not telemetry.docked`. | `HIGH` (`<=20%`), `CRITICAL` (`<=10%`) | `telemetry_faults` Frame 1 (`battery_pct=18`, `docked=False`) | `HIGH` alert recommending Return-To-Dock | Yes (`test_telemetry_faults_and_long_day_generated`) |
| `GPS_LOSS` | `telemetry.gps_ok is False`. | `HIGH` | `telemetry_faults` Frame 2 (`gps_ok=False`) | `HIGH` alert recommending optical/inertial hold | Yes (`test_telemetry_faults_and_long_day_generated`) |
| `ALTITUDE_BREACH` | `telemetry.alt_m > 60.0`. | `MEDIUM` | `telemetry_faults` Frame 3 (`alt_m=72.0`) | `MEDIUM` alert recommending descent `< 50m` | Yes (`test_telemetry_faults_and_long_day_generated`) |
| `TELEMETRY_GAP` | `tick.telemetry is None`. | `MEDIUM` | `telemetry_faults` Frame 4 (`telemetry=None`) | `MEDIUM` alert at `unknown` zone | Yes (`test_telemetry_faults_and_long_day_generated`) |
| `SENSOR_CONFLICT` | `det.zone_mentioned` present, `tel` present, and `det.zone_mentioned != tel.zone`. Clamps detection `confidence <= 0.5`. | `MEDIUM` | `sensor_conflict` Frame 1 (`tel.zone="garage"`, text `"at main gate"`) | `MEDIUM` `SENSOR_CONFLICT`; detection confidence lowered to `0.5` | Yes (`test_sensor_conflict_flagged_and_lowers_trust`) |

*(Note: "Theft" is not a standalone rule; unauthorized night presence/loitering/forced gate cover theft indicators via `AFTER_HOURS_PRESENCE`, `LOITER`, `UNKNOWN_VEHICLE_NIGHT`, and `HAZARD:forced_gate`. "Unexpected delivery" is not tracked separately from `UNKNOWN_VEHICLE_NIGHT` / `REPEAT_VISIT`.)*

---

## 7. Telemetry Integration

- **Simulated Telemetry Fields (`Telemetry` in `pipeline/models.py`):** `zone: str`, `x: float`, `y: float`, `alt_m: float`, `battery_pct: float`, `gps_ok: bool`, `docked: bool` (entire `telemetry` object may be `None`).
- **Timestamp & Timezone Handling (`pipeline/time_utils.py`):** Frame timestamps are parsed via `parse_frame_ts(ts, "Asia/Kolkata")`, converting any UTC or offset timestamp into `ZoneInfo(PROPERTY_TZ)`. Host `datetime.now()` is **never** used for scenario logic, dwell, or business hours.
- **Correlation with Visual Observations:**
  - If visual perception extracts a specific `det.zone_mentioned` (e.g., `"main_gate"`), it takes precedence for placing the detection/event (`det_zone = det.zone_mentioned or telemetry_zone`) and triggers `SENSOR_CONFLICT` if `det.zone_mentioned != telemetry.zone`, lowering detection confidence to `<= 0.5`.
  - If `det.zone_mentioned` is `None`, the system falls back to `telemetry.zone` (or `"unknown"` if telemetry is `None`).
  - Telemetry `(x, y)` directly positions the `DRONE` icon on the dashboard SVG map; injected frames resolve `(x, y)` to the centroid of the selected zone's polygon in `data/property.json`.

---

## 8. Video Indexing and Retrieval

Implemented in `storage/db.py` and `storage/index.py` (`FrameIndex`). Indexing runs **inline during streaming ingestion** (`process_ticks`), not post-hoc batch.

- **Database Schema (9 SQLite Tables/Virtual Tables):**
  1. `frames(frame_id PK, ts, ts_epoch, zone, telemetry_json, caption, provider_mode)` — indexed on `(ts_epoch)`, `(zone, ts_epoch)`.
  2. `entities(entity_id PK, canonical_type, attrs_json, first_seen_ts, first_seen_epoch, last_seen_ts, last_seen_epoch, last_zone, state, visits_today, visit_date, maybe_same_as, is_familiar)`.
  3. `detections(id PK, frame_id FK, entity_id FK, canonical_type, raw_label, attrs_json, activity, zone, hazard_flags_json, confidence)`.
  4. `sightings(id PK, entity_id FK, frame_id FK, ts, ts_epoch, zone, confidence)`.
  5. `visits(id PK, entity_id FK, enter_ts, enter_epoch, exit_ts, exit_epoch, zones_json)`.
  6. `events(id PK, frame_id FK, ts, kind, entity_id, zone, text)`.
  7. `alerts(id PK, rule_id, severity, status, entity_id, zone, ts, ts_epoch, updated_ts, closed_ts, evidence_frame_ids_json, explanation, why_not_higher, recommended_action, drone_task)`.
  8. `frames_fts` (`VIRTUAL TABLE USING fts5(frame_id UNINDEXED, zone, caption, canonical_types, attrs_text, tokenize='porter unicode61')`).
  9. `summaries(id PK, level, bucket_key, start_ts, end_ts, text)`.
- **Query Methods (`FrameIndex`):**
  - **By time:** `by_time(start, end, zone=None)` -> ISO timestamps converted to `ts_epoch` in `PROPERTY_TZ`.
  - **By object/vehicle/person/attrs:** `by_object(canonical_type=None, attrs=None, entity_id=None, time_range=None)` -> SQL `JOIN` over `frames` and `detections`.
  - **By entity history:** `timeline(entity_id)` -> returns `entity`, `sightings`, `visits`, `events`, `alerts`.
  - **Full-text & hybrid search:** `search(text, k=20, mode="expanded")` supports:
    - `fts_raw`: BM25 over `caption` only.
    - `expanded` (default): strips English stop words, expands `TYPE_SYNONYMS` (`truck` -> `truck OR pickup OR f150 OR ranger OR lorry OR flatbed OR hilux`), searches across `zone, caption, canonical_types, attrs_text` (including indexed time tags `midnight`, `noon`, `morning`, `night`), falling back from `AND` to `OR` when multi-token `AND` returns 0 hits.
    - `hybrid`: Reciprocal Rank Fusion (`1 / (60 + rank)`) combining `expanded` FTS5 + structured `by_object`.
  - **Semantic / Dense Vector Search:** **Not implemented** (no embedding model or vector store in prototype).
- **Real Supported Query Examples:**
  - `GET /query?q=show+all+truck+events` -> matches `"Blue Ford F150"`, `"pickup F-150"`, and `"White lorry"`.
  - `GET /query?start=2026-12-19T00:00:00+05:30&end=2026-12-19T01:00:00+05:30&zone=main_gate` -> frames `[3, 4, 5, 6]` in `midnight_loiter`.
  - `GET /query?type=person` or `GET /query?entity_id=truck_001` -> object/entity-filtered frames.

---

## 9. Dashboard

Single-page dark-ops interface at `GET /` (`static/index.html`):

- **Header Bar:** Property title + `PROPERTY_TZ`, scenario selector (`normal_day`, `midnight_loiter`, etc.), **Replay Scenario** (`POST /replay`), **Clear Memory** (`POST /reset`), and live mode pill (`LLM: LIVE (Gemini)` vs `MODE: DETERMINISTIC FALLBACK`).
- **Summary & KPI Banner:** One-sentence scenario summary (`GET /summary`) + KPI pills (`Frames`, `Entities`, `Open Alerts`, `Closed Alerts`).
- **Left Column:**
  1. **Property Zone Map & Telemetry Replay:** `<svg id="property-map">` drawing all 5 zone polygons (`main_gate`, `garage`, `loading_dock`, `north_fence`, `dock`) colored by sensitivity, live `DRONE` circle + detected entity markers, `Play`/`Pause`, `1x`/`2x`/`5x` speed, scrubber slider, and active frame telemetry/caption readout.
  2. **Inject Live Frame (Dynamic Test):** 4 quick presets (`Midnight intruder`, `Noon delivery`, `Garage smoke`, `Sensor conflict`), timestamp/zone/altitude/battery/GPS inputs, **Inject Text Frame** (`POST /frames/inject`), plus file picker + **Analyze Image / VOD** (`POST /frames/inject-image`) with live per-frame progress (`#media-progress`).
  3. **Frame-by-Frame Index Search:** Query text box, object `type` filter, retrieval mode selector (`expanded` / `hybrid` / `fts_raw`), and clickable results jumping the scrubber to the matched `frame_id`.
- **Right Column:**
  1. **Alerts & Recommended Actions:** Severity-colored cards showing `rule_id`, `zone`, `status`, `explanation`, `why_not_higher`, `recommended_action`, and clickable `Frame #...` evidence buttons.
  2. **Entity Memory & Visits:** Card grid showing `entity_id`, type badge, attributes, `visits_today`, `last_zone`, `dwell_current_zone_s`, `is_familiar`, and `maybe_same_as` flag.
  3. **Event Log:** Timestamped lines synced to playback scrubber (toggleable).
  4. **Ask the Agent (Grounded Q&A):** 4 preset question chips + free-text box (`POST /chat`) displaying `mode`, `tools_used`, grounded answer text, and clickable cited `Frame #...` buttons.
- **Note on Analytics Panel:** Only aggregate counts (`Frames`, `Entities`, `Open Alerts`, `Closed Alerts`) are shown in the KPI strip; there are no historical trend charts or precision/recall graphs in the UI.
- **Best Screenshots for the Report:**
  1. `midnight_loiter` replay showing `CRITICAL LOITER` + `HIGH AFTER_HOURS_PRESENCE` + evidence jump + SVG map at `main_gate`.
  2. `noon_loiter_benign` showing `LOITER` capped at `INFO` (`why_not_higher` visible) proving context sensitivity.
  3. `repeat_vehicle` entity card (`Visits: 2`) + `Ask the Agent` answering F150 visits with cited `#1, #2, #4, #5`.
  4. Live VOD/image injection (`building on fire.mp4` or smoke preset) showing `CRITICAL HAZARD` + `"show all truck events"` search hits.

---

## 10. Testing and Validation

### Automated Test Suites (`tests/`)

| Test ID | File / Scenario | Input | Expected Result | Actual Result | Status |
|---|---|---|---|---|---|
| `T01` | `test_slice1.py::test_truck_logged_correctly` | Frame 1 `"A blue Ford F150 is parked near the garage."` at `12:00` | `canonical_type="truck"`, `Ford F150`, event `"Blue Ford F150 ... garage, 12:00."` | Passed (`28 passed` run) | **PASS** |
| `T02` | `test_slice1.py::test_messy_synonyms_normalized` | `"Reddish pickup F-150 ...; person in delivery uniform"`, blank frame, `"White lorry"` | Normalized `truck`/`person`, blank frame `0` detections | Passed | **PASS** |
| `T03` | `test_slice1.py::test_midnight_boundary_and_timezone` | `23:59:59+05:30`, `00:00:00+05:30`, `18:30:00+00:00` | All resolve to `Asia/Kolkata`, `dt=1.0s`, outside biz hours | Passed | **PASS** |
| `T04` | `test_slice1.py::test_out_of_order_frames_and_duplicates` | Out-of-order frames `[3, 1, 1, 2]` across midnight | Reordered & deduped to `[1, 2, 3]` | Passed | **PASS** |
| `T05` | `test_slice1.py::test_scenarios_generated_deterministically` | Two calls to `generate_all()` | Byte-identical `.jsonl` & `.truth.json` | Passed | **PASS** |
| `T06` | `test_slice1.py::test_gemini_perception_falls_back_without_key` | `GeminiPerceptionProvider(api_key="")` | Falls back (`provider_mode="deterministic_fallback"`) | Passed | **PASS** |
| `T07` | `test_slice2.py::test_repeat_vehicle_counts_two_visits` | `repeat_vehicle.jsonl` (09:00 & 14:30) | `1` truck entity, `visits_today == 2`, `visit #2` event | Passed | **PASS** |
| `T08` | `test_slice2.py::test_lookalikes_not_merged` | `lookalikes.jsonl` (F150, Ranger, Sprinter `VN-101`, Transit `VN-202`) | `2` trucks (`F150`, `Ranger`), `2` vans (distinct plates) | Passed | **PASS** |
| `T09` | `test_slice2.py::test_ambiguous_match_sets_maybe_same_as_without_merging` | `merge_threshold=0.75`, F150 then `"Blue pickup"` 20m later | `2` truck entities, `trucks[1].maybe_same_as == truck_001` | Passed | **PASS** |
| `T10` | `test_slice2.py::test_memory_survives_restart_and_tracks_dwell` | Frames across `23:59:50 -> 00:00:50` then new `Database`/`EntityMemory` at `00:02:20` | `1` entity, `1` visit across midnight, `dwell_seconds == 150.0` | Passed | **PASS** |
| `T11` | `test_slice3.py::test_alert_raised_at_midnight` | `midnight_loiter.jsonl` | `1` closed `HIGH`/`CRITICAL` `LOITER` alert with `recommended_action` | Passed | **PASS** |
| `T12` | `test_slice3.py::test_same_behaviour_noon_not_high_severity` | `noon_loiter_benign.jsonl` | Zero `HIGH`/`CRITICAL` alerts; `LOITER` `INFO`/`LOW` | Passed | **PASS** |
| `T13` | `test_slice3.py::test_no_alert_spam_on_dwell_and_escalates_streaming` | 6 consecutive midnight loiter frames | Opens on frame 2, `1` alert total, evidence `[1..6]` | Passed | **PASS** |
| `T14` | `test_slice3.py::test_sensor_conflict_flagged_and_lowers_trust` | `sensor_conflict.jsonl` | `SENSOR_CONFLICT` raised, detection `confidence <= 0.5` | Passed | **PASS** |
| `T15` | `test_slice3.py::test_emergency_critical_immediate` | `emergency.jsonl` fed frame 1 then rest | `CRITICAL` `HAZARD` on frame 1 (`0` latency); `>=3` total | Passed | **PASS** |
| `T16` | `test_slice3.py::test_telemetry_faults_and_long_day_generated` | `telemetry_faults.jsonl` & `long_day.jsonl` | All 4 health alerts raised; `long_day >= 2000` frames | Passed | **PASS** |
| `T17` | `test_slice4.py::test_query_all_truck_events` | `messy_inputs.jsonl` + `"show all truck events"` | `hit_ids == [1, 2, 4]` | Passed | **PASS** |
| `T18` | `test_slice4.py::test_by_time_midnight_window_and_timeline` | `midnight_loiter.jsonl` `00:00–01:00` | Frames `[3, 4, 5, 6]`, `1` person, `4` sightings, `1` visit | Passed | **PASS** |
| `T19` | `test_slice4.py::test_api_works_without_api_key_and_autoseeds` | `GEMINI_API_KEY` unset, `/healthz`, `/query`, `/frames/inject` | `200 OK`, `llm_mode="deterministic_fallback"`, `6` seeded frames | Passed | **PASS** |
| `T20` | `test_slice4.py::test_rate_limit_and_size_cap` | `600`-char text; 3 injects with `llm_rate_limit=2` | `422` on oversize; `429` on 3rd inject | Passed | **PASS** |
| `T21` | `test_slice5.py::test_root_serves_dashboard_html` | `GET /` | `200 OK` HTML with map, inject form, scenario selector | Passed | **PASS** |
| `T22` | `test_slice5.py::test_injected_frame_uses_zone_coordinates_and_summary` | Inject at `garage` + `GET /summary` | `(x, y)` in garage polygon; grounded summary | Passed | **PASS** |
| `T23` | `test_slice5.py::test_dockerfile_and_dockerignore_valid` | Inspect `Dockerfile` & `.dockerignore` | `python:3.11-slim`, `uvicorn`, `.env`/`.venv` ignored | Passed | **PASS** |
| `T24` | `test_slice6.py::test_eval_harness_runs_all_and_writes_markdown` | `evaluate_all()` on all 11 scenarios | `alert_recall>=0.9`, `benign_high_fp==0`, `held_out_night_yard` in MD | Passed | **PASS** |
| `T25` | `test_slice6.py::test_experiments_produce_comparative_metrics` | `run_experiments()` (`E1–E3`) | `E1` improves/ties, `E3` lowers benign FPs | Passed | **PASS** |
| `T26` | `test_slice7.py::test_hierarchical_summaries_bounded_context_on_long_day` | `long_day.jsonl` (2,120 frames) | `minute`, `>=24` hour, `>=1` day rows; hour chars `<15000` | Passed | **PASS** |
| `T27` | `test_slice7.py::test_qa_cites_frame_ids_and_matches_structured_counts` | `repeat_vehicle` + Q&A prompts | Cites `#1, #4`, reports `2` visits | Passed | **PASS** |
| `T28` | `test_slice7.py::test_chat_endpoint_fallback_and_rate_limit` | `POST /chat` + `GET /summaries` (`limit=3`) | `200 OK` grounded alert answer; `429` on 4th call | Passed | **PASS** |
| `T29–T32` | `tests/test_slice8_vision.py` (4 tests: fallback image, mocked Gemini image, MIME/size validation, `POST /reset`) | Base64 JPEG + invalid MIME/size + `/reset` | `200`/`422` & clean `0`-frame reset | Written after Slice 7; earlier run had 1 test assertion fix, **post-fix run NOT YET VERIFIED** | **UNVERIFIED (post-edit)** |

### Evaluation Harness & Benchmark Results (Verified Command Outputs)
- **Full Scenario Eval (`.\.venv\Scripts\python.exe -m eval.run --bench-100k`, saved in `eval/results/20261218T172758Z.md`):**
  - **11 scenarios (`2,167` total frames incl. held-out `held_out_night_yard`):** `alert_P = 0.830`, `alert_R = 1.000`, `benign_high_FP = 0`, `entity_acc = 1.000`, `visit_acc = 1.000`, `query_recall@10 = 0.955`, `max_p95_ms = 5.93 ms`, `llm_calls = 0`, `llm_tokens = 0`.
  - **Held-out (`held_out_night_yard`, 7 frames):** `alert_P = 0.75`, `alert_R = 1.00`, `benign_high_FP = 0`, `entity_acc = 1.00`, `visit_acc = 1.00`, `Recall@10 = 1.00`, `32.6` ingest FPS, `5.43 ms` p95 query.
  - **100k-Frame FTS5 Benchmark:** `bulk_ingest = 126,473 frames/s (0.79s)`, `p95_query_ms = 8.58 ms`.
- **Experiments (`.\.venv\Scripts\python.exe -m eval.experiments` + `tools.probe_gemini`, recorded in `docs/EXPERIMENTS.md`):**
  - **E1 (Retrieval):** `fts_raw` Recall@10 = `0.485` -> `expanded` = `0.955` (`hybrid` = `0.955`).
  - **E2 (Merge threshold sweep `0.35..0.90`):** Flat `1.000` entity/visit accuracy across all thresholds (hard conflict gates prevented false merges before soft threshold decided; flagged as honest negative finding requiring partial-attribute stress data).
  - **E3 (Context modifiers):** Naive rules `benign_FP = 2`, `alert_P = 0.739` -> Context-aware `benign_FP = 0`, `alert_P = 0.830`, `alert_R = 1.000`.
  - **E4 (Live Vision model latency probe):** `gemini-3.8-flash` / `3.7` / `3.5` timed out (`>20s`), `3.5-flash-lite` returned `HTTP 503`, while `gemini-3.1-flash-lite` succeeded in **`1.91s`** (`gemini-flash-latest` in `3.27s`).

### False-Positive / False-Negative Risks & Untested Areas
- **False-positive risk:** Directional phrases (`"walking toward loading dock"` while drone is at `main_gate`) trigger `SENSOR_CONFLICT` (`noon_loiter_benign` Frame 4). Also, `alert_P = 0.33` on `long_day` in eval arises because `long_day.truth.json` only labels `LOITER` while the engine also appropriately emits `AFTER_HOURS_PRESENCE` and `REPEAT_VISIT`.
- **False-negative risk:** `DeterministicPerceptionProvider` misses synonyms outside `TYPE_SYNONYMS` (e.g., `"SUV crossover"`, `"delivery motorbike"`), and `telemetry_faults` query `"north fence patrol"` scored `Recall@10 = 0.50` because Frame 2 omitted the word `"patrol"`.
- **Not tested:** Live multi-user load testing on Render, real-time `GeminiPerceptionProvider` accuracy vs deterministic extraction on full scenarios (live Gemini was only probed on Vision PNG + manual `.mp4` UI uploads), and `tests/test_slice8_vision.py` after the final edits.

---

## 11. Sample Outputs (Actual Verified Outputs from Implementation)

1. **Normal Day Vehicle & Person Logs (`normal_day`):**
   - `"Silver Honda Civic entering at main_gate, 09:05."`
   - `"Silver Honda Civic parked at garage, 09:06."`
   - `"White Mercedes Sprinter reversing at loading_dock, 11:30."`
   - `"Person in delivery uniform walking at loading_dock, 11:30."`
   - `"Blue Ford F150 parked at garage, 12:00."` *(Alerts: `[]`)*
2. **Repeat Vehicle Visit (`repeat_vehicle`):**
   - Events: `"Blue Ford F150 entering at main_gate, 09:00."`, `"Blue Ford F150 re-entered at main_gate, 14:30 (visit #2 today)."`
   - Alert: `REPEAT_VISIT` (`INFO`, `closed`, `main_gate`, frames `[4]`): `"Vehicle truck_001 made visit #2 today at main_gate, 14:30."` -> Action: `"Cross-check gate log for repeat visits at main_gate; flag if unscheduled."`
3. **Midnight Loitering Alert (`midnight_loiter`):**
   - `AFTER_HOURS_PRESENCE` (`HIGH`, `closed`, `main_gate`, frames `[2, 3, 4, 5]`): `"Unfamiliar person present in restricted main_gate after hours (00:02)."`
   - `LOITER` (`CRITICAL`, `closed`, `main_gate`, frames `[2, 3, 4, 5]`): `"Person loitering (dwell 151s at main_gate, outside business hours, high-sensitivity zone, sustained dwell >= 150s) at 00:02."` | `why_not_higher`: `"Maximum severity (CRITICAL)."` | `recommended_action`: `"Dispatch guard to main_gate; keep drone on station; flag clip for review."`
4. **Daytime Delivery Suppression (`noon_loiter_benign`):**
   - `LOITER` (`INFO`, `closed`, `main_gate`, frames `[1, 2, 3]`): `"Person loitering (dwell 120s at main_gate, high-sensitivity zone) at 12:02."` | `why_not_higher`: `"Capped at INFO: during business hours, delivery uniform / familiar entity."` *(plus unintended `SENSOR_CONFLICT` on Frame 4 `"walking toward loading dock"`).*
5. **Safety Hazard Alerts (`emergency`):**
   - `HAZARD` (`CRITICAL`, `open`, `garage`, `[1]`): `"Immediate hazard (fire, smoke) detected at garage, 16:20."` -> `"Trigger emergency response at garage immediately; dispatch on-site team and emergency services."`
   - `HAZARD` (`CRITICAL`, `open`, `loading_dock`, `[2]`): `"Immediate hazard (person_down) detected at loading_dock, 16:25."`
   - `HAZARD` (`CRITICAL`, `open`, `main_gate`, `[3]`): `"Immediate hazard (forced_gate) detected at main_gate, 01:15."`
6. **Sensor Conflict (`sensor_conflict`):**
   - `SENSOR_CONFLICT` (`MEDIUM`, `closed`, `garage`, `[1]`): `"Telemetry reports garage but frame describes main_gate at 13:10."` -> `"Audit GPS/compass drift between garage and main_gate; lower detection confidence."`
7. **Historical Frame Search (`normal_day`, `"show all truck events"`):**
   - Returned `frame_ids: [5]` (`"Blue Ford F150 spotted parked near garage."`).
8. **Follow-up Q&A (`QueryAgent`, deterministic fallback):**
   - Q: `"What objects were in the video?"` (`normal_day`) -> `"Across 6 frames, tracked 4 entity(ies) [car: 2 detections, person: 1 detections, truck: 1 detections, van: 1 detections]: silver Honda Civic (1 visit); person (delivery uniform) (1 visit); white Mercedes Sprinter (1 visit); blue Ford F150 (1 visit). Open alerts: 0, closed alerts: 0. Timeline spans 5 hourly segment(s)."` (`cited_frame_ids: [2, 4, 5]`, `tools_used: ['stats', 'entities', 'summaries(hour)']`).
   - Q: `"How many times did the blue Ford F150 enter?"` (`repeat_vehicle`) -> `"blue Ford F150 (truck_001) recorded 2 visit(s) across frames [1, 2, 4, 5]."` (`cited_frame_ids: [1, 2, 4, 5]`, `tools_used: ['stats', 'entities', 'visits']`).

---

## 12. AI Development Process (Traceable to `docs/PROMPT_LOG.md`)

- **Tools Used:** Google Antigravity IDE/Agent (`Gemini`) with structured project rules (`AGENTS.md`, `.agents/rules/evidence-log.md`) and 11 domain/workflow skills (`.agents/skills/*/SKILL.md`).
- **Pre-Prompt Human Thinking:** Captured in `docs/00_MY_THINKING.md`, defining property-owner pain points, why stateful memory beats grep scripts, and explicit non-goals.
- **Process & Architecture Decisions:** Vertical-slice TDD workflow (`/plan` -> `/build-slice` 1–7 + Path 2 Vision extension), SQLite WAL + FTS5 instead of separate vector DB + Vercel frontend, deterministic fallback parity on every LLM route.
- **Specific Failures & Developer Corrections (Logged in `docs/PROMPT_LOG.md`):**
  1. `evidence-log.md` lacked `trigger: always_on` and `.agents/workflows/*.md` were deprecated; fixed workspace config before Slice 1.
  2. `F-150` initially risked plate regex collision and midnight visits risked date-rollover splits; fixed in Slice 2.
  3. Slice 3 tests caught `LOITER` omitting prior dwell frames and `\band\b` splitting `"smoke and fire"` into 2 `HAZARD` alerts; fixed clause regex & seeded dwell evidence.
  4. Slice 4 tests caught `"person departed"` spawning a phantom `person_002` entity; added clearance-clause skipping.
  5. Slice 6 evals hit Windows `PermissionError [WinError 32]` on temp SQLite unlinks; fixed `Database._connect()` with deterministic `@contextmanager` closing.
  6. Live Vision debugging caught: (a) silent error swallowing behind `"set GEMINI_API_KEY"`, (b) stale text-box `hint_text` polluting VOD frame 1, (c) deprecated `gemini-2.0-flash` HTTP 404, and (d) `gemini-3.5/3.7/3.8-flash` >20s timeouts—resolved via live 7-model probe (`tools/probe_gemini.py`) selecting `gemini-3.1-flash-lite` (`1.91s`).
  7. Review of `00_MY_THINKING.md` caught overclaimed delivery-completion tracking (`completed/pending/uncertain`), corrected before report drafting.

---

## 13. Scalability Analysis

| Dimension | Current Prototype Implementation | Bottlenecks at 10x / 100x | Production Architecture Path |
|---|---|---|---|
| **Ingestion & Write Lock** | Single-process FastAPI + `threading.Lock` serializing SQLite writes (`99.6 FPS` streaming on `long_day`, capped at `5000` frames in demo DB). | SQLite single-writer lock & per-call `connect()/close()` saturate under concurrent multi-drone bursts. | Kafka / Redis Streams ingest partitioned by `(property_id, drone_id)` feeding stateless workers. |
| **Database & Storage** | Single SQLite file (`/tmp/drone_agent.db` ephemeral on Render free tier). | Ephemeral container restarts wipe injected data; >100k–1M rows degrade single-node joins/rebuilds. | Managed PostgreSQL + TimescaleDB (high-frequency telemetry) + S3/GCS (raw video clips) partitioned by property/day. |
| **Frame Search** | SQLite FTS5 (`8.58 ms` p95 at 100k synthetic rows, `126,473 frames/s` bulk insert). | Lexical-only FTS5 misses visual similarity without exact/synonym keywords. | Hybrid BM25 + dense vector embeddings (`pgvector` / Qdrant) generated asynchronously by workers. |
| **VLM / LLM Cost & Latency** | Text simulation in bulk; live Vision calls `gemini-3.1-flash-lite` per browser-sampled keyframe (`~1.91s`/frame). | 100 drones at 1 fps = 8.64M VLM calls/day (prohibitive cost, latency, and quota exhaustion). | Edge motion/YOLO detector on dock/drone -> keyframe deduplication -> VLM called only on novel/ambiguous crops. |
| **Long-Duration Context** | `minute -> hour -> day` summaries in SQLite keep Q&A context bounded (`<15k` chars for 24h `long_day`). | Unbounded retention over months inflates summary scans. | Rolling TTL/archival of minute summaries after 7 days; keep entities, alerts, and daily summaries long-term. |
| **Alert State** | In-DB `alerts` table queried per frame per `(rule_id, entity_id, zone)`. | Multi-drone cross-zone handoffs and 100-property fan-out overload relational polling. | Redis open-alert state store + webhook/SMS/pager escalation router with maintenance-window suppression. |

---

## 14. Limitations and Future Scope

1. **Directional Zone Parsing (`SENSOR_CONFLICT` FP):** Phrase `"walking toward loading dock"` triggers false sensor conflict when the drone is over `main_gate`. *Fix:* Distinguish target-motion prepositions (`toward`, `heading to`) from current-location prepositions (`at`, `in`, `near`).
2. **Delivery Reconciliation:** Expected-vs-actual delivery schedule (`completed` / `pending` / `uncertain`) is not implemented. *Future:* Ingest delivery manifest windows and reconcile against `visits` in `loading_dock`.
3. **E2 Re-ID Stress Dataset:** Hard gates kept `E2` flat at `1.000` across `0.35..0.90`. *Future:* Add noisy partial-attribute clips/scenarios (lighting shifts, occluded plates) to properly calibrate `merge_threshold`.
4. **People & Unseen Look-alikes:** No non-biometric visual embeddings (Re-ID feature vectors) exist; two identical unplated white vans >30s apart or two people in dark hoodies merge.
5. **Ephemeral Render Disk & Cold Starts:** Free-tier Render wipes `/tmp/drone_agent.db` on idle sleep (~30–50s wake-up) and loses live uploaded VODs across restarts.
6. **Test & CI Gaps:** Complete post-Slice-8 verification (`pytest -v` for all 32 tests) and add automated browser Playwright checks + live Gemini eval comparisons (`E1` perception F1).

---

## 15. Feature Implementation Checklist

| Feature | Status | Evidence / File |
|---|---|---|
| Property config (zones, polygons, sensitivity, biz hours, allowlist) | **Implemented** | `data/property.json` |
| Seeded simulated telemetry + frame generator (11 scenarios incl. held-out) | **Implemented** | `data/gen.py` |
| Frame-timestamp TZ normalization & out-of-order buffer | **Implemented** | `pipeline/time_utils.py`, `pipeline/ingest.py` |
| Deterministic synonym-normalized perception + Gemini text fallback | **Implemented** (text live path not benchmarked end-to-end) | `pipeline/perception.py` |
| Image & MP4 VOD Vision ingestion (`gemini-3.1-flash-lite` + fallback) | **Implemented** (`test_slice8_vision.py` unverified after latest edit) | `pipeline/vision.py`, `tools/ingest_vod.py` |
| Persistent entity memory, hard gates, `maybe_same_as`, visits, dwell | **Implemented** | `pipeline/memory.py` |
| Streaming context-sensitive rules, dedupe, escalation, recommendations | **Implemented** (minor `toward`-zone FP edge case) | `pipeline/rules.py` |
| Sensor cross-check (`SENSOR_CONFLICT`) & drone health rules | **Implemented** | `pipeline/rules.py` |
| Frame-by-frame SQLite WAL + FTS5 index (`by_time`, `by_object`, `search`) | **Implemented** | `storage/db.py`, `storage/index.py` |
| Hierarchical `1m -> 1h -> 1d` summaries | **Implemented** | `pipeline/summaries.py` |
| Grounded tool-calling `QueryAgent` (`/chat`) + fallback | **Implemented** | `pipeline/query_agent.py` |
| FastAPI server, rate limiter, size caps, auto-seed, `/reset` | **Implemented** | `api/app.py` |
| Single-page dark ops dashboard (SVG map, replay, inject, search, chat) | **Implemented** (verified manually by user; automated browser MCP unavailable) | `static/index.html` |
| Single-container Docker packaging & Render public deployment | **Implemented** (`https://flytbase-kit.onrender.com/`) | `Dockerfile`, `render.yaml` |
| Eval harness (`E1–E4`), 100k FTS5 benchmark, & `pytest` suite | **Implemented** (Slices 1–7 `28/28` PASS; Slice 8 `4` tests need fresh run) | `eval/run.py`, `eval/experiments.py`, `tests/` |
| Dense neural embeddings / vector search (`pgvector`) | **Not Implemented** | Cut for time; lexical FTS5 + synonyms + RRF used instead |
| Delivery completion tracking (`completed` / `pending` / `uncertain`) | **Not Implemented** | Deferred to next steps |
| Autonomous drone flight control / multi-drone fleet orchestration | **Not Implemented** | Text `drone_task` recommendations only |
