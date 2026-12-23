"""Build a chronological sequence of reported cell tower observations."""

from datetime import timezone
from itertools import groupby
import math

from app.services.cdr_service import cdr_subscriber_number

TIMELINE_LIMIT = 500
TOWERS_PER_STEP_LIMIT = 20
TOWER_FIELDS = ("cell_id", "operator", "plmn", "lac", "tac")


def _coordinates(fields: dict):
    try:
        latitude = float(fields.get("tower_latitude", ""))
        longitude = float(fields.get("tower_longitude", ""))
    except (TypeError, ValueError):
        return None
    if math.isfinite(latitude) and math.isfinite(longitude) and -90 <= latitude <= 90 and -180 <= longitude <= 180:
        return latitude, longitude
    return None


def analyze_cdr_towers(rows, subscriber: str, fallback_party: str) -> dict:
    observations = (
        row for row in rows
        if row.structured_json.get("cell_id") and cdr_subscriber_number(row.structured_json, fallback_party) == subscriber
    )
    coordinates = {}
    conflicting = set()
    referenced = {}
    steps = []
    prior_towers = set()
    total_steps = observation_count = 0

    for timestamp, simultaneous in groupby(observations, key=lambda row: row.timestamp_normalized):
        observed = {}
        for row in simultaneous:
            fields = row.structured_json
            key = tuple(fields.get(field, "") for field in TOWER_FIELDS)
            source = {"record_id": row.id, "source_location": row.page_or_row}
            observed.setdefault(key, source)
            observation_count += 1
            point = _coordinates(fields)
            if point is not None:
                if key in coordinates and coordinates[key][0] != point:
                    conflicting.add(key)
                coordinates.setdefault(key, (point, source))

        current_towers = set(observed)
        if current_towers == prior_towers:
            continue
        prior_towers = current_towers
        total_steps += 1
        if len(steps) == TIMELINE_LIMIT:
            continue
        frame = []
        for key in sorted(observed)[:TOWERS_PER_STEP_LIMIT]:
            index = referenced.setdefault(key, len(referenced))
            frame.append({"tower_index": index, **observed[key]})
        stamp = timestamp.astimezone(timezone.utc) if timestamp.tzinfo else timestamp.replace(tzinfo=timezone.utc)
        steps.append({"timestamp_utc": stamp.isoformat(), "tower_count": len(observed), "observations": frame})

    towers = []
    for key in referenced:
        tower = dict(zip(TOWER_FIELDS, key))
        tower["coordinate_status"] = "missing"
        if key in conflicting:
            tower["coordinate_status"] = "conflicting"
        elif key in coordinates:
            (latitude, longitude), source = coordinates[key]
            tower.update(latitude=latitude, longitude=longitude, coordinate_status="mapped", coordinate_source=source)
        towers.append(tower)
    return {"observation_count": observation_count, "total_steps": total_steps, "towers": towers, "steps": steps}
