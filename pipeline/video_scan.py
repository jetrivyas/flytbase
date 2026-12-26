from __future__ import annotations

import io
import uuid
from datetime import timedelta
from typing import Any

from pipeline.camera import ground_motion, shrink_to_gray
from pipeline.caption import describe_detections
from pipeline.clip import ClipTracker
from pipeline.detector import OnnxDetector
from pipeline.models import FrameTick, Telemetry
from pipeline.time_utils import parse_frame_ts
from pipeline.tracker import IDENTITY

MAX_SAMPLES = 300  # one minute at 5 frames per second; longer videos are sampled more thinly
MAX_PIXELS = 4_000_000


class VideoScan:
    """One uploaded video, scanned frame by frame, then replayed through memory and rules.

    The browser cuts the video into frames, so the server never stores or decodes a video file.
    Scanning (slow) and placing the result at a zone and time (fast) are separate steps, so the same
    footage can be judged again at midnight without detecting anything twice.
    """

    def __init__(self, fps: float) -> None:
        self.clip = ClipTracker(name=f"video-{uuid.uuid4().hex[:8]}", fps=fps)
        self._previous: Any = None

    @property
    def count(self) -> int:
        return len(self.clip.frames)

    def add_frame(self, detector: OnnxDetector, raw_image: bytes) -> list[dict[str, Any]]:
        """Detect and track one frame. Returns boxes for the live preview."""
        from PIL import Image, UnidentifiedImageError

        if self.count >= MAX_SAMPLES:
            raise ValueError(f"A scan holds at most {MAX_SAMPLES} frames.")
        try:
            image: Any = Image.open(io.BytesIO(raw_image))
            if image.width * image.height > MAX_PIXELS:
                raise ValueError("Video frames must be below 4 megapixels.")
            image = image.convert("RGB")
        except (UnidentifiedImageError, OSError) as exc:
            raise ValueError("That video frame is not a readable picture.") from exc

        pairs = self.clip.add(image, detector.detect(image), self._camera_motion(image))
        return [
            {"canonical_type": t.canonical_type, "box": [b.x1 / image.width, b.y1 / image.height, b.x2 / image.width, b.y2 / image.height]}
            for t, b in pairs
        ]

    def _camera_motion(self, image: Any) -> tuple[float, ...]:
        try:
            gray, scale = shrink_to_gray(image)
        except ImportError:
            return IDENTITY  # no OpenCV: still works for a camera that stands still
        previous, self._previous = self._previous, gray
        if previous is None or previous.shape != gray.shape:
            return IDENTITY
        return ground_motion(previous, gray, scale)

    def ticks(self, telemetry: Telemetry, start_ts: str, property_tz: str) -> list[FrameTick]:
        """Index about one frame per second, placed at the zone and start time the operator chose."""
        start = parse_frame_ts(start_ts, property_tz=property_tz)
        every = max(1, int(self.clip.fps + 0.5))  # rounds halves up, as the browser does
        ticks = []
        for frame_id, n in enumerate(range(0, self.count, every), start=1):
            seconds = n / self.clip.fps
            detections = self.clip.detections(n, telemetry.zone)
            ticks.append(
                FrameTick(
                    frame_id=frame_id,
                    ts=(start + timedelta(seconds=seconds)).isoformat(),
                    telemetry=telemetry,
                    frame_text=describe_detections(telemetry.zone, detections),
                    media={"clip": self.clip.name, "t": round(seconds, 3)},
                    detections=tuple(detections),
                )
            )
        return ticks
