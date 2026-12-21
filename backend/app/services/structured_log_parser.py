"""Structured [ts] key=value forensic log parser, header/footer splitter, TZ precedence & data-quality detector.

Implements WI-01, WI-02, WI-03, and WI-05:
- Detects structured log files containing '[<ISO or space timestamp>] event_id=...' lines.
- Separates DOCUMENT_HEADER and DOCUMENT_FOOTER framing text as case metadata (asset reference only),
  excluded from ECVE findings, undated-claim counts, entity extraction, and EvidenceX.
- Parses typed key=value tokens including quoted strings, curly quotes, unquoted multi-word values,
  integer/hex/ISO coercions, and normalized cross-source aliases.
- Resolves offset-less timestamps using: (1) same-source dominant explicit offset,
  (2) whole-file dominant explicit offset, (3) workspace default (never investigator OS locale).
- Detects DUPLICATE, ID_COLLISION, TRUNCATED_RECORD, MISSING_FIELD, UNQUOTED_VALUE, OFFSET_MISSING.
"""

from collections import Counter, defaultdict
from ipaddress import ip_address, ip_network
from urllib.parse import urlsplit
from datetime import datetime, timedelta, timezone

import hashlib
import re
from typing import Any, Dict, List, Optional, Tuple

from app.services.schema_mapping_service import normalize_aliases


# Matches a line starting with [<timestamp>] followed by event_id=<id>
# Accepts both 'T' and space separator, optional fractional seconds, optional offset (Z, +HH:MM, -HHMM)
STRUCTURED_EVENT_LINE_RE = re.compile(
    r"^\[(\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:\s*(?:Z|[+-]\d{2}:?\d{2}))?)\]\s+(.*)$"
)
EXPLICIT_OFFSET_RE = re.compile(r"(Z|[+-]\d{2}:?\d{2})$", re.IGNORECASE)
KV_KEY_START_RE = re.compile(r"^([a-zA-Z_][a-zA-Z0-9_]*)=(.*)$")
INT_FIELDS = frozenset({
    "bytes_out", "bytes_in", "bytes", "size", "file_count", "duration_s", "pid",
    "dst_port", "push_no", "items_read", "rcpt_count", "returned", "shares",
    "status", "url_count", "resp_len", "queries_24h", "logon_type",
})
ISO_TIME_FIELDS = frozenset({"created_si", "created_fn"})

# Header metadata extractors (assets only — never used as incident entities/findings)
_HEADER_HOST_IP_RE = re.compile(
    r"\b([A-Z0-9][A-Z0-9.-]{0,252})\s*\((\d{1,3}(?:\.\d{1,3}){3})\)",
    re.IGNORECASE,
)
_HEADER_HOST_RE = re.compile(r"\b([A-Z0-9-]*DC-?[0-9]+)\b", re.IGNORECASE)
_HEADER_CORP_DOMAIN_RE = re.compile(r"Corporate (?:mail )?domain:\s*([A-Za-z0-9.-]+\.[A-Za-z]{2,})", re.IGNORECASE)
_HEADER_VPN_POOL_RE = re.compile(r"VPN (?:address )?pool\s+(\d{1,3}(?:\.\d{1,3}){3}/\d{1,2})", re.IGNORECASE)
_HEADER_INTERNAL_RANGE_RE = re.compile(r"Internal (?:ranges?|network):?\s*(\d{1,3}(?:\.\d{1,3}){3}/\d{1,2})", re.IGNORECASE)


def _format_offset(offset_td: timedelta) -> str:
    total_sec = int(offset_td.total_seconds())
    sign = "+" if total_sec >= 0 else "-"
    abs_sec = abs(total_sec)
    hh = abs_sec // 3600
    mm = (abs_sec % 3600) // 60
    return f"{sign}{hh:02d}:{mm:02d}"


def _parse_offset_str(off_str: str) -> Optional[timedelta]:
    s = (off_str or "").strip().upper()
    if s == "Z":
        return timedelta(0)
    m = re.fullmatch(r"([+-])(\d{2}):?(\d{2})", s)
    if not m:
        return None
    sign = 1 if m.group(1) == "+" else -1
    return sign * timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))


