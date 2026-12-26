import base64
import binascii
import os
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from api.sessions import Session, SessionStore
from data.catalog import SCENARIO_INFO
from data.gen import DEFAULT_SCENARIOS_DIR
from pipeline.detector import OnnxDetector
from pipeline.image_perception import detect_objects
from pipeline.ingest import load_scenario_jsonl
from pipeline.models import Detection, FrameTick, Telemetry
from pipeline.perception import DeterministicPerceptionProvider, GeminiPerceptionProvider, PerceptionProvider
from pipeline.query_agent import entity_label
from pipeline.rules import RULES_CATALOG, load_property_config
from pipeline.runner import process_ticks
from pipeline.summaries import build_hierarchical_summaries, one_sentence_summary
from pipeline.video_scan import VideoScan
from pipeline.vision import PrecomputedPerceptionProvider, VisionPerceptionProvider

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
MAX_FRAMES_IN_DB = 5000


class SlidingWindowRateLimiter:
    """Simple per-IP sliding-window rate limiter for LLM-capable endpoints."""

    def __init__(self, max_requests: int = 20, window_s: float = 60.0) -> None:
        self.max_requests = max(1, max_requests)
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, client_key: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._hits[client_key]
            cutoff = now - self.window_s
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.max_requests:
                raise HTTPException(status_code=429, detail="Rate limit exceeded; try again shortly.")
            q.append(now)


class ReplayRequest(BaseModel):
    scenario: str = Field(min_length=1, max_length=64)


class FrameRequest(BaseModel):
    ts: str = Field(min_length=1, max_length=64)
    zone: str = Field(min_length=1, max_length=64)
    alt_m: float = Field(default=30.0, ge=0.0, le=500.0)
    battery_pct: float = Field(default=85.0, ge=0.0, le=100.0)
    gps_ok: bool = True
    docked: bool = False


class InjectFrameRequest(FrameRequest):
    frame_text: str = Field(min_length=1, max_length=500)


class InjectImageRequest(FrameRequest):
    image_b64: str = Field(min_length=8, max_length=2_500_000)
    mime_type: str = Field(default="image/jpeg", pattern="^image/(jpeg|png|webp)$")
    hint_text: str = Field(default="", max_length=300)


class ScanStartRequest(BaseModel):
    fps: float = Field(ge=0.2, le=5.0)  # sampling rate the browser chose for this video's length


class ScanFrameRequest(BaseModel):
    n: int = Field(ge=0)
    image_b64: str = Field(min_length=8, max_length=2_500_000)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=300)


