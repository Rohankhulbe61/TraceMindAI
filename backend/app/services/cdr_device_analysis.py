"""Compare device and SIM identifiers recorded across CDR sources."""

import re
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import timezone
from itertools import groupby

from app.services.cdr_service import cdr_subscriber_number

RESULT_LIMIT = 50
DEVICE_EXAMPLE_LIMIT = 8


@dataclass
class DeviceObservations:
    numbers: set[str] = field(default_factory=set)
    sims: set[str] = field(default_factory=set)
    sources: set[str] = field(default_factory=set)
    associations: dict = field(default_factory=dict)


def _identifier(value, pattern):
    value = (value or "").strip()
    return value if re.fullmatch(pattern, value) and value.strip("0") else ""


def analyze_cdr_devices(rows, fallback_party: str) -> dict:
    devices: dict[str, DeviceObservations] = defaultdict(DeviceObservations)
    previous = {}
    changes = deque(maxlen=RESULT_LIMIT)
    files = set()
    identifier_rows = unassigned_rows = ambiguous_times = change_count = 0

    for stamp, simultaneous in groupby(rows, key=lambda row: row.timestamp_normalized):
        utc = stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
        current = defaultdict(dict)
        for row in simultaneous:
            fields = row.structured_json
            files.add(row.evidence_id)
            imei = _identifier(fields.get("imei"), r"[0-9]{15,16}")
            imsi = _identifier(fields.get("imsi"), r"[0-9]{5,15}")
            if not imei and not imsi:
                continue
            identifier_rows += 1
            number = cdr_subscriber_number(fields, fallback_party)
            if not number:
                unassigned_rows += 1
            observation = {
                "number": number or None, "imei": imei or None, "imsi": imsi or None,
                "timestamp_utc": utc.isoformat(), "evidence_id": row.evidence_id,
                "filename": row.source_filename, "source_location": row.page_or_row, "record_id": row.id,
            }
            if imei:
                device = devices[imei]
                if number:
                    device.numbers.add(number)
                if imsi:
                    device.sims.add(imsi)
                device.sources.add(row.evidence_id)
                if (number or imsi) and len(device.associations) < DEVICE_EXAMPLE_LIMIT:
                    device.associations.setdefault((number, imsi), observation)
            if number and imsi:
                current[number].setdefault(imsi, observation)

        for number, observations in current.items():
            if len(observations) > 1:
                ambiguous_times += 1
                previous.pop(number, None)
                continue
            latest = next(iter(observations.values()))
            prior = previous.get(number)
            if prior and prior["imsi"] != latest["imsi"]:
                changes.append({"number": number, "before": prior, "after": latest})
                change_count += 1
            previous[number] = latest

    shared_devices = []
    for imei, device in devices.items():
        if len(device.numbers) > 1 or len(device.sims) > 1:
            shared_devices.append({
                "imei": imei, "number_count": len(device.numbers), "imsi_count": len(device.sims),
                "source_count": len(device.sources), "observations": list(device.associations.values()),
            })
    shared_devices.sort(key=lambda device: (-device["source_count"], -device["imsi_count"],
                                            -device["number_count"], device["imei"]))
    return {
        "source_count": len(files),
        "identifier_rows": identifier_rows,
        "unassigned_rows": unassigned_rows,
        "ambiguous_times": ambiguous_times,
        "shared_device_count": len(shared_devices),
        "shared_devices": shared_devices[:RESULT_LIMIT],
        "sim_change_count": change_count,
        "sim_changes": list(reversed(changes)),
    }
