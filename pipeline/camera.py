from __future__ import annotations

from typing import Any

from pipeline.tracker import IDENTITY

WORK_WIDTH = 680  # pixels; enough to follow corners, small enough to be quick


def shrink_to_gray(image: Any) -> tuple[Any, float]:
    """Return a small grey copy of a PIL image and the scale it was shrunk by."""
    import cv2
    import numpy as np

    gray = cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2GRAY)
    scale = WORK_WIDTH / gray.shape[1]
    return cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA), scale


def ground_motion(previous: Any, gray: Any, scale: float, model: str = "homography") -> tuple[float, ...]:
    """Estimate how the ground moved between two frames, as a 3x3 matrix in full-size pixels.

    Corners are followed from the first frame to the second and back; those that do not return to
    where they started are dropped. model="affine" allows shift, turn and zoom only.
    """
    import cv2
    import numpy as np

    corners = cv2.goodFeaturesToTrack(previous, 1200, 0.005, 6)
    if corners is None:  # a blank picture has nothing to follow
        return IDENTITY
    moved, status, _ = cv2.calcOpticalFlowPyrLK(previous, gray, corners, None, winSize=(25, 25), maxLevel=4)
    back, back_status, _ = cv2.calcOpticalFlowPyrLK(gray, previous, moved, None, winSize=(25, 25), maxLevel=4)
    round_trip = np.linalg.norm(corners - back, axis=2)[:, 0]
    ok = (status[:, 0] == 1) & (back_status[:, 0] == 1) & (round_trip < 1.0)
    if ok.sum() < 12:
        return IDENTITY
    if model == "affine":
        estimate, _ = cv2.estimateAffinePartial2D(corners[ok], moved[ok], method=cv2.RANSAC)
        matrix = np.vstack([estimate, [0, 0, 1]]) if estimate is not None else None
    else:
        matrix, _ = cv2.findHomography(corners[ok], moved[ok], cv2.RANSAC, 2.0)
    if matrix is None:
        return IDENTITY
    resize = np.diag([scale, scale, 1.0])
    matrix = np.linalg.inv(resize) @ matrix @ resize
    return tuple(float(f"{v:.7g}") for v in (matrix / matrix[2, 2]).flatten())
