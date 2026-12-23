"""Per-number review rules over chronological, accepted records from one CDR."""

import re
from collections import defaultdict, deque
from datetime import timedelta, timezone
from itertools import groupby


def _is_call(fields):
    tokens = set(re.findall(r"[A-Z0-9]+", fields.get("event_type", "").upper()))
    if tokens & {"SMS", "MMS", "DATA", "INTERNET", "GPRS", "TEXT", "MESSAGE"}:
        return False
    return bool(tokens & {"UNSPECIFIED", "CALL", "VOICE", "INCOMING", "OUTGOING", "MISSED",
                          "IN", "OUT", "MOC", "MTC", "MO", "MT", "VOLTE"})


def analyze_calls(rows, number, kind, page):
    findings = []
    seen = set()
    recent = defaultdict(deque)
    history = deque()
    history_count = call_count = excluded = 0
    first_hour = None
    week = timedelta(days=7)

    def calls():
        nonlocal excluded
        for row in rows:
            fields = row.structured_json
            if not _is_call(fields):
                excluded += 1
                continue
            stamp = row.timestamp_normalized
            utc = stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
            yield utc, fields["callee"] if fields["caller"] == number else fields["caller"], {
                "record_id": row.id, "source_location": row.page_or_row, "timestamp_utc": utc.isoformat(),
                "caller": fields["caller"], "callee": fields["callee"], "seconds": fields["duration_seconds"],
            }

    for hour, group in groupby(calls(), key=lambda item: item[0].replace(minute=0, second=0, microsecond=0)):
        if first_hour is None:
            first_hour = hour
        while history and hour - history[0][0] > week:
            history_count -= history.popleft()[1]
        bucket = []
        for stamp, contact, source in group:
            bucket.append(source)
            call_count += 1
            if contact == number:
                continue
            if contact not in seen and hour - first_hour >= week:
                findings.append({"kind": "new_contact", "contact": contact, "rows": [source]})
            seen.add(contact)
            if source["seconds"] is not None and 0 < source["seconds"] <= 10:
                window = recent[contact]
                while window and stamp - window[0][0] > timedelta(minutes=10):
                    window.popleft()
                window.append((stamp, source))
                if len(window) == 3:
                    findings.append({"kind": "short_calls", "contact": contact,
                                     "rows": [entry for _, entry in window]})
                    window.clear()
        if hour - first_hour >= week and len(bucket) >= 5 and len(bucket) * 168 >= history_count * 3:
            findings.append({"kind": "spike", "prior_calls": history_count, "rows": bucket})
        history.append((hour, len(bucket)))
        history_count += len(bucket)

    counts = {name: 0 for name in ("spike", "short_calls", "new_contact")}
    for finding in findings:
        counts[finding["kind"]] += 1
    matches = [item for item in findings if kind == "all" or item["kind"] == kind]
    matches.sort(key=lambda item: item["rows"][0]["timestamp_utc"], reverse=True)
    return {"counts": counts, "calls": call_count, "excluded": excluded, "total": len(matches),
            "findings": matches[(page - 1) * 10:page * 10]}
