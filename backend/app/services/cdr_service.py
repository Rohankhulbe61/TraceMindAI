"""Read call detail records while preserving source-row references."""

import csv
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
MAX_CDR_ROWS = 100_000
ALIASES = {
    "caller": ("caller", "calling_number", "calling_party", "a_party", "a_number"),
    "callee": ("callee", "called_number", "called_party", "b_party", "b_number"),
    "timestamp": ("timestamp", "timestamp_ist", "call_start", "call_start_ist", "start_time", "start_time_ist"),
    "duration_seconds": ("duration_seconds", "duration_sec", "call_duration_sec"),
    "event_type": ("event_type", "call_type", "record_type"),
    "direction": ("direction", "call_direction"),
    "subscriber_number": ("subscriber_number", "subscriber_msisdn", "served_msisdn", "msisdn"),
    "imei": ("imei",),
    "imsi": ("imsi",),
    "cell_id": ("cell_id", "tower_id"),
    "lac": ("lac", "location_area_code"),
    "tac": ("tac", "tracking_area_code"),
    "operator": ("operator", "network_operator"),
    "plmn": ("plmn", "plmn_id"),
    "tower_latitude": ("tower_latitude", "tower_lat", "cell_latitude", "cell_lat"),
    "tower_longitude": ("tower_longitude", "tower_lon", "tower_lng", "cell_longitude", "cell_lon", "cell_lng"),
}


def _column_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def cdr_columns(header: list[str]) -> dict[str, int]:
    names = [_column_name(name) for name in header]
    columns = {}
    for field, aliases in ALIASES.items():
        matches = [index for index, name in enumerate(names) if name in aliases]
        if len(matches) > 1:
            return {}
        if matches:
            columns[field] = matches[0]
    if not {"caller", "callee", "timestamp", "duration_seconds"} <= columns.keys():
        return {}
    return columns


def normalize_party(value: str) -> str:
    party = re.sub(r"[\s().-]", "", value)
    return party if re.fullmatch(r"\+?[0-9]{1,32}", party) else ""


def cdr_subscriber_number(fields: dict, fallback_party: str) -> str:
    return normalize_party(fields.get("subscriber_number") or fields.get(fallback_party, ""))


def extract_cdr(path: Path):
    records = []
    rejections: Counter[str] = Counter()
    seen = set()
    duplicates = rows_read = 0
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source, strict=True)
        header = next(reader)
        columns = cdr_columns(header)
        is_ist = _column_name(header[columns["timestamp"]]).endswith("_ist")
        while True:
            line = reader.line_num + 1
            row = next(reader, None)
            if row is None:
                break
            if not any(cell.strip() for cell in row):
                continue
            rows_read += 1
            if rows_read > MAX_CDR_ROWS:
                raise ValueError(f"CDR CSV exceeds the {MAX_CDR_ROWS:,}-row limit.")
            if len(row) != len(header):
                rejections["Column count differs from header"] += 1
                continue
            fields = {field: row[index].strip() for field, index in columns.items()}
            fields["caller"] = normalize_party(fields["caller"])
            fields["callee"] = normalize_party(fields["callee"])
            if not fields["caller"] or not fields["callee"]:
                rejections["Invalid calling or called number"] += 1
                continue
            duration = fields["duration_seconds"]
            if duration and not re.fullmatch(r"[0-9]{1,9}", duration):
                rejections["Invalid duration in seconds"] += 1
                continue
            raw_timestamp = fields.pop("timestamp")
            try:
                if len(raw_timestamp) > 64 or not re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", raw_timestamp):
                    raise ValueError
                timestamp = datetime.fromisoformat(raw_timestamp.replace("Z", "+00:00"))
                if timestamp.tzinfo is None and is_ist:
                    timestamp = timestamp.replace(tzinfo=IST)
                if timestamp.tzinfo is None:
                    raise ValueError
                normalized = timestamp.astimezone(timezone.utc)
            except (ValueError, OverflowError):
                rejections["Invalid timestamp or missing UTC offset"] += 1
                continue
            if any(len(value) > 128 for value in fields.values()):
                rejections["Field exceeds 128 characters"] += 1
                continue
            fingerprint = tuple(row)
            if fingerprint in seen:
                duplicates += 1
                continue
            seen.add(fingerprint)
            fields["duration_seconds"] = int(duration) if duration else None
            fields["event_type"] = fields.get("event_type", "").upper() or "UNSPECIFIED"
            records.append({
                "record_index": line - 1,
                "page_or_row": f"Line {line}",
                "timestamp_raw": raw_timestamp,
                "timestamp_normalized": normalized,
                "timezone_detected": timestamp.strftime("%z"),
                "content": " | ".join(f"{key}: {value}" for key, value in fields.items() if value is not None),
                "structured_json": fields,
            })
    return "", {
        "is_cdr": True,
        "rows_read": rows_read,
        "rows_accepted": len(records),
        "rows_rejected": sum(rejections.values()),
        "duplicates": duplicates,
        "rejection_reasons": dict(rejections),
    }, records
