"""Real-footage path: tracking, scene alerts, questions, visitor isolation and uploads."""
import base64
import io
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.app import STATIC_DIR, create_app
from data.gen import DEFAULT_SCENARIOS_DIR
from pipeline.detector import Box
from pipeline.ingest import load_scenario_jsonl
from pipeline.models import Detection, FrameTick, Telemetry
from pipeline.perception import DeterministicPerceptionProvider
from pipeline.query_agent import QueryAgent
from pipeline.question import in_window, parse_question
from pipeline.rules import RulesEngine
from pipeline.runner import process_ticks
from pipeline.tracker import Tracker
from storage.db import Database
from storage.index import FrameIndex


def car(x: float, y: float, kind: str = "car") -> Box:
    label = {"person": "pedestrian"}.get(kind, kind)
    return Box(label=label, conf=0.9, x1=x, y1=y, x2=x + 40, y2=y + 20)


def footage_tick(frame_id: int, ts: str, zone: str, detections: list[Detection]) -> FrameTick:
    telemetry = Telemetry(zone=zone, x=10, y=10, alt_m=30, battery_pct=90, gps_ok=True, docked=False)
    return FrameTick(frame_id=frame_id, ts=ts, telemetry=telemetry, frame_text="Footage frame.", detections=tuple(detections))


def seen(kind: str, track: str, box=(0.1, 0.1, 0.2, 0.2), activity: str = "stationary", **attrs: str) -> Detection:
    return Detection(
        canonical_type=kind, raw_label=kind, attrs=attrs, activity=activity, confidence=0.9, track_id=track, box=box
    )


def run(tmp_path: Path, ticks: list[FrameTick], **rule_options: bool) -> Database:
    db = Database(tmp_path / "footage.db")
    process_ticks(ticks, db=db, perception=DeterministicPerceptionProvider(), rules=RulesEngine(db=db, **rule_options))
    return db


@pytest.fixture
def patrol(tmp_path: Path) -> Database:
    return run(tmp_path, load_scenario_jsonl(DEFAULT_SCENARIOS_DIR / "real_patrol.jsonl"))


# ---------- Tracker ----------


def test_tracker_keeps_identity_when_the_camera_moves() -> None:
    jump = (1.0, 0.0, 100.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)  # the whole picture shifts 100 px right

    def ids(warp) -> list[int]:
        tracker = Tracker()
        first = tracker.update([car(100, 100), car(220, 100)])
        after = tracker.update([car(200, 100), car(320, 100)], *([warp] if warp else []))
        return [t.track_id for t, _ in first] + [t.track_id for t, _ in after]

    assert ids(jump) == [1, 2, 1, 2]
    assert ids(None) != [1, 2, 1, 2]


def test_tracker_votes_on_type_and_never_turns_a_car_into_a_person() -> None:
    tracker = Tracker()
    for kind in ("truck", "truck", "van"):
        [(track, _)] = tracker.update([car(100, 100, kind)])
    assert (track.track_id, track.canonical_type) == (1, "truck")
    [(other, _)] = tracker.update([car(100, 100, "person")])
    assert other.track_id != 1


# ---------- Memory and scene alerts ----------


def test_two_identical_cars_in_one_view_stay_two_entities(tmp_path: Path) -> None:
    pair = [seen("car", "a:1", color="white"), seen("car", "a:2", color="white")]
    db = run(tmp_path, [footage_tick(i, f"2026-12-18T12:00:0{i}", "car_park", pair) for i in (1, 2)])
    assert len(db.fetch_entities()) == 2


def test_trucks_blocking_the_gate_raise_one_alert(tmp_path: Path) -> None:
    queue = [seen("truck", f"g:{n}") for n in range(3)]
    db = run(tmp_path, [footage_tick(i, f"2026-12-18T12:00:0{i}", "main_gate", queue) for i in range(1, 9)])
    [alert] = db.fetch_alerts()
    assert (alert["rule_id"], alert["severity"]) == ("GATE_OBSTRUCTED", "MEDIUM")
    assert alert["explanation"].startswith("3 trucks")
    assert len(alert["subject_ids"]) == 3
    assert alert["recommended_action"]


