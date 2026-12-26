"""Uploaded video: frame order, limits, the two-step scan and re-judging the same footage at another time."""
import base64
import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.app import STATIC_DIR, create_app
from pipeline.clip import ClipTracker
from pipeline.detector import Box

HEADERS = {"X-Session-Id": "visitor-0001-video"}
NOON = {"ts": "2026-12-19T12:00:00", "zone": "main_gate"}
MIDNIGHT = {"ts": "2026-12-19T00:01:00", "zone": "main_gate"}


@pytest.fixture
def client(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with TestClient(create_app(db_path=tmp_path / "video.db", default_scenario="midnight_loiter")) as test_client:
        test_client.headers.update(HEADERS)
        yield test_client


def picture(shift: int = 0) -> str:
    """The same street with the camera moved a little, as a drone would see it."""
    from PIL import Image

    street = Image.open(STATIC_DIR / "media" / "gate_005.jpg").convert("RGB").resize((960, 540))
    buffer = io.BytesIO()
    street.crop((shift, 0, 880 + shift, 540)).save(buffer, "JPEG", quality=90)
    return base64.b64encode(buffer.getvalue()).decode()


def scan(client: TestClient, frames: int = 10) -> None:
    assert client.post("/scan/start", json={"fps": 5}).status_code == 200
    for n in range(frames):
        result = client.post("/scan/frame", json={"n": n, "image_b64": picture(n * 6)})
        assert result.status_code == 200, result.text
        assert result.json()["boxes"]


def test_ghosts_are_dropped_and_type_is_a_majority_vote() -> None:
    image_module = pytest.importorskip("PIL.Image")
    image = image_module.new("RGB", (640, 360), "grey")
    clip = ClipTracker("c", fps=5)
    for label in ("truck", "van", "truck", "truck", "truck", "truck"):
        boxes = [Box(label, 0.9, 100, 100, 200, 160)]
        if label == "van":
            boxes.append(Box("car", 0.4, 400, 200, 450, 230))  # seen once: a false detection
        clip.add(image, boxes)
    [truck] = clip.detections(1, "main_gate")
    assert (truck.canonical_type, truck.activity, truck.track_id) == ("truck", "stationary", "c:1")


def test_scan_needs_the_detector_or_says_so(client: TestClient) -> None:
    ready = client.get("/healthz").json()["detector"] != "unavailable"
    assert client.post("/scan/start", json={"fps": 5}).status_code == (200 if ready else 503)


def test_frame_or_finish_without_a_scan_is_a_clear_error(client: TestClient) -> None:
    assert client.post("/scan/frame", json={"n": 0, "image_b64": "AAAAAAAAAAAA"}).status_code == 409
    assert client.post("/scan/finish", json=NOON).status_code == 409


def test_video_becomes_a_searchable_patrol(client: TestClient) -> None:
    pytest.importorskip("onnxruntime")
    scan(client)
    done = client.post("/scan/finish", json=NOON).json()
    assert (done["scanned"], done["indexed"], len(done["overlay"]["frames"])) == (10, 2, 10)
    assert client.get("/healthz").json()["active_scenario"] == "your_video"
    frames = client.get("/frames").json()["frames"]
    assert [f["ts"][11:19] for f in frames] == ["12:00:00", "12:00:01"]
    assert {f["provider_mode"] for f in frames} == {"yolo_tracker"}
    assert client.get("/query", params={"type": "truck"}).json()["total_matches"] > 0


def test_objects_keep_their_identity_while_the_camera_moves(client: TestClient) -> None:
    pytest.importorskip("onnxruntime")
    pytest.importorskip("cv2")
    scan(client)
    overlay = client.post("/scan/finish", json=NOON).json()["overlay"]
    first, last = ({row[0] for row in overlay["frames"][i]} for i in (0, -1))
    assert len(first & last) >= 0.6 * len(first)


def test_same_video_is_judged_again_at_midnight_without_a_new_scan(client: TestClient) -> None:
    pytest.importorskip("onnxruntime")
    scan(client)
    client.post("/scan/finish", json=NOON)
    noon = {a["rule_id"] for a in client.get("/alerts").json()["alerts"]}
    assert client.post("/scan/finish", json=MIDNIGHT).status_code == 200
    night = {a["rule_id"]: a["severity"] for a in client.get("/alerts").json()["alerts"]}
    assert "UNKNOWN_VEHICLE_NIGHT" not in noon
    assert night["UNKNOWN_VEHICLE_NIGHT"] == "HIGH"
    assert client.get("/frames").json()["total"] == 2  # replaced, not added


def test_bad_frames_do_not_break_a_scan(client: TestClient) -> None:
    pytest.importorskip("onnxruntime")
    client.post("/scan/start", json={"fps": 5})
    assert client.post("/scan/finish", json=NOON).status_code == 400  # nothing scanned yet
    assert client.post("/scan/frame", json={"n": 0, "image_b64": base64.b64encode(b"not a picture").decode()}).status_code == 400
    assert client.post("/scan/frame", json={"n": 5, "image_b64": picture()}).status_code == 409  # out of order
    assert client.post("/scan/frame", json={"n": 0, "image_b64": picture()}).status_code == 200
    assert client.post("/scan/finish", json={**NOON, "zone": "moon"}).status_code == 400
    assert client.post("/scan/finish", json={**NOON, "ts": "yesterday"}).status_code == 400
    assert client.post("/scan/finish", json=NOON).status_code == 200