def _parse_iso_ts_raw(ts_raw: str) -> Tuple[Optional[datetime], Optional[str], bool]:
    """Parse raw event timestamp without inventing a timezone.

    Returns (dt_utc_or_none, explicit_offset_label_or_none, has_offset).
    """
    s = (ts_raw or "").strip()
    if not s:
        return None, None, False
    # Normalize space separator to T for fromisoformat compatibility
    norm = re.sub(r"^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})", r"\1T\2", s)
    m_off = EXPLICIT_OFFSET_RE.search(norm)
    if m_off:
        off_tok = m_off.group(1).upper()
        off_td = _parse_offset_str(off_tok)
        if off_td is None:
            return None, None, False
        base_str = norm[: m_off.start()].strip()
        try:
            naive = datetime.fromisoformat(base_str)
            aware = naive.replace(tzinfo=timezone(off_td))
            return aware.astimezone(timezone.utc), _format_offset(off_td), True
        except ValueError:
            return None, None, False
    # No explicit offset
    return None, None, False


def _parse_iso_field(val: str) -> Optional[str]:
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except ValueError:
        return None


def _coerce_field_value(key: str, val: str) -> Any:
    if key in INT_FIELDS:
        if re.fullmatch(r"-?\d+", val):
            return int(val)
    if key in ISO_TIME_FIELDS:
        parsed = _parse_iso_field(val)
        return parsed if parsed is not None else val
    return val


