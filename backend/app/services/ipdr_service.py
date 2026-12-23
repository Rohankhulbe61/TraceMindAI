"""Deterministic IPDR ingestion, summaries, leads and exact NAT attribution.

The CSV is read with csv.DictReader, never through prose extraction or NLP.
Times in *_ist columns are local Asia/Kolkata by the source schema.
"""

import csv
import hashlib
import heapq
import ipaddress
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median, mean, pstdev
from typing import Any

from app.config import settings

IST = timezone(timedelta(hours=5, minutes=30))
IPDR_COLUMNS = (
    "record_id", "start_time_ist", "end_time_ist", "duration_sec", "msisdn", "imsi", "imei",
    "private_ip", "private_port", "public_ip", "public_port", "dest_ip", "dest_port",
    "protocol", "application", "uplink_bytes", "downlink_bytes", "cell_id", "rat",
)


def is_ipdr_header(columns: list[str] | None) -> bool:
    return bool(columns and set(IPDR_COLUMNS).issubset({c.strip().lower().lstrip("\ufeff") for c in columns}))


def parse_ist(value: str) -> datetime:
    raw = str(value or "").strip()
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        dt = None
        for fmt in ("%d/%m/%Y %H:%M:%S", "%d-%m-%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
            try:
                dt = datetime.strptime(raw, fmt)
                break
            except ValueError:
                pass
        if dt is None:
            raise ValueError("invalid IST timestamp")
    return (dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST))


def _positive_int(value: str, name: str, *, maximum: int | None = None) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"invalid {name}") from None
    if n < 0 or (maximum is not None and n > maximum):
        raise ValueError(f"invalid {name}")
    return n


def _validate(row: dict[str, str]) -> tuple[datetime, datetime]:
    if not row["msisdn"]:
        raise ValueError("missing msisdn")
    start, end = parse_ist(row["start_time_ist"]), parse_ist(row["end_time_ist"])
    if end < start:
        raise ValueError("end before start")
    for col in ("duration_sec", "uplink_bytes", "downlink_bytes"):
        _positive_int(row[col], col)
    for col in ("private_port", "public_port", "dest_port"):
        if row[col]:
            _positive_int(row[col], col, maximum=65535)
    for col in ("private_ip", "public_ip", "dest_ip"):
        if row[col]:
            try:
                ipaddress.ip_address(row[col])
            except ValueError:
                raise ValueError(f"invalid {col}") from None
    return start, end


def extract_ipdr(path: Path) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    records = []
    rejected = Counter()
    rejected_rows = []
    seen = set()
    duplicate_count = 0
    date_min = date_max = None
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        if not is_ipdr_header(reader.fieldnames):
            raise ValueError("Not an IPDR CSV")
        columns = [c.strip().lower().lstrip("\ufeff") for c in reader.fieldnames or []]
        for row_index, source_row in enumerate(reader, start=2):
            row = {k: str(v or "").strip() for k, v in zip(columns, source_row.values())}
            try:
                if None in source_row or len(source_row) != len(columns):
                    raise ValueError("column count mismatch")
                start, end = _validate(row)
            except ValueError as exc:
                rejected[str(exc)] += 1
                if len(rejected_rows) < 100:
                    rejected_rows.append({"row": row_index, "reason": str(exc)})
                continue
            fingerprint = tuple(row[c] for c in IPDR_COLUMNS if c != "record_id")
            duplicate = fingerprint in seen
            duplicate_count += int(duplicate)
            seen.add(fingerprint)
            date_min = min(date_min, start) if date_min else start
            date_max = max(date_max, end) if date_max else end
            records.append({
                "record_index": row_index - 2,
                "page_or_row": f"Row {row_index}",
                "timestamp_raw": row["start_time_ist"],
                "timestamp_normalized": start.astimezone(timezone.utc),
                "timezone_detected": "IST (+05:30, source column)",
                "content": f"IPDR session {row['record_id']} | subscriber {row['msisdn']}",
                "structured_json": {**row, "source_row": row_index, "is_duplicate": duplicate},
            })
    metadata = {
        "is_ipdr": True, "columns": columns, "rows_read": len(records) + sum(rejected.values()),
        "rows_accepted": len(records), "rows_rejected": sum(rejected.values()),
        "rejection_reasons": dict(rejected), "rejected_row_examples": rejected_rows,
        "duplicates": duplicate_count,
        "date_start_ist": date_min.isoformat() if date_min else None,
        "date_end_ist": date_max.isoformat() if date_max else None,
    }
    return "IPDR CSV; use structured analysis and source CSV export.", metadata, records