def create_app(
    *,
    db_path: Path | str | None = None,
    scenarios_dir: Path | None = None,
    property_cfg_path: Path | None = None,
    default_scenario: str = "real_patrol",
    llm_rate_limit: int | None = None,
) -> FastAPI:
    resolved_db = Path(db_path or os.environ.get("DB_PATH", "agent.db"))
    resolved_scenarios = Path(scenarios_dir or DEFAULT_SCENARIOS_DIR)
    property_cfg = load_property_config(property_cfg_path)
    property_tz = os.environ.get("PROPERTY_TZ", property_cfg.get("timezone", "Asia/Kolkata"))
    rate_limit = llm_rate_limit if llm_rate_limit is not None else int(os.environ.get("LLM_RATE_LIMIT", "20"))

    # Replays always use the deterministic reader: a 2,120-frame replay must not become 2,120 LLM calls.
    replay_perception = DeterministicPerceptionProvider()
    perception = GeminiPerceptionProvider()
    vision = VisionPerceptionProvider()
    detector = OnnxDetector.load_if_available()
    detector_lock = threading.Lock()  # one image at a time keeps memory flat on a small container
    store = SessionStore(resolved_db, property_cfg, property_tz)
    limiter = SlidingWindowRateLimiter(max_requests=rate_limit, window_s=60.0)

    def load_scenario(session: Session, name: str) -> int:
        """Replay a scenario into a session. The caller holds session.lock."""
        path = resolved_scenarios / f"{name}.jsonl"
        if name not in {p.stem for p in resolved_scenarios.glob("*.jsonl")}:
            raise HTTPException(status_code=404, detail=f"Unknown scenario '{name}'")
        session.reset(name)
        count = process_ticks(
            load_scenario_jsonl(path),
            db=session.db,
            perception=replay_perception,
            property_tz=property_tz,
            memory=session.memory,
            rules=session.rules,
        )
        build_hierarchical_summaries(db=session.db, property_tz=property_tz)
        return count

    def open_session(raw_id: str | None) -> Session:
        session = store.get(raw_id)
        with session.lock:
            if not session.scenario and (resolved_scenarios / f"{default_scenario}.jsonl").exists():
                load_scenario(session, default_scenario)
        return session

    def current_session(x_session_id: Annotated[str | None, Header(max_length=80)] = None) -> Session:
        return open_session(x_session_id)

    CurrentSession = Annotated[Session, Depends(current_session)]

    def check_rate(request: Request) -> None:
        # Behind the hosting proxy every visitor shares one socket address; the proxy appends the real one last.
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[-1].strip()
        limiter.check(forwarded or (request.client.host if request.client else "unknown"))

    def zone_center(zone_id: str) -> tuple[float, float]:
        polygon = property_cfg["zones"][zone_id]["polygon"]
        return (
            round(sum(p[0] for p in polygon) / len(polygon), 2),
            round(sum(p[1] for p in polygon) / len(polygon), 2),
        )

    def add_frame(
        session: Session, req: FrameRequest, text: str, provider: PerceptionProvider, detections: list[Detection] | None = None
    ) -> dict[str, Any]:
        """Push one live frame through the same pipeline a replay uses."""
        if req.zone not in property_cfg["zones"]:
            raise HTTPException(status_code=400, detail=f"Unknown zone '{req.zone}'")
        if session.db.count_frames() >= MAX_FRAMES_IN_DB:
            raise HTTPException(status_code=429, detail="Demo frame limit reached; replay a scenario to reset.")
        frame_id = session.db.max_frame_id() + 1
        x, y = zone_center(req.zone)
        tick = FrameTick(
            frame_id=frame_id,
            ts=req.ts,
            telemetry=Telemetry(
                zone=req.zone,
                x=x,
                y=y,
                alt_m=req.alt_m,
                battery_pct=req.battery_pct,
                gps_ok=req.gps_ok,
                docked=req.docked,
            ),
            frame_text=text,
            detections=tuple(detections) if detections is not None else None,
        )
        try:
            process_ticks(
                [tick], db=session.db, perception=provider, property_tz=property_tz, memory=session.memory, rules=session.rules
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Timestamp must be ISO-8601, e.g. 2026-12-19T00:15:00") from exc
        build_hierarchical_summaries(db=session.db, property_tz=property_tz)
        frame = session.index.frames_by_id([frame_id])[0]
        alerts = session.db.fetch_alerts()
        return {
            "frame": frame,
            "provider_mode": frame["provider_mode"],
            "alerts": alerts,
            "frame_alerts": [a for a in alerts if frame_id in a["evidence_frame_ids"]],
            "stats": session.index.stats(),
        }

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        open_session(None)
        yield
        store.close()

    app = FastAPI(title="Drone Security Analyst Agent", version="1.0.0", lifespan=lifespan)
    app.add_middleware(GZipMiddleware, minimum_size=2000)

    @app.get("/", include_in_schema=False)
    def root_dashboard() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", media_type="text/html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/summary")
    def get_summary(session: CurrentSession, request: Request) -> dict[str, Any]:
        facts = one_sentence_summary(session.db)
        if session.summary_cache is None or session.summary_cache[0] != facts:
            text, mode = facts, "deterministic_fallback"
            if session.agent.api_key:
                try:
                    check_rate(request)
                    text, mode = session.agent.phrase("Summarise this patrol in one sentence for the property owner.", facts)
                except HTTPException:
                    pass  # over the limit: the factual sentence is good enough
            session.summary_cache = (facts, {"summary": text, "mode": mode})
        return {**session.summary_cache[1], "stats": session.index.stats(), "active_scenario": session.scenario}

    @app.get("/healthz")
    def healthz(session: CurrentSession) -> dict[str, Any]:
        return {
            "status": "ok",
            "frames_count": session.db.count_frames(),
            "active_scenario": session.scenario,
            "llm_mode": "gemini" if perception.is_live_configured else "deterministic_fallback",
            "detector": "yolo26n" if detector else "unavailable",
            "property_tz": property_tz,
        }

    @app.get("/scenarios")
    def list_scenarios(session: CurrentSession) -> dict[str, Any]:
        names = {p.stem for p in resolved_scenarios.glob("*.jsonl")}
        ordered = [n for n in SCENARIO_INFO if n in names] + sorted(names - SCENARIO_INFO.keys())
        details = {n: dict(zip(("title", "about"), SCENARIO_INFO.get(n, (n, "")))) for n in ordered}
        return {"scenarios": ordered, "details": details, "active_scenario": session.scenario, "property": property_cfg}

    @app.get("/rules")
    def list_rules() -> dict[str, Any]:
        return {"rules": [asdict(spec) for spec in RULES_CATALOG.values()], "business_hours": property_cfg["business_hours"]}

    @app.post("/replay")
    def replay_scenario(req: ReplayRequest, session: CurrentSession) -> dict[str, Any]:
        with session.lock:
            count = load_scenario(session, req.scenario)
        return {"scenario": req.scenario, "frames_processed": count, "stats": session.index.stats()}

    @app.post("/reset")
    def reset_memory(session: CurrentSession) -> dict[str, Any]:
        with session.lock:
            session.reset("clean_session")
        return {"status": "reset", "active_scenario": session.scenario, "stats": session.index.stats()}

    @app.post("/frames/inject")
    def inject_frame(req: InjectFrameRequest, request: Request, session: CurrentSession) -> dict[str, Any]:
        check_rate(request)
        with session.lock:
            return add_frame(session, req, req.frame_text, perception)

    @app.post("/frames/inject-image")
    def inject_image_frame(req: InjectImageRequest, request: Request, session: CurrentSession) -> dict[str, Any]:
        """Gemini describes the picture when it can; otherwise the operator's hint, then the local detector."""
        check_rate(request)
        try:
            analysis = vision.analyze_image(
                image_b64=req.image_b64, mime_type=req.mime_type, ts=req.ts, zone=req.zone, hint_text=req.hint_text
            )
            found = None
            if detector is not None:
                with detector_lock:
                    found = detect_objects(
                        detector, session.tracker, base64.b64decode(req.image_b64), req.zone, session.upload_id
                    )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        boxes = [d.to_dict() for d in found[1]] if found else []
        use_detector = found is not None and analysis.result.provider_mode != "gemini" and not req.hint_text.strip()
        with session.lock:
            if use_detector and found is not None:
                result = add_frame(session, req, found[0], replay_perception, detections=found[1])
            else:
                result = add_frame(session, req, analysis.caption, PrecomputedPerceptionProvider(analysis.result))
        return {**result, "boxes": boxes, "vision_error": analysis.error_reason}

    def running_scan(session: Session) -> VideoScan:
        if session.scan is None:
            raise HTTPException(status_code=409, detail="This scan has expired. Start it again.")
        return session.scan

    @app.post("/scan/start")
    def start_scan(req: ScanStartRequest, request: Request, session: CurrentSession) -> dict[str, Any]:
        """Step 1 of a video scan. The browser then sends the video's frames in order."""
        check_rate(request)
        if detector is None:
            raise HTTPException(status_code=503, detail="Video scanning needs the detector, which is not installed on this server.")
        with session.lock:
            session.scan = VideoScan(fps=req.fps)
            return {"clip": session.scan.clip.name}

    @app.post("/scan/frame")
    def scan_frame(req: ScanFrameRequest, session: CurrentSession) -> dict[str, Any]:
        """Step 2, repeated: detect and track one frame. Order matters, because the tracker follows motion."""
        with session.lock:
            scan = running_scan(session)
            if detector is None or req.n != scan.count:
                raise HTTPException(status_code=409, detail=f"Expected frame {scan.count}, got {req.n}.")
            try:
                with detector_lock:
                    boxes = scan.add_frame(detector, base64.b64decode(req.image_b64))
            except (ValueError, binascii.Error) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"n": req.n, "boxes": boxes}

    @app.post("/scan/finish")
    def finish_scan(req: FrameRequest, request: Request, session: CurrentSession) -> dict[str, Any]:
        """Step 3: place the footage at a zone and time, then run memory, rules and index over it.

        Can be called again with another zone or time without scanning the video again.
        """
        check_rate(request)
        if req.zone not in property_cfg["zones"]:
            raise HTTPException(status_code=400, detail=f"Unknown zone '{req.zone}'")
        x, y = zone_center(req.zone)
        telemetry = Telemetry(req.zone, x, y, req.alt_m, req.battery_pct, req.gps_ok, req.docked)
        with session.lock:
            scan = running_scan(session)
            if not scan.count:
                raise HTTPException(status_code=400, detail="No frame of this video was scanned.")
            try:
                ticks = scan.ticks(telemetry, req.ts, property_tz)
            except (ValueError, OverflowError) as exc:
                raise HTTPException(status_code=400, detail="Timestamp must be ISO-8601, e.g. 2026-12-19T00:15:00") from exc
            session.reset("your_video")
            process_ticks(
                ticks, db=session.db, perception=replay_perception, property_tz=property_tz, memory=session.memory, rules=session.rules
            )
            build_hierarchical_summaries(db=session.db, property_tz=property_tz)
            return {"clip": scan.clip.name, "overlay": scan.clip.overlay(), "scanned": scan.count, "indexed": len(ticks)}

    @app.get("/query")
    def query_frames(
        session: CurrentSession,
        q: str | None = Query(default=None, max_length=300),
        type: str | None = Query(default=None, max_length=32),
        start: str | None = Query(default=None, max_length=64),
        end: str | None = Query(default=None, max_length=64),
        zone: str | None = Query(default=None, max_length=64),
        entity_id: str | None = Query(default=None, max_length=64),
        mode: str = Query(default="expanded", pattern="^(fts_raw|expanded|hybrid)$"),
        k: int = Query(default=20, ge=1, le=200),
    ) -> dict[str, Any]:
        """Search by words, object type, zone and time. Every filter given must match."""
        index = session.index
        try:
            window = {f["frame_id"] for f in index.by_time(start, end)} if start and end else None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="start and end must be ISO-8601 times") from exc
        if q:
            frames = index.search(q, k=200, mode=mode)
        elif type or entity_id:
            frames = index.by_object(canonical_type=type, entity_id=entity_id)
        else:
            frames = index.all_frames()
        frames = [
            f
            for f in frames
            if (window is None or f["frame_id"] in window)
            and (not zone or f["zone"] == zone)
            and (not type or any(d["canonical_type"] == type.lower() for d in f["detections"]))
            and (not entity_id or any(d["entity_id"] == entity_id for d in f["detections"]))
        ]
        return {
            "frame_ids": [int(f["frame_id"]) for f in frames[:k]],
            "count": len(frames[:k]),
            "total_matches": len(frames),
            "mode": mode,
            "frames": frames[:k],
        }

    @app.get("/alerts")
    def get_alerts(
        session: CurrentSession, status: str | None = Query(default=None, pattern="^(open|closed)$")
    ) -> dict[str, Any]:
        return {"alerts": session.db.fetch_alerts(status=status)}

    @app.get("/entities")
    def get_entities(session: CurrentSession, type: str | None = Query(default=None, max_length=32)) -> dict[str, Any]:
        entities = session.db.fetch_entities(canonical_type=type)
        for ent in entities:
            ent["label"] = entity_label(ent)
            ent["visits"] = session.db.fetch_visits(entity_id=ent["entity_id"])
            ent["dwell_current_zone_s"] = session.memory.dwell_seconds(ent["entity_id"], ent["last_zone"])
            ent["frame_ids"] = [int(s["frame_id"]) for s in session.db.fetch_sightings(ent["entity_id"])]
        return {"entities": entities}

    @app.get("/events")
    def get_events(session: CurrentSession) -> dict[str, Any]:
        return {"events": session.db.fetch_events()}

    @app.get("/frames")
    def get_frames(session: CurrentSession, limit: int = Query(default=250, ge=1, le=2500)) -> dict[str, Any]:
        return {"frames": session.index.all_frames()[:limit], "total": session.db.count_frames()}

    @app.get("/summaries")
    def get_summaries(
        session: CurrentSession, level: str | None = Query(default=None, pattern="^(minute|hour|day)$")
    ) -> dict[str, Any]:
        return {"summaries": session.db.fetch_summaries(level=level)}

    @app.post("/chat")
    def chat_with_agent(req: ChatRequest, request: Request, session: CurrentSession) -> dict[str, Any]:
        check_rate(request)
        return session.agent.answer(req.question)

    return app


app = create_app()
