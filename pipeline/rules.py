from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pipeline.caption import plural
from pipeline.memory import EntityMemory
from pipeline.models import Detection, FrameTick
from pipeline.time_utils import format_hhmm, is_business_hours
from storage.db import Database

SEVERITIES: tuple[str, ...] = ("INFO", "LOW", "MEDIUM", "HIGH", "CRITICAL")
MIN_GATHERING = 4  # three people walking past a parked car is an ordinary pavement
SCENE_CLOSE_AFTER_S = 10.0  # a queue that flickers in the detector for a moment is still the same queue
DRONE_HEALTH_RULES: frozenset[str] = frozenset(
    {"BATTERY_LOW", "GPS_LOSS", "ALTITUDE_BREACH", "TELEMETRY_GAP", "SENSOR_CONFLICT"}
)


@dataclass(frozen=True)
class RuleSpec:
    """Declarative alert rule definition."""

    id: str
    description: str
    applies_to: tuple[str, ...]
    base_severity: str
    min_dwell_s: float
    recommendation: str
    drone_task: str


RULES_CATALOG: dict[str, RuleSpec] = {
    "LOITER": RuleSpec(
        id="LOITER",
        description="Person staying in one zone for 60 seconds or more.",
        applies_to=("person",),
        base_severity="LOW",
        min_dwell_s=60.0,
        recommendation="Dispatch guard to {zone}; keep drone on station; flag clip for review.",
        drone_task="Hold station over {zone} at 25m and capture close-up frames.",
    ),
    "AFTER_HOURS_PRESENCE": RuleSpec(
        id="AFTER_HOURS_PRESENCE",
        description="Unfamiliar person or vehicle in a sensitive zone outside business hours.",
        applies_to=("person", "truck", "van", "car"),
        base_severity="MEDIUM",
        min_dwell_s=0.0,
        recommendation="Alert night watch at {zone}; verify authorization; track movement.",
        drone_task="Track subject departing {zone} while maintaining perimeter view.",
    ),
    "REPEAT_VISIT": RuleSpec(
        id="REPEAT_VISIT",
        description="Same vehicle entered two or more times in one day.",
        applies_to=("truck", "van", "car"),
        base_severity="INFO",
        min_dwell_s=0.0,
        recommendation="Cross-check gate log for repeat visits at {zone}; flag if unscheduled.",
        drone_task="Capture license plate angle at {zone}.",
    ),
    "UNKNOWN_VEHICLE_NIGHT": RuleSpec(
        id="UNKNOWN_VEHICLE_NIGHT",
        description="Unfamiliar vehicle detected outside business hours.",
        applies_to=("truck", "van", "car"),
        base_severity="MEDIUM",
        min_dwell_s=0.0,
        recommendation="Verify plate and driver credentials at {zone}; notify duty officer.",
        drone_task="Orbit vehicle at {zone} for clear plate and cab visibility.",
    ),
    "HAZARD": RuleSpec(
        id="HAZARD",
        description="Immediate life-safety or structural hazard (fire, smoke, person down, forced gate).",
        applies_to=("hazard", "person", "truck", "van", "car"),
        base_severity="CRITICAL",
        min_dwell_s=0.0,
        recommendation="Trigger emergency response at {zone} immediately; dispatch on-site team and emergency services.",
        drone_task="Maintain safe standoff altitude over {zone} and stream continuous telemetry.",
    ),
    "GATE_OBSTRUCTED": RuleSpec(
        id="GATE_OBSTRUCTED",
        description="Two or more trucks or buses standing still at the main gate.",
        applies_to=("truck", "bus"),
        base_severity="MEDIUM",
        min_dwell_s=5.0,
        recommendation="Send gate staff to {zone} to marshal the queue; keep one lane clear for emergency vehicles.",
        drone_task="Hold over {zone} and report when the queue drops below two vehicles.",
    ),
    "GROUP_AT_VEHICLE": RuleSpec(
        id="GROUP_AT_VEHICLE",
        description="Four or more people gathered around one stationary vehicle.",
        applies_to=("person", "car", "van", "truck"),
        base_severity="LOW",
        min_dwell_s=3.0,
        recommendation="Check the camera at {zone}; if nobody is loading or boarding, send a guard to ask.",
        drone_task="Descend over {zone} for a closer view of the group and the vehicle.",
    ),
    "BATTERY_LOW": RuleSpec(
        id="BATTERY_LOW",
        description="Drone battery at 20% or less while away from dock.",
        applies_to=("drone",),
        base_severity="HIGH",
        min_dwell_s=0.0,
        recommendation="Abort patrol and command immediate Return-To-Dock.",
        drone_task="Return to dock immediately.",
    ),
    "GPS_LOSS": RuleSpec(
        id="GPS_LOSS",
        description="Drone lost GPS lock during flight.",
        applies_to=("drone",),
        base_severity="HIGH",
        min_dwell_s=0.0,
        recommendation="Switch to optical/inertial hold; inspect RF interference at {zone}.",
        drone_task="Hover in place and prepare manual recovery.",
    ),
    "ALTITUDE_BREACH": RuleSpec(
        id="ALTITUDE_BREACH",
        description="Drone altitude exceeds 60m compound ceiling.",
        applies_to=("drone",),
        base_severity="MEDIUM",
        min_dwell_s=0.0,
        recommendation="Command descent below 50m ceiling at {zone}.",
        drone_task="Descend to 35m nominal patrol altitude.",
    ),
    "TELEMETRY_GAP": RuleSpec(
        id="TELEMETRY_GAP",
        description="Frame arrived with missing drone telemetry.",
        applies_to=("drone",),
        base_severity="MEDIUM",
        min_dwell_s=0.0,
        recommendation="Check telemetry link health; treat frame location with reduced trust.",
        drone_task="Send telemetry heartbeat query.",
    ),
    "SENSOR_CONFLICT": RuleSpec(
        id="SENSOR_CONFLICT",
        description="Telemetry zone disagrees with visual frame zone.",
        applies_to=("drone",),
        base_severity="MEDIUM",
        min_dwell_s=0.0,
        recommendation="Audit GPS/compass drift between {zone} and {mentioned_zone}; lower detection confidence.",
        drone_task="Re-localize against dock beacon.",
    ),
}


