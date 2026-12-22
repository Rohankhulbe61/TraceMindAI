"""Timestamp extraction, preservation, and timezone normalization helpers."""

import re
from datetime import datetime, timedelta, timezone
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
    "ASIA/KOLKATA": tzoffset("IST", 5 * 3600 + 30 * 60),
}


def _offset_str_to_tz(offset_str: str) -> Optional[Tuple[timezone, str]]:
    s = (offset_str or "").strip().upper()
    if s in {"Z", "UTC", "GMT", "+00:00", "+0000"}:
        return timezone.utc, "+00:00"
    m = re.fullmatch(r"([+-])(\d{2}):?(\d{2})", s)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hh, mm = int(m.group(2)), int(m.group(3))
        td_off = sign * timedelta(hours=hh, minutes=mm)
        return timezone(td_off), f"{m.group(1)}{hh:02d}:{mm:02d}"
    if s in TZ_INFOS:
        tz_obj = TZ_INFOS[s]
        utcoff = tz_obj.utcoffset(datetime(2026, 1, 1)) or timedelta(0)
        total = int(utcoff.total_seconds())
        sign = "+" if total >= 0 else "-"
        hh = abs(total) // 3600
        mm = (abs(total) % 3600) // 60
        return timezone(utcoff), f"{sign}{hh:02d}:{mm:02d}"
    return None


def resolve_offsetless_timestamp(
    raw_ts: str,
    *,
    source_name: str = "UNKNOWN",
    source_dominant_offset: Optional[str] = None,
    file_dominant_offset: Optional[str] = None,
    workspace_default_tz: str = "UTC",
) -> Tuple[Optional[datetime], str, str, str]:
    """Resolve an offset-less timestamp deterministically (never using OS locale).

    Precedence:
      1. dominant explicit offset of the same source in this evidence file
      2. dominant explicit offset of the whole evidence file
      3. workspace default timezone (defaults to UTC)

    Returns (dt_utc, offset_label, reason, confidence).
    """
    if not raw_ts or not str(raw_ts).strip():
        return None, "UNKNOWN", "empty timestamp", "NONE"
    norm = re.sub(r"^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})", r"\1T\2", str(raw_ts).strip())
    try:
        naive = datetime.fromisoformat(norm)
    except ValueError:
        try:
            naive = dateutil_parser.parse(str(raw_ts).strip(), fuzzy=False).replace(tzinfo=None)
        except (ValueError, OverflowError, TypeError):
            return None, "UNKNOWN", "unparseable timestamp", "NONE"

    if source_dominant_offset:
        parsed = _offset_str_to_tz(source_dominant_offset)
        if parsed is not None:
            tz_obj, label = parsed
            dt_utc = naive.replace(tzinfo=tz_obj).astimezone(timezone.utc)
            return dt_utc, f"ASSUMED_TZ ({label})", f"source {source_name} dominant offset {label}", "HIGH"

    if file_dominant_offset:
        parsed = _offset_str_to_tz(file_dominant_offset)
        if parsed is not None:
            tz_obj, label = parsed
            dt_utc = naive.replace(tzinfo=tz_obj).astimezone(timezone.utc)
            return dt_utc, f"ASSUMED_TZ ({label})", f"file dominant offset {label}", "MEDIUM"

    parsed = _offset_str_to_tz(workspace_default_tz) or (timezone.utc, "+00:00")
    tz_obj, label = parsed
    dt_utc = naive.replace(tzinfo=tz_obj).astimezone(timezone.utc)
    return dt_utc, f"ASSUMED_TZ ({label})", f"workspace default {workspace_default_tz} ({label})", "LOW"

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
        r"\b(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4},?\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:AM|PM|IST|UTC|GMT|[+-]\d{2}:?\d{2}))?)\b",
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

CONTEXTUAL_TIME_PATTERN = re.compile(
    r"\b(?:at(?:\s+approximately)?|@|around|recorded\s+at|received\s+at|accessed\s+at)\s+((?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?:\s*(?:AM|PM))?(?:\s*(?:IST|UTC|GMT|EST|PST|[+-]\d{2}:?\d{2}))?)\b",
    re.IGNORECASE,
)