def test_a_flickering_queue_is_one_alert_and_a_later_queue_is_a_second(tmp_path: Path) -> None:
    def tick(second: int, trucks: int) -> FrameTick:
        queue = [seen("truck", f"g:{n}") for n in range(trucks)]
        return footage_tick(second + 1, f"2026-12-18T12:00:{second:02d}", "main_gate", queue)

    flicker = [tick(s, 1 if s in (8, 9, 13) else 3) for s in range(18)]
    gone = [tick(s, 0) for s in range(18, 32)]
    back = [tick(s, 3) for s in range(32, 40)]
    db = run(tmp_path, flicker + gone + back)
    assert [a["rule_id"] for a in db.fetch_alerts()] == ["GATE_OBSTRUCTED"] * 2


def test_moving_trucks_do_not_block_the_gate(tmp_path: Path) -> None:
    queue = [seen("truck", f"g:{n}", activity="moving") for n in range(3)]
    db = run(tmp_path, [footage_tick(i, f"2026-12-18T12:00:0{i}", "main_gate", queue) for i in range(1, 9)])
    assert db.fetch_alerts() == []


@pytest.mark.parametrize(("people", "expected"), [(3, []), (4, ["GROUP_AT_VEHICLE"])])
def test_group_at_vehicle_needs_four_people(tmp_path: Path, people: int, expected: list[str]) -> None:
    scene = [seen("car", "p:car", box=(0.4, 0.4, 0.6, 0.6), color="dark")]
    scene += [seen("person", f"p:{n}", box=(0.45 + n * 0.02, 0.5, 0.46 + n * 0.02, 0.6)) for n in range(people)]
    db = run(tmp_path, [footage_tick(i, f"2026-12-18T12:00:0{i}", "car_park", scene) for i in range(1, 7)])
    assert [a["rule_id"] for a in db.fetch_alerts()] == expected


def test_roll_up_turns_many_vehicle_alerts_into_one(tmp_path: Path) -> None:
    ticks = [footage_tick(1, "2026-12-19T00:01:00", "access_road", [seen("car", f"n:{i}") for i in range(12)])]
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert len(run(tmp_path / "a", ticks).fetch_alerts()) == 1
    assert len(run(tmp_path / "b", ticks, roll_up=False).fetch_alerts()) == 12


def test_heading_towards_a_zone_is_not_a_sensor_conflict(tmp_path: Path) -> None:
    telemetry = Telemetry(zone="main_gate", x=10, y=10, alt_m=30, battery_pct=90, gps_ok=True, docked=False)
    text = "Courier in delivery uniform walking toward loading dock."
    db = run(tmp_path, [FrameTick(frame_id=1, ts="2026-12-18T12:00:00", telemetry=telemetry, frame_text=text)])
    assert db.fetch_alerts() == []


def test_person_in_the_car_park_is_not_a_car(tmp_path: Path) -> None:
    telemetry = Telemetry(zone="car_park", x=10, y=10, alt_m=30, battery_pct=90, gps_ok=True, docked=False)
    text = "Person walking through the car park."
    db = run(tmp_path, [FrameTick(frame_id=1, ts="2026-12-18T12:00:00", telemetry=telemetry, frame_text=text)])
    assert [e["canonical_type"] for e in db.fetch_entities()] == ["person"]


def test_real_patrol_end_to_end(patrol: Database) -> None:
    assert patrol.count_frames() == 49
    alerts = {a["rule_id"]: a for a in patrol.fetch_alerts()}
    assert set(alerts) == {"GATE_OBSTRUCTED", "GROUP_AT_VEHICLE", "UNKNOWN_VEHICLE_NIGHT"}
    for alert in alerts.values():
        assert alert["evidence_frame_ids"] and alert["recommended_action"] and alert["why_not_higher"]


# ---------- Questions ----------


def test_question_parser_reads_type_colour_zone_and_time() -> None:
    plan = parse_question("Show white trucks at the main gate between 5 and 6 pm")
    assert (plan.types, plan.color, plan.zone, plan.minutes) == (("truck",), "white", "main_gate", (17 * 60, 18 * 60))


def test_time_window_wraps_past_midnight() -> None:
    window = parse_question("what happened at night?").minutes
    assert window is not None
    assert in_window(23 * 60, window) and in_window(1, window) and not in_window(12 * 60, window)


def test_follow_up_keeps_the_previous_filters() -> None:
    first = parse_question("How many trucks were at the main gate?")
    follow = parse_question("What about the car park?", first)
    assert (follow.intent, follow.types, follow.zone) == ("objects", ("truck",), "car_park")
    assert parse_question("How many vans?", first).zone is None  # a fresh question starts clean


