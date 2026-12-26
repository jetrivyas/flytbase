from __future__ import annotations

from collections import Counter, defaultdict

from pipeline.caption import join_list, peak_in_view, plural
from pipeline.time_utils import parse_frame_ts
from storage.db import Database

SEVERITY_RANK = {"INFO": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}


def build_hierarchical_summaries(db: Database, property_tz: str = "Asia/Kolkata") -> dict[str, int]:
    """Build lossy 1-minute -> hour -> day context summaries in SQLite.

    Summaries give the Q&A agent compact narrative context; structured counts and
    alerts always come from structured tables, never from summary text.
    """
    frames = db.fetch_frames()
    detections = db.fetch_detections()
    alerts = db.fetch_alerts()

    dets_by_frame: dict[int, list[dict]] = defaultdict(list)
    for d in detections:
        dets_by_frame[int(d["frame_id"])].append(d)

    alerts_by_frame: dict[int, list[str]] = defaultdict(list)
    for a in alerts:
        for fid in a["evidence_frame_ids"]:
            alerts_by_frame[int(fid)].append(f"{a['severity']} {a['rule_id']}")

    minute_buckets: dict[str, list[dict]] = defaultdict(list)
    for f in frames:
        local_dt = parse_frame_ts(f["ts"], property_tz=property_tz)
        m_key = local_dt.strftime("%Y-%m-%dT%H:%M")
        minute_buckets[m_key].append(f)

    summary_rows: list[tuple[str, str, str, str, str]] = []
    hour_buckets: dict[str, dict] = defaultdict(
        lambda: {"frames": 0, "zones": set(), "types": set(), "alerts": set(), "start": "", "end": ""}
    )
    day_buckets: dict[str, dict] = defaultdict(
        lambda: {"frames": 0, "zones": set(), "types": set(), "alerts": set(), "start": "", "end": ""}
    )

    minute_count = 0
    for m_key in sorted(minute_buckets):
        bucket = minute_buckets[m_key]
        zones = sorted({b["zone"] for b in bucket})
        types: set[str] = set()
        alert_labels: set[str] = set()
        for b in bucket:
            fid = int(b["frame_id"])
            for d in dets_by_frame.get(fid, []):
                types.add(d["canonical_type"])
            for al in alerts_by_frame.get(fid, []):
                alert_labels.add(al)

        start_ts = bucket[0]["ts"]
        end_ts = bucket[-1]["ts"]
        obj_note = f"objects=[{', '.join(sorted(types))}]" if types else "sector clear"
        alert_note = f"; alerts=[{', '.join(sorted(alert_labels))}]" if alert_labels else ""
        text = f"{m_key[-5:]} ({len(bucket)}f) zones={','.join(zones)}: {obj_note}{alert_note}."
        summary_rows.append(("minute", m_key, start_ts, end_ts, text))
        minute_count += 1

        h_key = m_key[:13]
        hb = hour_buckets[h_key]
        hb["frames"] += len(bucket)
        hb["zones"].update(zones)
        hb["types"].update(types)
        hb["alerts"].update(alert_labels)
        if not hb["start"]:
            hb["start"] = start_ts
        hb["end"] = end_ts

        d_key = m_key[:10]
        db_b = day_buckets[d_key]
        db_b["frames"] += len(bucket)
        db_b["zones"].update(zones)
        db_b["types"].update(types)
        db_b["alerts"].update(alert_labels)
        if not db_b["start"]:
            db_b["start"] = start_ts
        db_b["end"] = end_ts

    hour_count = 0
    for h_key in sorted(hour_buckets):
        hb = hour_buckets[h_key]
        obj_note = ", ".join(sorted(hb["types"])) if hb["types"] else "no objects"
        alert_note = f"; alerts: {', '.join(sorted(hb['alerts']))}" if hb["alerts"] else ""
        text = (
            f"Hour {h_key[11:13]}:00 ({hb['frames']} frames across {', '.join(sorted(hb['zones']))}): "
            f"observed {obj_note}{alert_note}."
        )
        summary_rows.append(("hour", h_key, hb["start"], hb["end"], text))
        hour_count += 1

    day_count = 0
    for d_key in sorted(day_buckets):
        db_b = day_buckets[d_key]
        obj_note = ", ".join(sorted(db_b["types"])) if db_b["types"] else "no objects"
        alert_note = f" Alerts: {', '.join(sorted(db_b['alerts']))}." if db_b["alerts"] else " Zero alerts."
        text = (
            f"Date {d_key}: {db_b['frames']} frames across {', '.join(sorted(db_b['zones']))}; "
            f"observed {obj_note}.{alert_note}"
        )
        summary_rows.append(("day", d_key, db_b["start"], db_b["end"], text))
        day_count += 1

    db.replace_summaries(summary_rows)
    return {"minute": minute_count, "hour": hour_count, "day": day_count}


def one_sentence_summary(db: Database) -> str:
    """Summarise everything seen so far in one sentence built from structured facts."""
    frames = db.fetch_frames()
    if not frames:
        return "No frames yet: replay a scenario, or add a frame to start."
    entities, alerts = db.fetch_entities(), db.fetch_alerts()
    zones = [z.replace("_", " ") for z in dict.fromkeys(f["zone"] for f in frames) if z != "unknown"]
    where = join_list([f"the {z}" for z in zones]) if len(zones) <= 3 else f"{len(zones)} zones"
    footage = any(f["media_json"] for f in frames)
    if footage:
        detections: dict[int, list[dict]] = defaultdict(list)
        for d in db.fetch_detections():
            detections[d["frame_id"]].append(d)
        counts = peak_in_view([{"detections": rows} for rows in detections.values()])
    else:
        counts = Counter(e["canonical_type"] for e in entities)
    seen = join_list([f"{n} {plural(k, n)}" for k, n in counts.most_common(4)]) if counts else "no people or vehicles"
    if footage:
        seen = f"up to {seen} in a single view"
    first, last = frames[0]["ts"][11:16], frames[-1]["ts"][11:16]
    when = f"At {first}" if first == last else f"Between {first} and {last}"
    text = f"{when} the drone covered {where or 'the property'} and saw {seen}"
    if not alerts:
        return f"{text}; nothing needed attention."
    top = max(alerts, key=lambda a: (SEVERITY_RANK[a["severity"]], a["ts_epoch"]))
    count = "one alert" if len(alerts) == 1 else f"{len(alerts)} alerts, the most serious"
    return f"{text}, raising {count} {top['severity']}: {top['explanation']}"