def load_property_config(path: Path | None = None) -> dict[str, Any]:
    cfg_path = path or (Path(__file__).resolve().parent.parent / "data" / "property.json")
    return json.loads(cfg_path.read_text(encoding="utf-8"))


def _clamp_severity(idx: int) -> str:
    return SEVERITIES[max(0, min(len(SEVERITIES) - 1, idx))]


def _max_severity(a: str, b: str) -> str:
    return a if SEVERITIES.index(a) >= SEVERITIES.index(b) else b


def _leading_count(explanation: str) -> int:
    first_word = explanation.split(" ", 1)[0]
    return int(first_word) if first_word.isdigit() else 0


def _people_beside(vehicle: Detection, people: list[tuple[Detection, str]]) -> list[str]:
    """Entity ids of people whose feet are within about half a vehicle length of the vehicle's box."""
    if vehicle.box is None:
        return []
    x1, y1, x2, y2 = vehicle.box
    reach_x, reach_y = 0.6 * (x2 - x1), 0.6 * (y2 - y1)
    beside: list[str] = []
    for person, entity_id in people:
        if person.box is None:
            continue
        foot_x, foot_y = (person.box[0] + person.box[2]) / 2, person.box[3]
        if x1 - reach_x <= foot_x <= x2 + reach_x and y1 - reach_y <= foot_y <= y2 + reach_y:
            beside.append(entity_id)
    return beside