def test_answers_match_the_index(patrol: Database) -> None:
    agent = QueryAgent(db=patrol, index=FrameIndex(db=patrol), api_key="")
    result = agent.answer("Show all truck events")
    with_trucks = [f["frame_id"] for f in FrameIndex(db=patrol).all_frames() if any(d["canonical_type"] == "truck" for d in f["detections"])]
    assert result["answer"].startswith(f"{len(with_trucks)} matching frames")
    assert set(result["cited_frame_ids"]) <= set(with_trucks)


@pytest.mark.parametrize(("wording", "mode"), [("There were 3 trucks.", "gemini"), ("There were 7 trucks.", "deterministic_fallback")])
def test_gemini_wording_is_rejected_when_it_adds_a_number(tmp_path: Path, monkeypatch, wording: str, mode: str) -> None:
    db = Database(tmp_path / "guard.db")
    agent = QueryAgent(db=db, index=FrameIndex(db=db), api_key="fake")
    monkeypatch.setattr(agent, "_polish_with_gemini", lambda question, facts: wording)
    text, used = agent.phrase("How many trucks?", "3 trucks seen.")
    assert used == mode
    assert "7" not in text


# ---------- API ----------


@pytest.fixture
def client(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    app = create_app(db_path=tmp_path / "api.db", default_scenario="midnight_loiter")
    with TestClient(app) as test_client:
        yield test_client


FRAME = {"ts": "2026-12-19T00:15:00", "zone": "main_gate", "frame_text": "Person loitering near main gate."}


def test_visitors_do_not_share_a_replay(client: TestClient) -> None:
    alice, bob = {"X-Session-Id": "visitor-alice"}, {"X-Session-Id": "visitor-bob-1"}
    before = client.get("/healthz", headers=bob).json()["frames_count"]
    assert client.post("/reset", headers=alice).status_code == 200
    assert client.get("/healthz", headers=alice).json()["frames_count"] == 0
    assert client.get("/healthz", headers=bob).json()["frames_count"] == before > 0


def test_replay_never_calls_the_llm(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "fake")

    def fail(*_, **__):
        raise AssertionError("a replay must not call the network")

    monkeypatch.setattr("urllib.request.urlopen", fail)
    with TestClient(create_app(db_path=tmp_path / "quiet.db", default_scenario="midnight_loiter")) as quiet:
        assert quiet.post("/replay", json={"scenario": "real_patrol"}).status_code == 200


def test_bad_zone_and_bad_time_are_client_errors(client: TestClient) -> None:
    assert client.post("/frames/inject", json={**FRAME, "zone": "moon"}).status_code == 400
    assert client.post("/frames/inject", json={**FRAME, "ts": "yesterday"}).status_code == 400
    assert client.post("/frames/inject", json=FRAME).status_code == 200


def test_rate_limit_counts_real_visitors_behind_the_proxy(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    app = create_app(db_path=tmp_path / "rate.db", default_scenario="midnight_loiter", llm_rate_limit=1)
    with TestClient(app) as c:

        def ask(forwarded: str) -> int:
            return c.post("/chat", json={"question": "Any alerts?"}, headers={"X-Forwarded-For": forwarded}).status_code

        assert ask("203.0.113.1") == 200
        assert ask("spoofed, 203.0.113.1") == 429  # only the address our proxy appended counts
        assert ask("203.0.113.2") == 200


def test_uploaded_photo_runs_through_the_detector(client: TestClient) -> None:
    pytest.importorskip("onnxruntime")
    from PIL import Image

    source = STATIC_DIR / "media" / "gate_000.jpg"
    buffer = io.BytesIO()
    Image.open(source).convert("RGB").save(buffer, "JPEG")
    body = {"ts": FRAME["ts"], "zone": "main_gate", "image_b64": base64.b64encode(buffer.getvalue()).decode()}
    result = client.post("/frames/inject-image", json=body)
    assert result.status_code == 200
    assert result.json()["provider_mode"] == "yolo_tracker"
    assert result.json()["boxes"]


# ---------- Storage ----------


def test_database_from_the_previous_version_is_upgraded(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    Database(path).close()
    old = sqlite3.connect(path)
    old.execute("DROP INDEX idx_detections_track")
    for table, column in (("frames", "media_json"), ("detections", "track_id"), ("detections", "box_json")):
        old.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    old.commit()
    old.close()
    db = Database(path)
    process_ticks([footage_tick(1, "2026-12-18T12:00:00", "car_park", [seen("car", "a:1")])], db=db, perception=DeterministicPerceptionProvider())
    assert FrameIndex(db=db).all_frames()[0]["detections"][0]["track_id"] == "a:1"
    db.close()
