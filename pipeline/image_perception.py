from __future__ import annotations

import io
from typing import Any

from pipeline.caption import describe_detections
from pipeline.detector import OnnxDetector
from pipeline.models import Detection
from pipeline.tracker import Tracker
from pipeline.vehicle_color import vehicle_color

MAX_PIXELS = 25_000_000  # a small file can decode to a huge image, so check before decoding
MIN_SIDE = 0.02  # smaller than 2% of the image: too few pixels to describe


def detect_objects(
    detector: OnnxDetector, tracker: Tracker, raw_image: bytes, zone: str, upload_id: str
) -> tuple[str, list[Detection]] | None:
    """Run the on-board detector on an uploaded picture. Returns None if it is not a readable image."""
    from PIL import Image, UnidentifiedImageError

    try:
        image: Any = Image.open(io.BytesIO(raw_image))
        if image.width * image.height > MAX_PIXELS:
            raise ValueError("Image has too many pixels; resize it below 25 megapixels.")
        image = image.convert("RGB")
    except (UnidentifiedImageError, OSError):
        return None

    boxes = [
        b
        for b in detector.detect(image)
        if max((b.x2 - b.x1) / image.width, (b.y2 - b.y1) / image.height) >= MIN_SIDE
    ]
    detections = []
    for track, box in tracker.update(boxes):
        is_vehicle = track.canonical_type in {"car", "van", "truck", "bus"}
        color = vehicle_color(image, box) if is_vehicle else None
        detections.append(
            Detection(
                canonical_type=track.canonical_type,
                raw_label=box.label,
                attrs={"color": color} if color else {},
                activity="spotted",  # one still picture cannot show motion
                zone_mentioned=zone,
                confidence=round(box.conf, 2),
                track_id=f"upload-{upload_id}:{track.track_id}",
                box=(box.x1 / image.width, box.y1 / image.height, box.x2 / image.width, box.y2 / image.height),
            )
        )
    return describe_detections(zone, detections), detections
