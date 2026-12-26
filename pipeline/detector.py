from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

# VisDrone's ten classes, folded into the vocabulary the rules and memory already use.
VISDRONE_CLASSES: tuple[str, ...] = (
    "pedestrian", "people", "bicycle", "car", "van", "truck", "tricycle", "awning-tricycle", "bus", "motor",
)
CANONICAL_TYPE: dict[str, str] = {
    "pedestrian": "person",
    "people": "person",
    "car": "car",
    "van": "van",
    "truck": "truck",
    "bus": "bus",
    "bicycle": "bike",
    "motor": "bike",
    "tricycle": "bike",
    "awning-tricycle": "bike",
}
DEFAULT_MODEL = Path(__file__).resolve().parent.parent / "models" / "visdrone-yolo26n-det-fp32-640.onnx"


@dataclass(frozen=True)
class Box:
    """One detector hit in pixel coordinates."""

    label: str
    conf: float
    x1: float
    y1: float
    x2: float
    y2: float

    @property
    def canonical_type(self) -> str:
        return CANONICAL_TYPE[self.label]


def iou(a: Box, b: Box) -> float:
    w = min(a.x2, b.x2) - max(a.x1, b.x1)
    h = min(a.y2, b.y2) - max(a.y1, b.y1)
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    return inter / ((a.x2 - a.x1) * (a.y2 - a.y1) + (b.x2 - b.x1) * (b.y2 - b.y1) - inter)


def suppress_overlaps(boxes: list[Box], threshold: float = 0.55) -> list[Box]:
    """Keep the most confident box of each overlapping cluster.

    Compares across classes on purpose: "car" and "van" boxes on one vehicle are one object.
    """
    kept: list[Box] = []
    for box in sorted(boxes, key=lambda b: -b.conf):
        if all(iou(box, k) < threshold for k in kept):
            kept.append(box)
    return kept


class OnnxDetector:
    """YOLO26 fine-tuned on VisDrone, run on CPU through onnxruntime."""

    def __init__(self, model_path: Path | str = DEFAULT_MODEL, conf: float = 0.30, threads: int = 0) -> None:
        import onnxruntime as ort  # imported here so the text pipeline works without it

        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        self.session = ort.InferenceSession(str(model_path), options, providers=["CPUExecutionProvider"])
        self.size = int(self.session.get_inputs()[0].shape[2])
        self.conf = conf

    @staticmethod
    def load_if_available() -> OnnxDetector | None:
        """Return a detector, or None when the runtime or the weights are missing."""
        try:
            return OnnxDetector(threads=1) if DEFAULT_MODEL.exists() else None
        except ImportError:
            return None

    def detect(self, image: Any) -> list[Box]:
        """Detect objects in a PIL RGB image."""
        import numpy as np

        scale = self.size / max(image.width, image.height)
        new_w, new_h = round(image.width * scale), round(image.height * scale)
        pad_x, pad_y = (self.size - new_w) // 2, (self.size - new_h) // 2
        canvas = np.full((self.size, self.size, 3), 114, dtype=np.uint8)
        canvas[pad_y : pad_y + new_h, pad_x : pad_x + new_w] = np.asarray(image.resize((new_w, new_h)))
        tensor = canvas.transpose(2, 0, 1)[None].astype(np.float32) / 255.0

        rows = self.session.run(None, {"images": tensor})[0][0].T  # (anchors, 4 box + 10 class scores)
        scores = rows[:, 4:]
        best = scores.argmax(axis=1)
        conf = scores[np.arange(len(rows)), best]
        boxes = [
            self._to_image_space(rows[i, :4], VISDRONE_CLASSES[best[i]], float(conf[i]), scale, pad_x, pad_y, image)
            for i in np.flatnonzero(conf >= self.conf)
        ]
        return suppress_overlaps(boxes)

    def _to_image_space(self, xywh: Any, label: str, conf: float, scale: float, pad_x: int, pad_y: int, image: Any) -> Box:
        cx, cy, w, h = (float(v) * self.size for v in xywh)  # the model emits 0-1 values
        return Box(
            label=label,
            conf=conf,
            x1=max(0.0, (cx - w / 2 - pad_x) / scale),
            y1=max(0.0, (cy - h / 2 - pad_y) / scale),
            x2=min(float(image.width), (cx + w / 2 - pad_x) / scale),
            y2=min(float(image.height), (cy + h / 2 - pad_y) / scale),
        )