DATE_ONLY_PATTERN = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}\s+(?:Jan|January|Feb|February|Mar|March|Apr|April|May|Jun|June|Jul|July|Aug|August|Sep|Sept|September|Oct|October|Nov|November|Dec|December)\s+\d{4})\b",
    re.IGNORECASE,
)

DOC_DATE_HEADER_RE = re.compile(
    r"^(?:incident\s+date|date|report\s+date|statement\s+date)\s*:\s*(.+)$",
    re.IGNORECASE,
)


def extract_document_date_hint(text: str) -> Optional[str]:
    """Extract an unambiguous YYYY-MM-DD document date from header metadata lines."""
    if not text:
        return None
    for line in text.splitlines()[:20]:
        stripped = line.strip()
        m_hdr = DOC_DATE_HEADER_RE.match(stripped)
        if m_hdr:
            m_date = DATE_ONLY_PATTERN.search(m_hdr.group(1))
            if m_date:
                try:
                    dt = dateutil_parser.parse(m_date.group(1), fuzzy=False)
                    return dt.strftime("%Y-%m-%d")
                except (ValueError, OverflowError, TypeError):
                    pass
    return None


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

    # Slash-separated dates in displayed records use day/month/year when the
    # first component cannot be a month. Preserve ISO and unambiguous US dates.
    slash_date = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})(?=\s|$)", text)
    if slash_date and int(slash_date.group(1)) > 12:
        day, month, year = map(int, slash_date.groups())
        text = f"{year:04d}-{month:02d}-{day:02d}" + text[slash_date.end():]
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


def extract_timestamp_from_text(
    text: str,
    default_tz_name: str = "IST",
    document_date_hint: Optional[str] = None,
) -> Tuple[Optional[str], Optional[datetime], str]:
    """Find the most informative timestamp in a text snippet and normalize it.

    Only uses `document_date_hint` when the text itself already contains an explicit
    clock time (e.g., '09:14 AM' or 'at 09:21'); never invents timestamps when omitted.
    """
    if not text:
        return None, None, "UNKNOWN"

    for pat in DATETIME_PATTERNS:
        m = pat.search(text)
        if m:
            raw = m.group(0).strip()
            dt_utc, tz_label = parse_timestamp_to_utc(raw, default_tz_name=default_tz_name)
            if dt_utc is not None:
                return raw, dt_utc, tz_label

    # Fallback 1: explicit time with AM/PM or TZ indicator
    m_time = TIME_ONLY_PATTERN.search(text)
    raw_time = None
    if m_time:
        cand = m_time.group(0).strip()
        if any(tok in cand.upper() for tok in ("IST", "UTC", "GMT", "AM", "PM", "+", "-")):
            raw_time = cand

    # Fallback 2: explicit 24h clock time anchored by a temporal preposition ("at 09:21")
    if not raw_time:
        m_ctx = CONTEXTUAL_TIME_PATTERN.search(text)
        if m_ctx:
            raw_time = m_ctx.group(1).strip()

    if raw_time:
        m_date = DATE_ONLY_PATTERN.search(text)
        date_str = m_date.group(0) if m_date else document_date_hint
        if date_str:
            combined = f"{date_str} {raw_time}"
            dt_utc, tz_label = parse_timestamp_to_utc(combined, default_tz_name=default_tz_name)
            if dt_utc is not None:
                if not m_date and document_date_hint and "(assumed)" in tz_label:
                    tz_label = f"{default_tz_name} (doc date; assumed)"
                return raw_time if not m_date else combined, dt_utc, tz_label
        return raw_time, None, _detect_tz_label(raw_time)

    return None, None, "UNKNOWN"


def _detect_tz_label(text: str) -> str:
    upper = text.upper()
    for tz_code in ("IST", "UTC", "GMT", "EST", "PST"):
        if tz_code in upper:
            return tz_code
    return "UNKNOWN"