def _top(counter: Counter, limit: int = 10) -> list[dict[str, Any]]:
    return [{"value": k, "sessions": v} for k, v in counter.most_common(limit)]


def _bytes(n: int) -> str:
    return f"{n / 1048576:.1f} MB"


def analyze_ipdr(records: list[Any], metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    """Single pass aggregation with bounded citations; O(rows + groups log groups)."""
    metadata = metadata or {}
    sessions = []
    by_sub = defaultdict(list)
    by_dest = defaultdict(lambda: {"subscribers": set(), "bytes": 0, "rows_by_subscriber": {}})
    overview = {key: defaultdict(lambda: {"sessions": 0, "uplink_bytes": 0, "downlink_bytes": 0})
                for key in ("day", "hour", "application", "rat")}
    for rec in records:
        r = rec.structured_json if hasattr(rec, "structured_json") else rec["structured_json"]
        if r.get("is_duplicate"):
            continue
        start, end = parse_ist(r["start_time_ist"]), parse_ist(r["end_time_ist"])
        up, down = int(r["uplink_bytes"]), int(r["downlink_bytes"])
        row_number = int(r.get("source_row") or (rec.record_index + 2 if hasattr(rec, "record_index") else 0))
        s = {**r, "start": start, "end": end, "up": up, "down": down, "row": row_number}
        sessions.append(s)
        by_sub[r["msisdn"]].append(s)
        if r["dest_ip"]:
            target = by_dest[r["dest_ip"]]
            target["subscribers"].add(r["msisdn"])
            target["bytes"] += up + down
            target["rows_by_subscriber"].setdefault(r["msisdn"], row_number)
        for category, value in (("day", start.date().isoformat()), ("hour", f"{start.hour:02d}"),
                                ("application", r["application"] or "Unknown"), ("rat", r["rat"] or "Unknown")):
            bucket = overview[category][value]
            bucket["sessions"] += 1
            bucket["uplink_bytes"] += up
            bucket["downlink_bytes"] += down

    leads = []
    profiles = {}

    # Sweep intervals within exact NAT tuples; keep a small set of reviewable ambiguity examples.
    nat_groups = defaultdict(list)
    for s in sessions:
        if s["public_ip"] and s["public_port"] and s["protocol"]:
            nat_groups[(s["public_ip"], str(int(s["public_port"])), s["protocol"].upper())].append(s)
    ambiguities = []
    ambiguity_groups = []
    ambiguous_count = 0
    for (ip, port, protocol), group in nat_groups.items():
        expiry_heap = []
        active_by_number = defaultdict(dict)
        first_ambiguity = None
        tuple_overlap_events = 0
        for sequence, s in enumerate(sorted(group, key=lambda x: x["start"])):
            while expiry_heap and expiry_heap[0][0] <= s["start"]:
                _, expired_sequence, expired_number = heapq.heappop(expiry_heap)
                active_by_number[expired_number].pop(expired_sequence, None)
                if not active_by_number[expired_number]:
                    del active_by_number[expired_number]
            has_other = len(active_by_number) > (1 if s["msisdn"] in active_by_number else 0)
            if has_other:
                ambiguous_count += 1
                tuple_overlap_events += 1
                if first_ambiguity is None or len(ambiguities) < 10:
                    other_number = next(number for number in active_by_number if number != s["msisdn"])
                    other = next(iter(active_by_number[other_number].values()))
                    example = {"public_ip": ip, "public_port": port, "protocol": protocol,
                               "at_ist": s["start"].isoformat(),
                               "subscribers": sorted({s["msisdn"], other_number}),
                               "source_rows": sorted({s["row"], other["row"]})}
                    if first_ambiguity is None:
                        first_ambiguity = example
                    if len(ambiguities) < 10:
                        ambiguities.append(example)
            active_by_number[s["msisdn"]][sequence] = s
            heapq.heappush(expiry_heap, (s["end"], sequence, s["msisdn"]))
        if first_ambiguity:
            ambiguity_groups.append({**first_ambiguity, "overlap_events": tuple_overlap_events})

    def lead(kind, subscriber, title, happened, comparison, why, innocent, next_record, rows, score, gap=None, dest_ip=None):
        key = f"{kind}|{subscriber}|{','.join(map(str, sorted(rows)[:20]))}"
        leads.append({"id": hashlib.sha256(key.encode()).hexdigest()[:12], "kind": kind,
                      "msisdn": subscriber, "title": title, "what_happened": happened,
                      "compared_with": comparison, "why_it_matters": why,
                      "innocent_explanation": innocent,
                      "ipdr_limit": "IPDR shows connection metadata and byte counts, not content, user identity, intent, or guilt.",
                      "next_record": next_record, "source_rows": sorted(set(rows))[:20],
                      "source_row_count": len(set(rows)), "score": score,
                      "ranking_reason": {
                          "session_upload": "High priority: large absolute upload and strong departure from this number's median; night timing adds five points.",
                          "ambiguous_attribution": "High priority: an exact public tuple has overlapping sessions for different numbers, so subscriber attribution is unresolved.",
                          "shared_imei": "High priority: a device identifier links several numbers and merits subscriber assignment checks.",
                          "daily_upload": "High priority: a large day compared with this number's own median day.",
                          "unusual_night": "Moderate priority: repeated night sessions depart from this number's recorded hours and meet a minimum traffic volume.",
                          "multiple_imeis": "Moderate priority: a number appears on several handsets; device changes need context.",
                          "rare_destination": "Lower priority: few subscribers used this destination, although legitimate private services can be rare.",
                          "regular_connections": "Lower priority: timing is highly regular, a pattern common in legitimate automation.",
                      }.get(kind, "Review priority based on the stated rule.") + " The score orders review only; it is not a probability of wrongdoing.",
                      "gap": gap, "dest_ip": dest_ip})

    for example in ambiguity_groups:
        numbers = ", ".join(example["subscribers"])
        tuple_text = f"{example['public_ip']}:{example['public_port']}/{example['protocol']}"
        lead("ambiguous_attribution", numbers, f"Ambiguous public tuple {tuple_text}",
             f"{example['overlap_events']} overlapping session start(s) on {tuple_text}; at {example['at_ist']} the matching numbers include {numbers}.",
             "The same public IP, source port, protocol, and time match more than one number.",
             "An attribution request using this tuple cannot identify a single subscriber from this file.",
             "Carrier NAT reuse or an export overlap may explain the collision.",
             "Request carrier NAT allocation logs for this exact tuple and time.",
             example["source_rows"], 75,
             gap="The IPDR overlap prevents a unique attribution for this lead.")

    for number, items in by_sub.items():
        ups = [s["up"] for s in items]
        typical = median(ups)
        daily = defaultdict(list)
        destinations, cells, handsets = Counter(), Counter(), Counter()
        hour_counts = Counter()
        for s in items:
            daily[s["start"].date().isoformat()].append(s)
            destinations[s["dest_ip"]] += bool(s["dest_ip"])
            cells[s["cell_id"]] += bool(s["cell_id"])
            handsets[s["imei"]] += bool(s["imei"])
            hour_counts[s["start"].hour] += 1
        daily_uploads = [sum(x["up"] for x in group) for group in daily.values()]
        typical_day = median(daily_uploads)
        profiles[number] = {
            "msisdn": number, "sessions": len(items), "uplink_bytes": sum(ups),
            "downlink_bytes": sum(s["down"] for s in items), "median_session_upload_bytes": typical,
            "median_session_downlink_bytes": median(s["down"] for s in items),
            "median_session_duration_sec": median(int(s["duration_sec"]) for s in items),
            "median_daily_upload_bytes": typical_day, "active_hours": sorted(hour_counts),
            "destinations": _top(destinations), "cells": _top(cells), "handsets": _top(handsets),
            "distinct_destinations": len(destinations), "distinct_cells": len(cells),
            "distinct_handsets": len(handsets),
            "first_seen_ist": min(s["start"] for s in items).isoformat(),
            "last_seen_ist": max(s["end"] for s in items).isoformat(),
        }
        for s in items:
            if s["up"] >= settings.ipdr_min_session_upload_bytes and s["up"] >= settings.ipdr_upload_ratio * max(typical, 1):
                ratio = s["up"] / max(typical, 1)
                lead("session_upload", number, f"Large upload session for {number}",
                     f"{_bytes(s['up'])} uploaded at {s['start'].isoformat()} to {s['dest_ip'] or 'an unrecorded destination'}.",
                     f"{ratio:.1f} times this subscriber's median session upload ({_bytes(typical)}).",
                     "A large departure from this number's own session pattern merits verification.",
                     "A backup, software update, or legitimate file transfer may explain it.",
                     "Request the relevant service or destination access logs and subscriber assignment record.",
                     [s["row"]], min(95, 60 + int(min(ratio, 20))) + (5 if s["start"].hour < 6 else 0),
                     dest_ip=s["dest_ip"])
        if len(daily) >= 3:
            for date, group in daily.items():
                volume = sum(s["up"] for s in group)
                if volume >= settings.ipdr_min_daily_upload_bytes and volume >= settings.ipdr_upload_ratio * max(typical_day, 1):
                    lead("daily_upload", number, f"Large upload day for {number}",
                         f"{_bytes(volume)} uploaded on {date}.",
                         f"{volume / max(typical_day, 1):.1f} times this subscriber's median daily upload ({_bytes(typical_day)}).",
                         "The daily total differs sharply from this number's usual days.",
                         "A scheduled backup or legitimate transfer may explain it.",
                         "Request service logs for this date and the subscriber assignment record.",
                         [s["row"] for s in group], 70)
        night = [s for s in items if settings.ipdr_night_start_hour <= s["start"].hour <= settings.ipdr_night_end_hour]
        # A single unusual night requires enough prior sessions and an established daytime pattern.
        if len(items) >= 10 and len(night) >= settings.ipdr_night_min_sessions:
            night_days = defaultdict(list)
            for s in night:
                night_days[s["start"].date().isoformat()].append(s)
            baseline_fraction = (len(night) - max(map(len, night_days.values()))) / max(1, len(items) - max(map(len, night_days.values())))
            if baseline_fraction <= settings.ipdr_night_baseline_fraction:
                date, group = max(night_days.items(), key=lambda x: len(x[1]))
                if (len(group) >= settings.ipdr_night_min_sessions
                        and sum(s["up"] + s["down"] for s in group) >= settings.ipdr_night_min_bytes):
                    lead("unusual_night", number, f"Unusual night activity for {number}",
                         f"{len(group)} sessions during {settings.ipdr_night_start_hour:02d}:00–{settings.ipdr_night_end_hour:02d}:59 IST on {date}.",
                         f"Outside that night, {baseline_fraction:.1%} of sessions fell in these hours.",
                         "The timing differs from this number's recorded pattern.",
                         "Shift work, travel, or an automated job may explain it.",
                         "Request subscriber usage context and destination service logs for that night.",
                         [s["row"] for s in group], 65)

    imei_numbers = defaultdict(set)
    imei_rows = defaultdict(dict)
    number_imeis = defaultdict(set)
    for s in sessions:
        if s["imei"]:
            imei_numbers[s["imei"]].add(s["msisdn"])
            number_imeis[s["msisdn"]].add(s["imei"])
            imei_rows[s["imei"]].setdefault(s["msisdn"], s["row"])
    for imei, numbers in imei_numbers.items():
        if len(numbers) > 1:
            lead("shared_imei", ", ".join(sorted(numbers)), f"Handset {imei} used by several numbers",
                 f"IMEI {imei} appears with {len(numbers)} numbers: {', '.join(sorted(numbers))}.",
                 "One IMEI would ordinarily identify one device; the file records several SIMs with it.",
                 "The SIMs may have been swapped in a shared handset.",
                 "A family or work handset may legitimately use multiple SIMs.",
                 "Request SIM assignment and handset ownership records.", list(imei_rows[imei].values()), 72)
    for number, imeis in number_imeis.items():
        if len(imeis) > 1:
            rows = [next(s["row"] for s in by_sub[number] if s["imei"] == imei) for imei in sorted(imeis)]
            lead("multiple_imeis", number, f"Several handsets for {number}",
                 f"Number {number} appears with {len(imeis)} IMEIs.",
                 "Compared with a single handset identifier for this number.",
                 "A device change may help explain shifts in other leads.",
                 "An upgrade or repaired device may explain it.",
                 "Request device assignment or SIM change records.", rows, 55)
    if len(by_sub) > settings.ipdr_rare_destination_max_subscribers:
        for dest, data in by_dest.items():
            if (len(data["subscribers"]) <= settings.ipdr_rare_destination_max_subscribers
                    and data["bytes"] >= settings.ipdr_rare_destination_min_bytes):
                numbers = sorted(data["subscribers"])
                lead("rare_destination", ", ".join(numbers), f"Uncommon destination {dest}",
                     f"{dest} was contacted by {len(numbers)} subscriber(s), with {_bytes(data['bytes'])} transferred.",
                     f"Seen among {len(by_sub)} subscribers in this file; at most {settings.ipdr_rare_destination_max_subscribers} used it.",
                     "A low prevalence destination can be worth checking when the traffic volume is material.",
                     "A private business or personal service may naturally have few users.",
                     "Request destination service logs or registration records.",
                     list(data["rows_by_subscriber"].values()), 50, dest_ip=dest)
    by_pair = defaultdict(list)
    for s in sessions:
        if s["dest_ip"]:
            by_pair[(s["msisdn"], s["dest_ip"], s["dest_port"], s["protocol"])].append(s)
    for (number, dest, port, protocol), group in by_pair.items():
        if (len(group) < settings.ipdr_beacon_min_sessions
                or sum(s["up"] + s["down"] for s in group) < settings.ipdr_beacon_min_bytes):
            continue
        ordered = sorted(group, key=lambda s: s["start"])
        intervals = [(b["start"] - a["start"]).total_seconds() for a, b in zip(ordered, ordered[1:])]
        if intervals and min(intervals) > 0 and mean(intervals) >= 60:
            cv = pstdev(intervals) / mean(intervals)
            if cv <= settings.ipdr_beacon_max_interval_cv:
                lead("regular_connections", number, f"Regular connections to {dest}",
                     f"{len(group)} connections to {dest}:{port}/{protocol} at roughly {mean(intervals):.0f} second intervals.",
                     f"Interval variation is {cv:.2f}, within the configured {settings.ipdr_beacon_max_interval_cv:.2f} threshold.",
                     "Regular timing can indicate an automated client worth identifying.",
                     "Health checks, notifications, or app polling often behave this way.",
                     "Request application and destination server logs for these times.",
                     [s["row"] for s in group], 48, dest_ip=dest)
    leads.sort(key=lambda x: (-x["score"], x["kind"], x["id"]))
    for rank, item in enumerate(leads, 1):
        item["rank"] = rank
    return {
        "kind": "ipdr", "quality": {**metadata, "sessions_analyzed": len(sessions),
            "subscriber_coverage": round(sum(bool(s["msisdn"]) for s in sessions) / max(len(sessions), 1), 4),
            "time_coverage": round(sum(bool(s["start"]) for s in sessions) / max(len(sessions), 1), 4),
            "public_tuple_coverage": round(sum(bool(s["public_ip"] and s["public_port"] and s["protocol"])
                                           for s in sessions) / max(len(sessions), 1), 4),
            "destination_coverage": round(sum(bool(s["dest_ip"]) for s in sessions) / max(len(sessions), 1), 4),
            "handset_coverage": round(sum(bool(s["imei"]) for s in sessions) / max(len(sessions), 1), 4),
            "cell_coverage": round(sum(bool(s["cell_id"]) for s in sessions) / max(len(sessions), 1), 4)},
        "overview": {key: [{"value": label, **values} for label, values in sorted(groups.items())]
                     for key, groups in overview.items()},
        "totals": {"sessions": len(sessions), "subscribers": len(by_sub),
                   "uplink_bytes": sum(s["up"] for s in sessions), "downlink_bytes": sum(s["down"] for s in sessions)},
        "profiles": profiles, "leads": leads,
        "attribution_summary": {"ambiguous_interval_events": ambiguous_count, "examples": ambiguities},
        "gaps": [{"lead_id": l["id"], "reason": l["gap"], "request": l["next_record"]}
                 for l in leads if l["gap"]],
        "method": "Deterministic aggregation of accepted, nonduplicate IPDR rows. IST is explicit in source headers. Leads are review prompts; no content, location, identity or intent is inferred. Cell distance is not tested without cell coordinates.",
    }


def attribute(records: list[Any], public_ip: str, port: int, protocol: str, at_ist: str) -> dict[str, Any]:
    """Require public IP, source port, protocol and interval overlap. Never infer from IP alone."""
    instant = parse_ist(at_ist)
    matches = []
    for rec in records:
        r = rec.structured_json if hasattr(rec, "structured_json") else rec["structured_json"]
        if r.get("is_duplicate") or r.get("public_ip") != public_ip or not r.get("public_port"):
            continue
        if int(r["public_port"]) != port:
            continue
        if r.get("protocol", "").lower() != protocol.lower():
            continue
        if parse_ist(r["start_time_ist"]) <= instant < parse_ist(r["end_time_ist"]):
            matches.append({"msisdn": r["msisdn"], "source_row": r.get("source_row"),
                            "start_ist": r["start_time_ist"], "end_ist": r["end_time_ist"]})
    subscribers = sorted({m["msisdn"] for m in matches})
    return {"subscribers": subscribers, "ambiguous": len(subscribers) > 1,
            "matches": matches, "status": "no match" if not matches else "ambiguous" if len(subscribers) > 1 else "matched"}


def subscriber_graph(records: list[Any], number: str, cap: int = 25) -> dict[str, Any]:
    pairs = {}
    for rec in records:
        r = rec.structured_json if hasattr(rec, "structured_json") else rec["structured_json"]
        if r.get("is_duplicate") or r.get("msisdn") != number:
            continue
        start_ist = parse_ist(r["start_time_ist"]).isoformat()
        end_ist = parse_ist(r["end_time_ist"]).isoformat()
        for kind, field in (("destination", "dest_ip"), ("cell", "cell_id"), ("handset", "imei")):
            value = r.get(field)
            if not value:
                continue
            key = (kind, value)
            edge = pairs.setdefault(key, {"kind": kind, "value": value, "sessions": 0,
                                          "uplink_bytes": 0, "downlink_bytes": 0,
                                          "first_seen_ist": start_ist, "last_seen_ist": end_ist, "source_rows": []})
            edge["sessions"] += 1
            edge["uplink_bytes"] += int(r["uplink_bytes"])
            edge["downlink_bytes"] += int(r["downlink_bytes"])
            edge["first_seen_ist"] = min(edge["first_seen_ist"], start_ist)
            edge["last_seen_ist"] = max(edge["last_seen_ist"], end_ist)
            if len(edge["source_rows"]) < 20:
                edge["source_rows"].append(r.get("source_row"))
    edges = sorted(pairs.values(), key=lambda x: (-x["sessions"], x["kind"], x["value"]))
    return {"msisdn": number, "shown": min(cap, len(edges)), "total": len(edges), "edges": edges[:cap]}