def parse_kv_body(body: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Parse key=value payload into (fields_dict, quality_info).

    Handles:
    - Quoted strings with spaces (double quotes or curly quotes)
    - Unquoted multi-word values (consumes tokens until next key= token)
    - Truncated lines: unterminated quote or trailing 'key=' empty value
    """
    fields: Dict[str, Any] = {}
    unterminated_quote = False
    trailing_empty_key: Optional[str] = None
    unquoted_multi_word_keys: List[str] = []

    n = len(body)
    i = 0
    while i < n:
        while i < n and body[i].isspace():
            i += 1
        if i >= n:
            break

        # Parse key up to '='
        eq_pos = body.find("=", i)
        if eq_pos == -1:
            # Stray trailing fragment with no '=' indicates truncation
            trailing_empty_key = body[i:].strip() or "__fragment__"
            break
        key = body[i:eq_pos].strip()
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", key):
            # Advance to next space to avoid infinite loop on malformed fragment
            sp = body.find(" ", i)
            if sp == -1:
                break
            i = sp + 1
            continue

        i = eq_pos + 1
        if i >= n:
            # Line ends right after 'key=' (e.g. EVT-00793: ... src_ip=)
            fields[key] = ""
            trailing_empty_key = key
            break

        ch = body[i]
        if ch in ('"', "“"):
            close_chars = ('"',) if ch == '"' else ("”", '"')
            i += 1
            start_v = i
            val_chars: List[str] = []
            closed = False
            while i < n:
                if body[i] in close_chars:
                    # Peek ahead: closing quote should be followed by whitespace or end-of-line
                    if i + 1 == n or body[i + 1].isspace():
                        closed = True
                        i += 1
                        break
                    val_chars.append(body[i])
                else:
                    val_chars.append(body[i])
                i += 1
            val = "".join(val_chars) if closed else body[start_v:]
            if not closed:
                unterminated_quote = True
            fields[key] = _coerce_field_value(key, val)
        else:
            # Unquoted value token
            end_v = i
            while end_v < n and not body[end_v].isspace():
                end_v += 1
            first_tok = body[i:end_v]
            i = end_v

            extra_tokens: List[str] = []
            while i < n:
                j = i
                while j < n and body[j].isspace():
                    j += 1
                if j >= n:
                    break
                k_end = j
                while k_end < n and not body[k_end].isspace():
                    k_end += 1
                next_tok = body[j:k_end]
                if KV_KEY_START_RE.match(next_tok):
                    break
                extra_tokens.append(next_tok)
                i = k_end
            if extra_tokens and i == n and key in {
                "source", "type", "event_id", "severity", "src_ip", "dst_ip", "dst", "ip", "client", "url"
            }:
                trailing_empty_key = extra_tokens[0]
                val = first_tok
            elif extra_tokens:
                unquoted_multi_word_keys.append(key)
                val = " ".join([first_tok] + extra_tokens)
            else:
                val = first_tok
            fields[key] = _coerce_field_value(key, val)

    return fields, {
        "unterminated_quote": unterminated_quote,
        "trailing_empty_key": trailing_empty_key,
        "unquoted_multi_word_keys": unquoted_multi_word_keys,
    }


def extract_header_asset_metadata(header_lines: List[str]) -> Dict[str, Any]:
    """Extract asset inventory metadata ONLY from document header lines (never incident entities)."""
    text = "\n".join(header_lines)
    assets: Dict[str, str] = {}
    dc_hosts: List[str] = []
    for m in _HEADER_HOST_IP_RE.finditer(text):
        host = m.group(1).upper()
        ip = m.group(2)
        assets[host] = ip
        if re.search(r"(?:^|-)DC(?:-|[0-9]|$)", host):
            dc_hosts.append(host)
    if not dc_hosts:
        for m in _HEADER_HOST_RE.finditer(text):
            h = m.group(1).upper()
            if re.search(r"(?:^|-)DC(?:-|[0-9]|$)", h) and h not in dc_hosts:
                dc_hosts.append(h)

    corp_domains = [m.group(1).lower() for m in _HEADER_CORP_DOMAIN_RE.finditer(text)]
    vpn_pools = [m.group(1) for m in _HEADER_VPN_POOL_RE.finditer(text)]
    internal_ranges = [m.group(1) for m in _HEADER_INTERNAL_RANGE_RE.finditer(text)]
    server_ranges = set()
    for cidr in re.findall(r"server (?:vlan|subnet|network)\s*:?\s*(\d+(?:\.\d+){3}/\d+)", text, re.I):
        try:
            server_ranges.add(str(ip_network(cidr, strict=False)))
        except ValueError:
            continue

    # Extract dataset ID if present
    ds_match = re.search(r"Dataset ID:\s*([A-Za-z0-9._-]+)", text, re.IGNORECASE)
    return {
        "dataset_id": ds_match.group(1) if ds_match else "",
        "assets": assets,
        "ip_to_host": {ip: host for host, ip in assets.items()},
        "dc_hosts": sorted(set(dc_hosts)),
        "corporate_domains": sorted(set(corp_domains)),
        "vpn_pool_cidrs": sorted(set(vpn_pools)),
        "internal_cidrs": sorted(set(internal_ranges)),
        "server_cidrs": sorted(server_ranges),
    }


def is_single_line_structured_log_text(raw_text: str) -> bool:
    """Return True when the text is a structured [ts] event_id=... log file (one event per physical line)."""
    if not raw_text:
        return False
    event_line_count = 0
    lines = raw_text.splitlines()
    for line in lines:
        s = line.strip()
        if not s:
            continue
        if STRUCTURED_EVENT_LINE_RE.match(s) and "event_id=" in s:
            # Ensure it does not contain a second event start on the same physical line (wrapped export)
            if s.count("event_id=") == 1:
                event_line_count += 1
                if event_line_count >= 5:
                    return True
    return False


def _content_hash(raw_line: str) -> str:
    normalized = " ".join((raw_line or "").strip().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def parse_structured_log_text(
    raw_text: str,
    workspace_default_tz: str = "UTC",
) -> Dict[str, Any]:
    """Parse a structured forensic log file completely (WI-01, WI-02, WI-03, WI-05).

    Returns dict with keys:
      - header_lines: list[str]
      - footer_lines: list[str]
      - header_metadata: dict (assets, dc_hosts, corporate_domains, vpn_pool_cidrs, internal_cidrs)
      - events: list[dict] (all event lines in ingestion order, including duplicates flagged)
      - distinct_event_count: int
      - total_event_lines: int
      - distinct_event_id_count: int
      - quality_findings: list[dict]
      - dominant_offsets_by_source: dict[str, str]
      - file_dominant_offset: str
      - audit_decisions: list[dict]
    """
    all_lines = raw_text.splitlines()
    event_indices = [
        idx
        for idx, line in enumerate(all_lines)
        if line.strip().startswith("[") and "event_id=" in line and STRUCTURED_EVENT_LINE_RE.match(line.strip())
    ]
    if not event_indices:
        return {
            "header_lines": all_lines,
            "footer_lines": [],
            "header_metadata": extract_header_asset_metadata(all_lines),
            "events": [],
            "distinct_event_count": 0,
            "total_event_lines": 0,
            "distinct_event_id_count": 0,
            "quality_findings": [],
            "dominant_offsets_by_source": {},
            "file_dominant_offset": "+00:00",
            "audit_decisions": [],
        }

    first_ev = event_indices[0]
    last_ev = event_indices[-1]
    header_lines = [ln for ln in all_lines[:first_ev] if ln.strip()]
    footer_lines = [ln for ln in all_lines[last_ev + 1 :] if ln.strip()]
    header_metadata = extract_header_asset_metadata(header_lines)
    header_text = "\n".join(header_lines)
    hours = re.search(r"business hours[^\n]*?(\d{2}):(\d{2})\s*[-–]\s*(\d{2}):(\d{2})", header_text, re.I)
    offset = re.search(r"UTC([+-])(\d{2}):(\d{2})", header_text, re.I)
    if hours and offset:
        h1, m1, h2, m2 = map(int, hours.groups())
        sign, h, m = offset.groups()
        header_metadata["business_hours"] = {
            "start_minute": 60 * h1 + m1, "end_minute": 60 * h2 + m2,
            "utc_offset_minutes": (60 * int(h) + int(m)) * (-1 if sign == "-" else 1),
        }

    # Pass 1: parse fields & explicit offsets, collect offset votes per source and globally
    raw_events: List[Dict[str, Any]] = []
    source_offset_votes: Dict[str, Counter] = {}
    file_offset_votes: Counter = Counter()

    for line_idx in range(first_ev, last_ev + 1):
        line_no = line_idx + 1
        raw_line = all_lines[line_idx]
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("-- log rotated "):
            continue

        m = STRUCTURED_EVENT_LINE_RE.match(stripped)
        if not m:
            # Unexpected non-event line inside event block (treat as truncated/malformed event line)
            raw_events.append(
                {
                    "line_no": line_no,
                    "raw_line": raw_line,
                    "content_hash": _content_hash(raw_line),
                    "ts_raw": "",
                    "ts_utc": None,
                    "ts_offset_raw": None,
                    "ts_has_offset": False,
                    "ts_assumed_tz": False,
                    "ts_tz_reason": "",
                    "ts_tz_confidence": "NONE",
                    "event_id": "",
                    "source": "",
                    "type": "",
                    "severity": "",
                    "message": "",
                    "fields": {},
                    "aliases": {},
                    "quality_flags": ["TRUNCATED_RECORD"],
                    "parse_issues": {"malformed_line": True},
                    "is_duplicate": False,
                    "duplicate_of_line": None,
                    "collision_with_lines": [],
                }
            )
            continue

        ts_raw = m.group(1).strip()
        body = m.group(2)
        fields, qinfo = parse_kv_body(body)
        dt_utc, off_label, has_offset = _parse_iso_ts_raw(ts_raw)

        event_id = str(fields.get("event_id") or "")
        source = str(fields.get("source") or "")
        ev_type = str(fields.get("type") or "")
        severity = str(fields.get("severity") or "")
        message = str(fields.get("message") or "")

        if has_offset and off_label:
            if source:
                source_offset_votes.setdefault(source, Counter())[off_label] += 1
            file_offset_votes[off_label] += 1

        aliases = normalize_aliases(fields)

        flags: List[str] = []
        is_truncated = (
            qinfo["unterminated_quote"]
            or qinfo["trailing_empty_key"] is not None
            or not event_id
            or not source
            or not ev_type
        )
        if is_truncated:
            flags.append("TRUNCATED_RECORD")
        if "severity" not in fields or not severity:
            flags.append("MISSING_FIELD")
        if qinfo["unquoted_multi_word_keys"]:
            flags.append("UNQUOTED_VALUE")
        if not has_offset:
            flags.append("OFFSET_MISSING")

        raw_events.append(
            {
                "line_no": line_no,
                "raw_line": raw_line,
                "content_hash": _content_hash(raw_line),
                "ts_raw": ts_raw,
                "ts_utc": dt_utc,
                "ts_offset_raw": off_label,
                "ts_has_offset": has_offset,
                "ts_assumed_tz": False,
                "ts_tz_reason": "",
                "ts_tz_confidence": "EXPLICIT" if has_offset else "NONE",
                "event_id": event_id,
                "source": source,
                "type": ev_type,
                "severity": severity,
                "message": message,
                "fields": fields,
                "aliases": aliases,
                "quality_flags": flags,
                "parse_issues": qinfo,
                "is_duplicate": False,
                "duplicate_of_line": None,
                "collision_with_lines": [],
            }
        )

    # Pass 2: compute dominant offsets per source and whole file, resolve offset-less timestamps (WI-03)
    dominant_offsets_by_source: Dict[str, str] = {
        src: cnt.most_common(1)[0][0]
        for src, cnt in source_offset_votes.items()
        if cnt
    }
    file_dominant_offset = (
        file_offset_votes.most_common(1)[0][0] if file_offset_votes else "+00:00"
    )
    audit_decisions: List[Dict[str, Any]] = []

    from app.services.timestamp_utils import resolve_offsetless_timestamp

    groups = defaultdict(list)
    for row in raw_events:
        fields = row["fields"]
        subtype = next((str(fields[k]) for k in ("op", "action", "subtype") if fields.get(k)), "")
        groups[row["source"], row["type"], subtype].append(row)
    for (_, _, subtype), rows in groups.items():
        counts = Counter(key for row in rows for key in row["fields"])
        expected = {k for k, n in counts.items() if (len(rows) >= 20 and n >= .95 * len(rows) if subtype else len(rows) >= 200 and n >= .995 * len(rows))} - {"severity"}
        for row in rows:
            fields = row["fields"]
            reasons = []
            missing = expected - fields.keys()
            # Legacy basic authentication has no device assertion.
            if fields.get("protocol") == "IMAP" and fields.get("mfa") == "not_applicable":
                missing.discard("device")
            for key in fields.keys() & {"src_ip", "dst_ip", "client", "ip", "dst", "assigned_ip", "url", "created_si", "created_fn"}:
                value = str(fields[key])
                try:
                    if key == "url":
                        url = urlsplit(value)
                        if not url.scheme or not url.hostname:
                            raise ValueError
                    elif key.startswith("created_"):
                        datetime.fromisoformat(value)
                    elif not (re.search("[a-zA-Z]", value) and all(
                            re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", part)
                            for part in value.rstrip(".").split("."))):
                        ip_address(value)
                except ValueError:
                    reasons.append(f"invalid {key}: {value}")
            if reasons:
                row["parse_issues"]["truncation"] = sorted(reasons)
                if "TRUNCATED_RECORD" not in row["quality_flags"]:
                    row["quality_flags"].append("TRUNCATED_RECORD")
            if missing and "TRUNCATED_RECORD" not in row["quality_flags"]:
                row["quality_flags"].append("QUALITY_SUSPECT")
                row["parse_issues"]["missing_keys"] = sorted(missing)

    for ev in raw_events:
        if ev["ts_raw"] and not ev["ts_has_offset"] and ev["ts_utc"] is None:
            src_dom = dominant_offsets_by_source.get(ev["source"])
            dt_utc, tz_label, reason, confidence = resolve_offsetless_timestamp(
                ev["ts_raw"],
                source_name=ev["source"] or "UNKNOWN",
                source_dominant_offset=src_dom,
                file_dominant_offset=file_dominant_offset if file_offset_votes else None,
                workspace_default_tz=workspace_default_tz,
            )
            ev["ts_utc"] = dt_utc
            ev["ts_offset_raw"] = tz_label
            ev["ts_assumed_tz"] = True
            ev["ts_tz_reason"] = reason
            ev["ts_tz_confidence"] = confidence
            audit_decisions.append(
                {
                    "action": "ASSUMED_TZ",
                    "event_id": ev["event_id"],
                    "line_no": ev["line_no"],
                    "raw_ts": ev["ts_raw"],
                    "normalized_utc": dt_utc.isoformat() if dt_utc else None,
                    "reason": reason,
                    "confidence": confidence,
                }
            )

    # Pass 3: Data-quality detection & deduplication (WI-02)
    seen_by_event_id: Dict[str, List[Dict[str, Any]]] = {}
    quality_findings: List[Dict[str, Any]] = []
    source_sizes = Counter(ev["source"] for ev in raw_events if ev["source"])
    missing_severity = Counter(ev["source"] for ev in raw_events if "MISSING_FIELD" in ev["quality_flags"])
    schema_sources = {source for source, size in source_sizes.items() if missing_severity[source] / size >= .95}
    for source in sorted(schema_sources):
        size = source_sizes[source]
        missing = missing_severity[source]
        quality_findings.append({
            "event_id": "", "kind": "SCHEMA_NOTE", "severity": "INFO", "source": source,
            "type": "", "line_no": None,
            "description": f"severity absent in {missing / size:.1%} of {size:,} records. Treated as a schema property.",
        })
    timestamps = sorted(ev["ts_utc"] for ev in raw_events if ev["ts_utc"] is not None)
    window_start = timestamps[len(timestamps) // 2] if timestamps else None
    window_end = window_start
    dates = re.search(r"(\d{4}-\d{2}-\d{2})\s*(?:\.\.|to)\s*(\d{4}-\d{2}-\d{2})", "\n".join(header_lines))
    if dates and window_start:
        try:
            window_start, window_end = (
                datetime.fromisoformat(value).replace(tzinfo=window_start.tzinfo) for value in dates.groups()
            )
            window_end += timedelta(days=1)
        except ValueError:
            pass

    collision_reported_ids: set[str] = set()

    for ev in raw_events:
        eid = ev["event_id"]
        h = ev["content_hash"]
        if eid:
            prev_list = seen_by_event_id.get(eid)
            if prev_list:
                exact_match = next((p for p in prev_list if p["content_hash"] == h), None)
                if exact_match is not None:
                    ev["is_duplicate"] = True
                    ev["duplicate_of_line"] = exact_match["line_no"]
                    if "DUPLICATE" not in ev["quality_flags"]:
                        ev["quality_flags"].append("DUPLICATE")
                    quality_findings.append(
                        {
                            "event_id": eid,
                            "kind": "DUPLICATE",
                            "severity": "LOW",
                            "line_no": ev["line_no"],
                            "duplicate_of_line": exact_match["line_no"],
                            "source": ev["source"],
                            "type": ev["type"],
                            "description": (
                                f"Exact duplicate (retransmission) of {eid} from line {exact_match['line_no']} "
                                f"repeated on line {ev['line_no']}; excluded from counts and timeline totals."
                            ),
                        }
                    )
                    audit_decisions.append(
                        {
                            "action": "DEDUPE",
                            "event_id": eid,
                            "line_no": ev["line_no"],
                            "duplicate_of_line": exact_match["line_no"],
                        }
                    )
                    continue
                else:
                    # Same event_id, different content hash -> ID_COLLISION (keep both records!)
                    for p in prev_list:
                        p["collision_with_lines"].append(ev["line_no"])
                        if "ID_COLLISION" not in p["quality_flags"]:
                            p["quality_flags"].append("ID_COLLISION")
                    ev["collision_with_lines"].extend(p["line_no"] for p in prev_list)
                    ev["quality_flags"].append("ID_COLLISION")
                    if eid not in collision_reported_ids:
                        collision_reported_ids.add(eid)
                        lines_str = ", ".join(str(x) for x in ([prev_list[0]["line_no"], ev["line_no"]]))
                        quality_findings.append(
                            {
                                "event_id": eid,
                                "kind": "ID_COLLISION",
                                "severity": "MEDIUM",
                                "line_no": prev_list[0]["line_no"],
                                "collision_lines": [prev_list[0]["line_no"], ev["line_no"]],
                                "source": prev_list[0]["source"],
                                "type": prev_list[0]["type"],
                                "description": (
                                    f"Event ID collision: {eid} appears on lines {lines_str} with different payloads "
                                    f"({prev_list[0]['source']}/{prev_list[0]['type']} vs {ev['source']}/{ev['type']}). "
                                    "Both records retained; match events by (event_id, source, type)."
                                ),
                            }
                        )
            seen_by_event_id.setdefault(eid, []).append(ev)

        # Record per-line structural/field quality defects (skip duplicates already skipped above)
        if "TRUNCATED_RECORD" in ev["quality_flags"]:
            reasons = ev["parse_issues"].get("truncation", [])
            if ev["parse_issues"].get("unterminated_quote"):
                reasons.append("unterminated quote")
            if ev["parse_issues"].get("trailing_empty_key"):
                reasons.append(f"ends inside token '{ev['parse_issues']['trailing_empty_key']}'")
            if not ev["source"]:
                reasons.append("missing source")
            if not ev["type"]:
                reasons.append("missing type")
            if not ev["event_id"]:
                reasons.append("missing event_id")
            if ev["parse_issues"].get("malformed_line"):
                reasons.append("malformed line")
            quality_findings.append(
                {
                    "event_id": eid or f"LINE-{ev['line_no']}",
                    "kind": "TRUNCATED_RECORD",
                    "severity": "MEDIUM",
                    "line_no": ev["line_no"],
                    "source": ev["source"],
                    "type": ev["type"],
                    "description": f"Truncated log line at line {ev['line_no']} ({'; '.join(reasons) or 'incomplete record'}).",
                }
            )
        if ev["source"] in schema_sources and "MISSING_FIELD" in ev["quality_flags"]:
            ev["quality_flags"].remove("MISSING_FIELD")
        if "MISSING_FIELD" in ev["quality_flags"]:
            quality_findings.append(
                {
                    "event_id": eid,
                    "kind": "MISSING_FIELD",
                    "severity": "LOW",
                    "line_no": ev["line_no"],
                    "source": ev["source"],
                    "type": ev["type"],
                    "description": f"Missing mandatory 'severity' field on {eid} (line {ev['line_no']}).",
                }
            )
        if "UNQUOTED_VALUE" in ev["quality_flags"]:
            quality_findings.append(
                {
                    "event_id": eid,
                    "kind": "UNQUOTED_VALUE",
                    "severity": "LOW",
                    "line_no": ev["line_no"],
                    "source": ev["source"],
                    "type": ev["type"],
                    "description": "Unquoted multi-word value recovered for "
                    + ", ".join(ev["parse_issues"]["unquoted_multi_word_keys"]) + ".",
                }
            )
        timestamp = ev["ts_utc"]
        if timestamp and window_start and (
            timestamp < window_start - timedelta(days=30) or timestamp > window_end + timedelta(days=30)
        ):
            ev["quality_flags"].append("IMPLAUSIBLE_TIMESTAMP")
        for kind, detail in (
            ("QUALITY_SUSPECT", "Missing learned keys: " + ", ".join(ev["parse_issues"].get("missing_keys", []))),
            ("IMPLAUSIBLE_TIMESTAMP", f"Timestamp {ev['ts_raw']} is outside the case window."),
        ):
            if kind in ev["quality_flags"]:
                quality_findings.append({
                    "event_id": eid, "kind": kind, "severity": "LOW", "line_no": ev["line_no"],
                    "source": ev["source"], "type": ev["type"], "description": detail,
                })
        if "OFFSET_MISSING" in ev["quality_flags"]:
            quality_findings.append(
                {
                    "event_id": eid,
                    "kind": "OFFSET_MISSING",
                    "severity": "LOW",
                    "line_no": ev["line_no"],
                    "source": ev["source"],
                    "type": ev["type"],
                    "description": (
                        f"Timestamp '{ev['ts_raw']}' on {eid} (line {ev['line_no']}) omits UTC offset; "
                        f"normalized to {ev['ts_utc'].isoformat() if ev['ts_utc'] else 'N/A'} using {ev['ts_tz_reason']}."
                    ),
                }
            )

    distinct_records = [e for e in raw_events if not e["is_duplicate"]]
    distinct_event_ids = {e["event_id"] for e in distinct_records if e["event_id"]}

    return {
        "header_lines": header_lines,
        "footer_lines": footer_lines,
        "header_metadata": header_metadata,
        "events": raw_events,
        "distinct_event_count": len(distinct_records),
        "total_event_lines": len(raw_events),
        "distinct_event_id_count": len(distinct_event_ids),
        "duplicate_count": len(raw_events) - len(distinct_records),
        "quality_findings": quality_findings,
        "dominant_offsets_by_source": dominant_offsets_by_source,
        "file_dominant_offset": file_dominant_offset,
        "audit_decisions": audit_decisions,
    }
