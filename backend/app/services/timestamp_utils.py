"""Timestamp extraction, preservation, and timezone normalization helpers."""

import re
from datetime import datetime, timezone
from typing import Optional, Tuple
from dateutil import parser as dateutil_parser
from dateutil.tz import tzoffset, tzutc


TZ_INFOS = {
    "IST": tzoffset("IST", 5 * 3600 + 30 * 60),
    "UTC": tzutc(),
    "GMT": tzutc(),
    "Z": tzutc(),
    "EST": tzoffset("EST", -5 * 3600),
    "EDT": tzoffset("EDT", -4 * 3600),
    "PST": tzoffset("PST", -8 * 3600),
    "PDT": tzoffset("PDT", -7 * 3600),
    "CET": tzoffset("CET", 1 * 3600),
    "SGT": tzoffset("SGT", 8 * 3600),
}

# Patterns ordered from most specific (date + time) to least specific
DATETIME_PATTERNS = [
    # ISO 8601: 2026-03-14T10:30:00+05:30 or 2026-03-14 10:30:00 IST
    re.compile(
        r"\b(\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:\s*(?:Z|[+-]\d{2}:?\d{2}|IST|UTC|GMT|EST|PST))?)\b",
        re.IGNORECASE,
    ),
    # RFC 2822 email Date: Sat, 14 Mar 2026 10:30:00 +0530
    re.compile(
        r"\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),?\s+\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}\s+\d{2}:\d{2}(?::\d{2})?(?:\s*(?:[+-]\d{4}|IST|UTC|GMT))?\b",
        re.IGNORECASE,
    ),
    # DD/MM/YYYY HH:MM(:SS) TZ or DD MMM YYYY HH:MM(:SS) TZ
    re.compile(
        r"\b(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:AM|PM|IST|UTC|GMT|[+-]\d{2}:?\d{2}))?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{4}\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:AM|PM|IST|UTC|GMT))?)\b",
        re.IGNORECASE,
    ),
]

TIME_ONLY_PATTERN = re.compile(
    r"\b(\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM)?\s*(?:IST|UTC|GMT|EST|PST|[+-]\d{2}:?\d{2})?)\b",
    re.IGNORECASE,
)

DATE_ONLY_PATTERN = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})\b",
    re.IGNORECASE,
)


def parse_timestamp_to_utc(raw_ts: Optional[str], default_tz_name: str = "IST") -> Tuple[Optional[datetime], str]:
    """Parse a raw timestamp string into a timezone-aware UTC datetime and detected timezone label.

    Never raises; returns (None, 'UNKNOWN') when unparseable.
    """
    if not raw_ts or not str(raw_ts).strip():
        return None, "UNKNOWN"

    text = str(raw_ts).strip()
    if text.upper() in {"MISSING", "N/A", "NA", "NONE", "NULL", "UNKNOWN", "-"}:
        return None, "UNKNOWN"

    detected_tz = "UNKNOWN"
    upper = text.upper()
    for tz_code in ("IST", "UTC", "GMT", "EST", "EDT", "PST", "PDT", "CET", "SGT"):
        if re.search(rf"\b{tz_code}\b", upper):
            detected_tz = tz_code
            break

    if detected_tz == "UNKNOWN":
        if "+05:30" in text or "+0530" in text:
            detected_tz = "IST (+05:30)"
        elif text.endswith("Z") or "+00:00" in text or "+0000" in text:
            detected_tz = "UTC"
        else:
            offset_match = re.search(r"([+-]\d{2}:?\d{2})\b", text)
            if offset_match:
                detected_tz = f"UTC{offset_match.group(1)}"

    try:
        dt = dateutil_parser.parse(text, tzinfos=TZ_INFOS, fuzzy=True)
        if dt.tzinfo is None:
            tz_obj = TZ_INFOS.get(default_tz_name.upper(), TZ_INFOS["IST"])
            dt = dt.replace(tzinfo=tz_obj)
            if detected_tz == "UNKNOWN":
                detected_tz = f"{default_tz_name} (assumed)"
        dt_utc = dt.astimezone(timezone.utc)
        return dt_utc, detected_tz
    except (ValueError, OverflowError, TypeError):
        return None, detected_tz


def extract_timestamp_from_text(text: str, default_tz_name: str = "IST") -> Tuple[Optional[str], Optional[datetime], str]:
    """Find the most informative timestamp in a text snippet and normalize it."""
    if not text:
        return None, None, "UNKNOWN"

    for pat in DATETIME_PATTERNS:
        m = pat.search(text)
        if m:
            raw = m.group(0).strip()
            dt_utc, tz_label = parse_timestamp_to_utc(raw, default_tz_name=default_tz_name)
            if dt_utc is not None:
                return raw, dt_utc, tz_label

    # Fallback: check for explicit time with timezone (e.g., "10:30 IST")
    m_time = TIME_ONLY_PATTERN.search(text)
    if m_time:
        raw_time = m_time.group(0).strip()
        # Only accept time-only if it actually has AM/PM or a TZ indicator to avoid matching random numbers like 25:00
        if any(tok in raw_time.upper() for tok in ("IST", "UTC", "GMT", "AM", "PM", "+", "-")):
            # Look for a date elsewhere in the text to combine
            m_date = DATE_ONLY_PATTERN.search(text)
            if m_date:
                combined = f"{m_date.group(0)} {raw_time}"
                dt_utc, tz_label = parse_timestamp_to_utc(combined, default_tz_name=default_tz_name)
                if dt_utc is not None:
                    return combined, dt_utc, tz_label
            return raw_time, None, _detect_tz_label(raw_time)

    return None, None, "UNKNOWN"


def _detect_tz_label(text: str) -> str:
    upper = text.upper()
    for tz_code in ("IST", "UTC", "GMT", "EST", "PST"):
        if tz_code in upper:
            return tz_code
    return "UNKNOWN"
