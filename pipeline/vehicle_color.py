from __future__ import annotations

from typing import Any

from pipeline.detector import Box

MIN_SCENE_BRIGHTNESS = 75  # below this, street lights decide the colour, not the paint


MIN_PAINT_SHARE = 0.09
MIN_PAINT_SHARE_TRUCK = 0.05  # the painted cab is a small part of the box; the rest is cargo and road
PAINT_HUES: dict[str, tuple[tuple[int, int], ...]] = {
    "red": ((325, 360), (0, 12)),  # stops before brown, which is usually cargo or dirt
    "yellow": ((45, 65),),
    "green": ((80, 165),),
    "blue": ((190, 250),),
}


def vehicle_color(image: Any, box: Box) -> str | None:
    """Name a vehicle's paint colour, or None when the scene is too dark to tell."""
    import numpy as np

    if np.asarray(image.resize((64, 36)).convert("L")).mean() < MIN_SCENE_BRIGHTNESS:
        return None
    w, h = box.x2 - box.x1, box.y2 - box.y1
    crop = image.crop((int(box.x1 + w * 0.1), int(box.y1 + h * 0.1), int(box.x2 - w * 0.1) + 1, int(box.y2 - h * 0.1) + 1))
    hue, sat, val = np.asarray(crop.convert("HSV")).reshape(-1, 3).astype(int).T
    degrees = hue * 360 / 255
    vivid = (sat > 75) & (val > 95)
    vivid &= ~((degrees > 180) & (sat < 115))  # black and silver paint reflect a pale blue sky; real blue is stronger
    shares = {
        name: float(sum((vivid & (degrees >= low) & (degrees <= high)).mean() for low, high in ranges))
        for name, ranges in PAINT_HUES.items()
    }
    is_truck = box.canonical_type == "truck"
    best = max(shares, key=lambda name: shares[name])
    if shares[best] >= (MIN_PAINT_SHARE_TRUCK if is_truck else MIN_PAINT_SHARE):
        return best
    if is_truck:
        return None  # without visible paint we would be naming the cargo, not the truck
    # No paint colour: a white body is bright apart from its windows, a black one is dark apart from its shine.
    if float(np.percentile(val, 60)) > 165:
        return "white"
    return "dark" if float(np.percentile(val, 40)) < 115 else "grey"