class RulesEngine:
    """Streaming, context-sensitive alert rules engine with dedupe, escalation, and closing."""

    def __init__(
        self,
        db: Database,
        property_cfg: dict[str, Any] | None = None,
        *,
        context_modifiers: bool = True,
        roll_up: bool = True,
    ) -> None:
        self.db = db
        self.property_cfg = property_cfg or load_property_config()
        self.context_modifiers = context_modifiers
        self.roll_up = roll_up
        biz = self.property_cfg.get("business_hours", {})
        self.start_hour = int(biz.get("start_hour", 8))
        self.end_hour = int(biz.get("end_hour", 19))
        self.zones = self.property_cfg.get("zones", {})

    def _zone_sensitivity(self, zone: str) -> str:
        return str(self.zones.get(zone, {}).get("sensitivity", "medium"))

    def _upsert_alert(
        self,
        *,
        rule_id: str,
        severity: str,
        entity_id: str,
        zone: str,
        frame_id: int,
        local_iso: str,
        ts_epoch: float,
        explanation: str,
        why_not_higher: str,
        recommendation: str,
        drone_task: str,
        active_keys: set[tuple[str, str, str]],
        initial_evidence: list[int] | None = None,
        subjects: list[str] | None = None,
    ) -> None:
        active_keys.add((rule_id, entity_id, zone))
        for zone_id in self.zones:  # people read "main gate", not "main_gate"
            name = zone_id.replace("_", " ")
            explanation = explanation.replace(zone_id, name)
            recommendation = recommendation.replace(zone_id, name)
            drone_task = drone_task.replace(zone_id, name)
        open_alert = self.db.fetch_open_alert(rule_id, entity_id, zone)
        if open_alert is None:
            evidence = list(dict.fromkeys(initial_evidence or [frame_id]))
            if frame_id not in evidence:
                evidence.append(frame_id)
            alert_id = self.db.insert_alert(
                rule_id=rule_id,
                severity=severity,
                entity_id=entity_id,
                zone=zone,
                ts=local_iso,
                ts_epoch=ts_epoch,
                evidence_frame_ids=evidence,
                explanation=explanation,
                why_not_higher=why_not_higher,
                recommended_action=recommendation,
                drone_task=drone_task,
            )
            self.db.add_alert_subjects(alert_id, subjects or [entity_id])
            return

        evidence = list(open_alert["evidence_frame_ids"])
        if frame_id not in evidence:
            evidence.append(frame_id)
        if entity_id.startswith("scene:") and _leading_count(open_alert["explanation"]) > _leading_count(explanation):
            explanation = open_alert["explanation"]  # a scene alert reports its peak, not its last frame
        self.db.add_alert_subjects(open_alert["id"], subjects or [entity_id])
        escalated_sev = _max_severity(open_alert["severity"], severity)
        self.db.update_alert(
            open_alert["id"],
            severity=escalated_sev,
            updated_ts=local_iso,
            evidence_frame_ids=evidence,
            explanation=explanation,
            why_not_higher=why_not_higher,
            recommended_action=recommendation,
            drone_task=drone_task,
        )

    def evaluate_frame(
        self,
        *,
        tick: FrameTick,
        local_dt: datetime,
        telemetry_zone: str,
        detections_with_entities: list[tuple[Detection, str, bool, int]],
        memory: EntityMemory,
    ) -> None:
        """Evaluate all rules for one frame tick and maintain open/closed alert state."""
        local_iso = local_dt.isoformat()
        ts_epoch = local_dt.timestamp()
        hhmm = format_hhmm(local_dt)
        in_biz = is_business_hours(local_dt, self.start_hour, self.end_hour)
        active_keys: set[tuple[str, str, str]] = set()
        seen_entities_zones: dict[str, str] = {}

        # 1. Drone health & telemetry integrity rules
        tel = tick.telemetry
        if tel is None:
            spec = RULES_CATALOG["TELEMETRY_GAP"]
            self._upsert_alert(
                rule_id=spec.id,
                severity=spec.base_severity,
                entity_id="drone",
                zone=telemetry_zone,
                frame_id=tick.frame_id,
                local_iso=local_iso,
                ts_epoch=ts_epoch,
                explanation=f"Telemetry payload missing at {hhmm}.",
                why_not_higher="Frame text still received; isolated telemetry packet loss.",
                recommendation=spec.recommendation.format(zone=telemetry_zone),
                drone_task=spec.drone_task.format(zone=telemetry_zone),
                active_keys=active_keys,
            )
        else:
            if tel.battery_pct <= 20.0 and not tel.docked:
                spec = RULES_CATALOG["BATTERY_LOW"]
                sev = "CRITICAL" if tel.battery_pct <= 10.0 else "HIGH"
                self._upsert_alert(
                    rule_id=spec.id,
                    severity=sev,
                    entity_id="drone",
                    zone=tel.zone,
                    frame_id=tick.frame_id,
                    local_iso=local_iso,
                    ts_epoch=ts_epoch,
                    explanation=f"Battery at {tel.battery_pct:.0f}% away from dock over {tel.zone} at {hhmm}.",
                    why_not_higher="Battery > 10%; sufficient reserve for return-to-dock." if sev == "HIGH" else "Critical battery.",
                    recommendation=spec.recommendation.format(zone=tel.zone),
                    drone_task=spec.drone_task.format(zone=tel.zone),
                    active_keys=active_keys,
                )
            if not tel.gps_ok:
                spec = RULES_CATALOG["GPS_LOSS"]
                self._upsert_alert(
                    rule_id=spec.id,
                    severity=spec.base_severity,
                    entity_id="drone",
                    zone=tel.zone,
                    frame_id=tick.frame_id,
                    local_iso=local_iso,
                    ts_epoch=ts_epoch,
                    explanation=f"GPS lock lost over {tel.zone} at {hhmm}.",
                    why_not_higher="Optical/inertial hold remains active.",
                    recommendation=spec.recommendation.format(zone=tel.zone),
                    drone_task=spec.drone_task.format(zone=tel.zone),
                    active_keys=active_keys,
                )
            if tel.alt_m > 60.0:
                spec = RULES_CATALOG["ALTITUDE_BREACH"]
                self._upsert_alert(
                    rule_id=spec.id,
                    severity=spec.base_severity,
                    entity_id="drone",
                    zone=tel.zone,
                    frame_id=tick.frame_id,
                    local_iso=local_iso,
                    ts_epoch=ts_epoch,
                    explanation=f"Altitude {tel.alt_m:.1f}m exceeds 60m ceiling at {tel.zone}, {hhmm}.",
                    why_not_higher="No collision or airspace conflict reported.",
                    recommendation=spec.recommendation.format(zone=tel.zone),
                    drone_task=spec.drone_task.format(zone=tel.zone),
                    active_keys=active_keys,
                )

        # 2. Detection, entity-context, and sensor-conflict rules
        for det, entity_id, is_new_visit, visits_today in detections_with_entities:
            det_zone = det.zone_mentioned or telemetry_zone
            seen_entities_zones[entity_id] = det_zone
            sensitivity = self._zone_sensitivity(det_zone)
            familiar = memory.is_familiar(entity_id)

            if tel is not None and det.zone_mentioned and det.zone_mentioned != tel.zone:
                spec = RULES_CATALOG["SENSOR_CONFLICT"]
                self.db.lower_frame_detection_confidence(tick.frame_id, max_conf=0.5)
                self._upsert_alert(
                    rule_id=spec.id,
                    severity=spec.base_severity,
                    entity_id="drone",
                    zone=tel.zone,
                    frame_id=tick.frame_id,
                    local_iso=local_iso,
                    ts_epoch=ts_epoch,
                    explanation=f"Telemetry reports {tel.zone} but frame describes {det.zone_mentioned} at {hhmm}.",
                    why_not_higher="Data-integrity mismatch rather than confirmed intrusion.",
                    recommendation=spec.recommendation.format(zone=tel.zone, mentioned_zone=det.zone_mentioned),
                    drone_task=spec.drone_task.format(zone=tel.zone),
                    active_keys=active_keys,
                )

            if det.hazard_flags:
                spec = RULES_CATALOG["HAZARD"]
                flags = ", ".join(det.hazard_flags)
                self._upsert_alert(
                    rule_id=spec.id,
                    severity="CRITICAL",
                    entity_id=entity_id,
                    zone=det_zone,
                    frame_id=tick.frame_id,
                    local_iso=local_iso,
                    ts_epoch=ts_epoch,
                    explanation=f"Immediate hazard ({flags}) detected at {det_zone}, {hhmm}.",
                    why_not_higher="Maximum severity (CRITICAL).",
                    recommendation=spec.recommendation.format(zone=det_zone),
                    drone_task=spec.drone_task.format(zone=det_zone),
                    active_keys=active_keys,
                )

            if det.canonical_type == "person":
                dwell_s = memory.dwell_seconds(entity_id, det_zone)
                if dwell_s >= RULES_CATALOG["LOITER"].min_dwell_s:
                    spec = RULES_CATALOG["LOITER"]
                    if not self.context_modifiers:
                        sev = "HIGH"
                        reasons = ["context modifiers disabled"]
                        why_not_higher = "Naive fixed-severity LOITER baseline."
                    else:
                        tier = SEVERITIES.index(spec.base_severity)
                        reasons: list[str] = []
                        mitigations: list[str] = []

                        if not in_biz:
                            tier += 2
                            reasons.append("outside business hours")
                        else:
                            mitigations.append("during business hours")

                        if sensitivity == "high":
                            tier += 1
                            reasons.append("high-sensitivity zone")

                        if dwell_s >= 150.0 and not in_biz:
                            tier += 1
                            reasons.append("stayed over 150 s")

                        is_delivery = det.attrs.get("clothing") == "delivery uniform"
                        if familiar or is_delivery:
                            tier -= 2
                            mitigations.append("delivery uniform / familiar entity")

                        if in_biz and is_delivery:
                            tier = min(tier, SEVERITIES.index("LOW"))

                        sev = _clamp_severity(tier)
                        why_not_higher = (
                            "Maximum severity (CRITICAL)."
                            if sev == "CRITICAL"
                            else f"Capped at {sev}: {', '.join(mitigations) if mitigations else 'dwell below escalation threshold'}."
                        )
                    self._upsert_alert(
                        rule_id=spec.id,
                        severity=sev,
                        entity_id=entity_id,
                        zone=det_zone,
                        frame_id=tick.frame_id,
                        local_iso=local_iso,
                        ts_epoch=ts_epoch,
                        explanation=f"Person loitering at {det_zone} for {dwell_s:.0f} s, {hhmm}"
                        + (f" ({', '.join(reasons)})." if reasons else "."),
                        why_not_higher=why_not_higher,
                        recommendation=spec.recommendation.format(zone=det_zone),
                        drone_task=spec.drone_task.format(zone=det_zone),
                        active_keys=active_keys,
                        initial_evidence=memory.dwell_frame_ids(entity_id, det_zone),
                    )

            if det.track_id and self.roll_up:
                continue  # real footage holds dozens of objects; _evaluate_scene raises one alert per situation

            if not in_biz and not familiar and sensitivity == "high" and det.canonical_type == "person":
                spec = RULES_CATALOG["AFTER_HOURS_PRESENCE"]
                sev = "HIGH"
                self._upsert_alert(
                    rule_id=spec.id,
                    severity=sev,
                    entity_id=entity_id,
                    zone=det_zone,
                    frame_id=tick.frame_id,
                    local_iso=local_iso,
                    ts_epoch=ts_epoch,
                    explanation=f"Unfamiliar {det.canonical_type} at {det_zone} after hours ({hhmm}).",
                    why_not_higher="No forced entry, hazard or sustained loitering confirmed yet.",
                    recommendation=spec.recommendation.format(zone=det_zone),
                    drone_task=spec.drone_task.format(zone=det_zone),
                    active_keys=active_keys,
                )

            if det.canonical_type in {"truck", "van", "car"}:
                if visits_today >= 2 and is_new_visit:
                    spec = RULES_CATALOG["REPEAT_VISIT"]
                    sev = "MEDIUM" if (not in_biz and not familiar) else "INFO"
                    self._upsert_alert(
                        rule_id=spec.id,
                        severity=sev,
                        entity_id=entity_id,
                        zone=det_zone,
                        frame_id=tick.frame_id,
                        local_iso=local_iso,
                        ts_epoch=ts_epoch,
                        explanation=f"Vehicle {entity_id} made visit #{visits_today} today at {det_zone}, {hhmm}.",
                        why_not_higher="Daytime repeat arrival is informational unless paired with after-hours activity.",
                        recommendation=spec.recommendation.format(zone=det_zone),
                        drone_task=spec.drone_task.format(zone=det_zone),
                        active_keys=active_keys,
                    )
                if not in_biz and not familiar:
                    spec = RULES_CATALOG["UNKNOWN_VEHICLE_NIGHT"]
                    sev = "HIGH" if sensitivity == "high" else "MEDIUM"
                    self._upsert_alert(
                        rule_id=spec.id,
                        severity=sev,
                        entity_id=entity_id,
                        zone=det_zone,
                        frame_id=tick.frame_id,
                        local_iso=local_iso,
                        ts_epoch=ts_epoch,
                        explanation=f"Unfamiliar {det.canonical_type} at {det_zone} outside business hours ({hhmm}).",
                        why_not_higher="Vehicle only; no hazard or forced entry detected.",
                        recommendation=spec.recommendation.format(zone=det_zone),
                        drone_task=spec.drone_task.format(zone=det_zone),
                        active_keys=active_keys,
                    )

        def raise_scene_alert(
            rule_id: str, severity: str, entity_id: str, subjects: list[str], explanation: str, why: str
        ) -> None:
            spec = RULES_CATALOG[rule_id]
            self._upsert_alert(
                rule_id=rule_id,
                severity=severity,
                entity_id=entity_id,
                zone=telemetry_zone,
                frame_id=tick.frame_id,
                local_iso=local_iso,
                ts_epoch=ts_epoch,
                explanation=explanation,
                why_not_higher=why,
                recommendation=spec.recommendation.format(zone=telemetry_zone),
                drone_task=spec.drone_task.format(zone=telemetry_zone),
                active_keys=active_keys,
                subjects=subjects,
            )

        self._evaluate_scene(detections_with_entities, telemetry_zone, hhmm, in_biz, memory, raise_scene_alert)

        # 3. Close open alerts whose condition resolved or whose zone was observed clear
        for open_alert in self.db.fetch_alerts(status="open"):
            key = (open_alert["rule_id"], open_alert["entity_id"], open_alert["zone"])
            if key in active_keys:
                continue
            if open_alert["rule_id"] in DRONE_HEALTH_RULES:
                self.db.close_alert(open_alert["id"], local_iso)
                continue
            eid = open_alert["entity_id"]
            if eid.startswith("scene:") and open_alert["zone"] == telemetry_zone:
                quiet_s = ts_epoch - datetime.fromisoformat(open_alert["updated_ts"]).timestamp()
                if quiet_s < SCENE_CLOSE_AFTER_S:
                    continue
            if eid in seen_entities_zones and seen_entities_zones[eid] != open_alert["zone"]:
                self.db.close_alert(open_alert["id"], local_iso)
            elif open_alert["zone"] == telemetry_zone and eid not in seen_entities_zones:
                self.db.close_alert(open_alert["id"], local_iso)

    def _evaluate_scene(
        self,
        detections_with_entities: list[tuple[Detection, str, bool, int]],
        zone: str,
        hhmm: str,
        in_biz: bool,
        memory: EntityMemory,
        raise_alert: Callable[[str, str, str, list[str], str, str], None],
    ) -> None:
        """Rules about how tracked objects relate to each other, which only real footage can show."""
        tracked = [(det, eid) for det, eid, _, _ in detections_with_entities if det.track_id]
        if not tracked:
            return
        place = zone.replace("_", " ")

        spec = RULES_CATALOG["GATE_OBSTRUCTED"]
        queue = [
            eid
            for det, eid in tracked
            if det.canonical_type in spec.applies_to
            and det.activity == "stationary"
            and memory.dwell_seconds(eid, zone) >= spec.min_dwell_s
        ]
        if zone == "main_gate" and len(queue) >= 2:
            raise_alert(
                spec.id,
                "MEDIUM" if in_biz else "HIGH",
                "scene:queue",
                queue,
                f"{len(queue)} trucks standing at the {place} at {hhmm}; the entrance is partly blocked.",
                "Business hours; a queue is expected, a blocked exit is not." if in_biz else "No hazard seen in the queue.",
            )

        spec = RULES_CATALOG["GROUP_AT_VEHICLE"]
        waiting = [
            (det, eid) for det, eid in tracked if det.canonical_type == "person" and memory.dwell_seconds(eid, zone) >= spec.min_dwell_s
        ]
        parked = [
            (det, eid)
            for det, eid in tracked
            if det.canonical_type in {"car", "van", "truck"} and det.activity == "stationary"
        ]
        if parked:
            # Parked cars stand close together, so one gathering touches several: report the busiest one only.
            det, vehicle_id = max(parked, key=lambda item: len(_people_beside(item[0], waiting)))
            group = _people_beside(det, waiting)
            if len(group) >= MIN_GATHERING:
                name = f"{det.attrs.get('color', '')} {det.canonical_type}".strip()
                raise_alert(
                    spec.id,
                    "LOW" if in_biz else ("HIGH" if self._zone_sensitivity(zone) == "high" else "MEDIUM"),
                    "scene:gathering",
                    [vehicle_id, *group],
                    f"{len(group)} people gathered around a stationary {name} at the {place}, {hhmm}.",
                    "Business hours; boarding or unloading is the likely reason." if in_biz else "No damage or forced entry seen.",
                )

        if in_biz or not self.roll_up:
            return
        sensitive = self._zone_sensitivity(zone) == "high"
        vehicles = [eid for det, eid in tracked if det.canonical_type in {"truck", "van", "car", "bus"}]
        people = [eid for det, eid in tracked if det.canonical_type == "person"]
        if vehicles:
            raise_alert(
                "UNKNOWN_VEHICLE_NIGHT",
                "HIGH" if sensitive else "MEDIUM",
                "scene:vehicles",
                vehicles,
                f"{len(vehicles)} unfamiliar {plural('vehicle', len(vehicles))} at the {place} outside business hours ({hhmm}).",
                "No hazard or forced entry seen." if sensitive else "Vehicles are on a medium-sensitivity zone, not inside the yard.",
            )
        if people and sensitive:
            raise_alert(
                "AFTER_HOURS_PRESENCE",
                "HIGH",
                "scene:people",
                people,
                f"{len(people)} unfamiliar {plural('person', len(people))} at the {place} after hours ({hhmm}).",
                "No hazard flag raised yet.",
            )
