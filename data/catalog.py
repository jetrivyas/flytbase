"""Names and one-line descriptions for the scenario picker."""
from __future__ import annotations

SCENARIO_INFO: dict[str, tuple[str, str]] = {
    "real_patrol": ("Real drone footage", "Three real VisDrone clips: main gate, car park, access road at 00:01."),
    "midnight_loiter": ("Midnight loiterer", "A person waits at the main gate across midnight."),
    "noon_loiter_benign": ("Same behaviour at noon", "A delivery driver waits at the same gate by day."),
    "repeat_vehicle": ("Vehicle returns", "The same blue Ford F150 enters twice in one day."),
    "lookalikes": ("Look-alike vehicles", "Similar trucks and vans that must stay separate."),
    "emergency": ("Emergencies", "Fire, a collapsed worker and a forced gate."),
    "sensor_conflict": ("Sensor conflict", "Telemetry and camera disagree about the location."),
    "telemetry_faults": ("Drone faults", "Low battery, GPS loss, altitude breach, lost telemetry."),
    "messy_inputs": ("Messy input", "Slang, duplicates, gaps and out-of-order frames."),
    "normal_day": ("Normal day", "Routine traffic that should raise no alert."),
    "held_out_night_yard": ("Held-out night yard", "Kept aside to score the rules on unseen data."),
    "long_day": ("Full 24 hours", "2,120 frames, for memory and scale."),
}
