"""Multi-format evidence extraction service operating strictly on working copies."""

import csv
import email
from email import policy
from email.parser import BytesParser
import html
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pymupdf as fitz
from docx import Document

from app.services.timestamp_utils import (
    DATETIME_PATTERNS,
    extract_document_date_hint,
    extract_timestamp_from_text,
    parse_timestamp_to_utc,
)
from app.services.performance import profile
from app.utils.security import sanitize_text


HTML_TAG_RE = re.compile(r"<[^>]+>")
TIMESTAMP_COLUMN_HINTS = ("timestamp", "time", "date", "created_at", "event_time", "logged_at", "datetime")


def _strip_html(raw_html: str) -> str:
    text = HTML_TAG_RE.sub(" ", raw_html)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


@profile("evidence_preprocessing")
def extract_evidence_content(working_path: Path, file_format: str) -> Tuple[str, Dict[str, Any], List[Dict[str, Any]]]:
    """Extract full text, metadata, and granular source-referenced records from a working copy.

    Returns (full_text, metadata_dict, records_list).
    """
    fmt = file_format.upper()
    if fmt == "PDF":
        return _extract_pdf(working_path)
    if fmt == "EML":
        return _extract_eml(working_path)
    if fmt == "TXT":
        return _extract_txt(working_path)
    if fmt == "CSV":
        return _extract_csv(working_path)
    if fmt == "DOCX":
        return _extract_docx(working_path)
    raise ValueError(f"Unsupported file format for extraction: {file_format}")


def _extract_pdf(path: Path) -> Tuple[str, Dict[str, Any], List[Dict[str, Any]]]:
    records: List[Dict[str, Any]] = []
    full_pages: List[str] = []
    metadata: Dict[str, Any] = {}

    with fitz.open(str(path)) as doc:
        raw_meta = doc.metadata or {}
        metadata = {
            "page_count": len(doc),
            "title": raw_meta.get("title") or "",
            "author": raw_meta.get("author") or "",
            "creator": raw_meta.get("creator") or "",
            "producer": raw_meta.get("producer") or "",
            "creation_date": raw_meta.get("creationDate") or "",
            "mod_date": raw_meta.get("modDate") or "",
        }
        rec_idx = 0
        for page_num, page in enumerate(doc, start=1):
            page_text = sanitize_text(page.get_text("text") or "", max_length=100000).strip()
            if not page_text:
                continue
            full_pages.append(f"--- Page {page_num} ---\n{page_text}")
            # Split into logical paragraphs/lines for granular correlation
            paragraphs = [p.strip() for p in re.split(r"\n{2,}", page_text) if p.strip()]
            if len(paragraphs) <= 1:
                # Try line grouping if single block
                lines = [ln.strip() for ln in page_text.splitlines() if ln.strip()]
                paragraphs = lines if len(lines) <= 25 else _group_lines(lines, group_size=3)

            for para in paragraphs:
                raw_ts, dt_utc, tz_label = extract_timestamp_from_text(para)
                records.append(
                    {
                        "record_index": rec_idx,
                        "page_or_row": f"Page {page_num}",
                        "timestamp_raw": raw_ts,
                        "timestamp_normalized": dt_utc,
                        "timezone_detected": tz_label,
                        "content": para,
                        "structured_json": {"page": page_num},
                    }
                )
                rec_idx += 1

    return "\n\n".join(full_pages), metadata, records


def _extract_eml(path: Path) -> Tuple[str, Dict[str, Any], List[Dict[str, Any]]]:
    raw_bytes = path.read_bytes()
    msg = BytesParser(policy=policy.default).parsebytes(raw_bytes)
    leading_ws_corrected = False
    if not any(msg.get(h) for h in ("From", "To", "Subject", "Date")):
        stripped_bytes = raw_bytes.lstrip(b"\r\n\t ")
        if re.match(
            rb"^(?:From|To|Date|Subject|Received|MIME-Version|Message-ID|Content-Type):",
            stripped_bytes,
            re.IGNORECASE,
        ):
            msg = BytesParser(policy=policy.default).parsebytes(stripped_bytes)
            leading_ws_corrected = True

    from_addr = str(msg.get("From", "") or "")
    to_addr = str(msg.get("To", "") or "")
    cc_addr = str(msg.get("Cc", "") or "")
    subject = str(msg.get("Subject", "") or "")
    date_hdr = str(msg.get("Date", "") or "")
    message_id = str(msg.get("Message-ID", "") or "")
    received_headers = [str(h) for h in msg.get_all("Received", [])]
    x_orig_ip = str(msg.get("X-Originating-IP", "") or "")
    auth_results = str(msg.get("Authentication-Results", "") or "")

    dt_utc, tz_label = parse_timestamp_to_utc(date_hdr)

    missing_transport_headers = []
    if not message_id:
        missing_transport_headers.append("Message-ID")
    if not received_headers:
        missing_transport_headers.append("Received")
    if not x_orig_ip:
        missing_transport_headers.append("X-Originating-IP")
    if not auth_results:
        missing_transport_headers.append("Authentication-Results")

    metadata = {
        "from": from_addr,
        "to": to_addr,
        "cc": cc_addr,
        "subject": subject,
        "date": date_hdr,
        "message_id": message_id,
        "x_originating_ip": x_orig_ip,
        "authentication_results": auth_results,
        "received_count": len(received_headers),
        "received_headers": received_headers[:5],
        "missing_transport_headers": missing_transport_headers,
        "leading_whitespace_corrected": leading_ws_corrected,
    }

    body_parts: List[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition") or "")
            if "attachment" in disp.lower():
                continue
            if ctype == "text/plain":
                payload = part.get_content()
                if isinstance(payload, bytes):
                    payload = payload.decode("utf-8", errors="replace")
                body_parts.append(str(payload))
            elif ctype == "text/html" and not body_parts:
                payload = part.get_content()
                if isinstance(payload, bytes):
                    payload = payload.decode("utf-8", errors="replace")
                body_parts.append(_strip_html(str(payload)))
    else:
        payload = msg.get_content()
        if isinstance(payload, bytes):
            payload = payload.decode("utf-8", errors="replace")
        if msg.get_content_type() == "text/html":
            body_parts.append(_strip_html(str(payload)))
        else:
            body_parts.append(str(payload))

    body_text = sanitize_text("\n".join(body_parts), max_length=100000).strip()
    header_summary = (
        f"Email From: {from_addr} | To: {to_addr} | Subject: {subject} | Date: {date_hdr}"
        + (f" | X-Originating-IP: {x_orig_ip}" if x_orig_ip else "")
    )

    records: List[Dict[str, Any]] = [
        {
            "record_index": 0,
            "page_or_row": "Email Header",
            "timestamp_raw": date_hdr or None,
            "timestamp_normalized": dt_utc,
            "timezone_detected": tz_label,
            "content": header_summary,
            "structured_json": {
                "kind": "email_header",
                "from": from_addr,
                "to": to_addr,
                "subject": subject,
                "date": date_hdr,
                "message_id": message_id,
                "x_originating_ip": x_orig_ip,
                "received_count": len(received_headers),
                "missing_transport_headers": missing_transport_headers,
            },
        }
    ]

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", body_text) if p.strip()]
    if not paragraphs and body_text:
        paragraphs = [body_text]

    doc_date_hint = dt_utc.strftime("%Y-%m-%d") if dt_utc else None
    for idx, para in enumerate(paragraphs, start=1):
        clean_para = " ".join(ln.strip() for ln in para.splitlines() if ln.strip())
        p_raw_ts, p_dt_utc, p_tz = extract_timestamp_from_text(clean_para, document_date_hint=doc_date_hint)
        # Keep p_raw_ts None if the body paragraph carries no distinct timestamp of its own;
        # inherit dt_utc strictly for correlation proximity while avoiding duplicate timeline events.
        records.append(
            {
                "record_index": idx,
                "page_or_row": f"Body Paragraph {idx}",
                "timestamp_raw": p_raw_ts,
                "timestamp_normalized": p_dt_utc or dt_utc,
                "timezone_detected": p_tz if p_raw_ts else tz_label,
                "content": clean_para,
                "structured_json": {
                    "kind": "email_body",
                    "from": from_addr,
                    "to": to_addr,
                    "subject": subject,
                    "inherited_email_date": not bool(p_raw_ts) and bool(dt_utc),
                },
            }
        )

    full_text = f"{header_summary}\n\n{body_text}"
    return full_text, metadata, records


_STATIC_HEADER_KEY_RE = re.compile(
    r"^(statement\s+id|incident\s+reference|reference|reported\s+by|affected\s+employee|incident\s+date|date|report\s+date|summary|it\s+records\s+indicate|investigation\s+status|regards)\s*:",
    re.IGNORECASE,
)


def _is_standalone_timestamp_line(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    for pat in DATETIME_PATTERNS:
        m = pat.fullmatch(s)
        if m:
            return True
    return False


def _starts_discrete_line(line: str) -> bool:
    s = line.strip()
    if s.startswith(("- ", "* ", "[")):
        return True
    for pat in DATETIME_PATTERNS:
        if pat.match(s):
            return True
    if _STATIC_HEADER_KEY_RE.match(s):
        return True
    return False


# Some log exporters wrap fields across lines and start the next event mid-line.
_EVENT_START = re.compile(
    r"\[\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\]\s+event_id=([^\s]+)"
)
_DATASET_SECTION_RE = re.compile(
    r"^(?:TRACEMIND\s+AI\s+—|INVESTIGATION\s+SCENARIO\b|ENTITY\s+REFERENCE\b|EVENT\s+RECORDS\b|ANALYST\s+NOTES\b|END\s+OF\s+SYNTHETIC\s+DATASET\b)",
    re.IGNORECASE,
)


def _event_blocks(paragraph, first_line):
    markers = list(_EVENT_START.finditer(paragraph))
    line = first_line
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(paragraph)
        span = paragraph[marker.start():end]
        yield line, line + span.rstrip().count("\n"), span.rstrip(), False
        line += span.count("\n")


def _extract_txt(path: Path) -> Tuple[str, Dict[str, Any], List[Dict[str, Any]]]:
    raw_text = path.read_text(encoding="utf-8", errors="replace")
    cleaned = sanitize_text(raw_text, max_length=len(raw_text))

    # Structured single-line [ts] event_id=... forensic log fast path (WI-01/02/03/05).
    # Keeps headers/footers as metadata ONLY (excluded from EvidenceRecord rows, NER, ECVE, EvidenceX).
    from app.services.structured_log_config import load_structured_log_config
    from app.services.structured_log_parser import (
        is_single_line_structured_log_text,
        parse_structured_log_text,
    )

    if is_single_line_structured_log_text(cleaned):
        cfg = load_structured_log_config()
        ws_tz = str((cfg.get("timezone") or {}).get("workspace_default") or "UTC")
        parsed = parse_structured_log_text(cleaned, workspace_default_tz=ws_tz)
        metadata = {
            "is_structured_log": True,
            "line_count": len(cleaned.splitlines()),
            "char_count": len(cleaned),
            "total_event_lines": parsed["total_event_lines"],
            "distinct_event_count": parsed["distinct_event_count"],
            "distinct_event_id_count": parsed["distinct_event_id_count"],
            "duplicate_count": parsed.get("duplicate_count", 0),
            "header_metadata": parsed["header_metadata"],
            "header_line_count": len(parsed["header_lines"]),
            "footer_line_count": len(parsed["footer_lines"]),
            "dominant_offsets_by_source": parsed["dominant_offsets_by_source"],
            "file_dominant_offset": parsed["file_dominant_offset"],
            "quality_findings": parsed["quality_findings"],
            "audit_decisions": parsed["audit_decisions"],
        }
        records: List[Dict[str, Any]] = []
        for rec_idx, ev in enumerate(parsed["events"]):
            tz_label = ev["ts_offset_raw"] or "UNKNOWN"
            if ev["ts_assumed_tz"] and ev["ts_tz_reason"]:
                tz_label = f"ASSUMED_TZ ({ev['ts_tz_reason']})"[:64]
            struct_json = {
                "structured_log": True,
                "log_event_id": ev["event_id"],
                "event_id": ev["event_id"],
                "source": ev["source"],
                "type": ev["type"],
                "severity": ev["severity"],
                "message": ev["message"],
                "fields": ev["fields"],
                "aliases": ev["aliases"],
                "line": ev["line_no"],
                "end_line": ev["line_no"],
                "content_hash": ev["content_hash"],
                "quality_flags": ev["quality_flags"],
                "is_duplicate": ev["is_duplicate"],
                "duplicate_of_line": ev["duplicate_of_line"],
                "collision_with_lines": ev["collision_with_lines"],
                "ts_has_offset": ev["ts_has_offset"],
                "ts_assumed_tz": ev["ts_assumed_tz"],
                "ts_tz_reason": ev["ts_tz_reason"],
                "ts_tz_confidence": ev["ts_tz_confidence"],
                "is_metadata_header": False,
            }
            records.append(
                {
                    "record_index": rec_idx,
                    "page_or_row": f"Line {ev['line_no']}",
                    "timestamp_raw": ev["ts_raw"] or None,
                    "timestamp_normalized": ev["ts_utc"],
                    "timezone_detected": tz_label[:64],
                    "content": ev["raw_line"],
                    "structured_json": struct_json,
                }
            )
        return cleaned, metadata, records

    lines = cleaned.splitlines()
    doc_date_hint = extract_document_date_hint(cleaned)
    metadata = {
        "line_count": len(lines),
        "char_count": len(cleaned),
        "document_date_hint": doc_date_hint or "",
    }

    # Group lines into logical blocks (chat timestamp + wrapped speaker block, bullet lines,
    # metadata headers, or wrapped narrative prose paragraphs) preserving exact line provenance.
    blocks: List[Tuple[int, int, str, bool]] = []
    has_event_blocks = False
    n = len(lines)
    i = 0
    while i < n:
        stripped = lines[i].strip()
        if not stripped:
            i += 1
            continue

        if stripped.startswith("[") and (i == 0 or not lines[i - 1].strip()):
            end = i + 1
            while end < n and lines[end].strip():
                end += 1
            paragraph = "\n".join(lines[i:end]).lstrip()
            if _EVENT_START.match(paragraph):
                has_event_blocks = True
                blocks.extend(_event_blocks(paragraph, i + 1))
                i = end
                continue

        # 1. Standalone timestamp header line followed by wrapped speaker/log lines in same block
        if _is_standalone_timestamp_line(stripped):
            ts_line = stripped
            start_no = i + 1
            j = i + 1
            body_lines: List[str] = []
            while j < n and lines[j].strip() and not _is_standalone_timestamp_line(lines[j].strip()):
                body_lines.append(lines[j].strip())
                j += 1
            if body_lines:
                merged = f"[{ts_line}] " + " ".join(body_lines)
                blocks.append((start_no, j, merged, False))
                i = j
                continue
            blocks.append((start_no, start_no, ts_line, True))
            i += 1
            continue

        # 2. Explicit discrete lines (bullets, bracketed logs, timestamp-prefixed lines, metadata headers)
        if _starts_discrete_line(stripped):
            blocks.append((i + 1, i + 1, stripped, bool(_STATIC_HEADER_KEY_RE.match(stripped))))
            i += 1
            continue

        # 3. Wrapped narrative prose paragraph until blank line or next discrete/timestamp line
        start_no = i + 1
        para_lines = [stripped]
        j = i + 1
        while j < n and lines[j].strip() and not _starts_discrete_line(lines[j].strip()) and not _is_standalone_timestamp_line(lines[j].strip()):
            para_lines.append(lines[j].strip())
            j += 1
        blocks.append((start_no, j, " ".join(para_lines), False))
        i = j

    records: List[Dict[str, Any]] = []
    for rec_idx, (start_no, end_no, text_block, is_meta_header) in enumerate(blocks):
        raw_ts, dt_utc, tz_label = extract_timestamp_from_text(
            text_block,
            document_date_hint=doc_date_hint,
        )
        loc = f"Line {start_no}" if start_no == end_no else f"Lines {start_no}-{end_no}"
        effective_meta_header = is_meta_header or (
            has_event_blocks and raw_ts is None and bool(_DATASET_SECTION_RE.match(text_block))
        )
        struct: Dict[str, Any] = {
            "line": start_no,
            "end_line": end_no,
            "is_metadata_header": effective_meta_header,
        }
        marker = _EVENT_START.match(text_block)
        if marker:
            struct["log_event_id"] = marker.group(1)
        if doc_date_hint and raw_ts and dt_utc and "doc date" in tz_label:
            struct["inferred_date_from_doc_header"] = True
            struct["document_date_hint"] = doc_date_hint
        records.append(
            {
                "record_index": rec_idx,
                "page_or_row": loc,
                "timestamp_raw": raw_ts,
                "timestamp_normalized": dt_utc,
                "timezone_detected": tz_label,
                "content": text_block,
                "structured_json": struct,
            }
        )

    return cleaned, metadata, records


def _extract_csv(path: Path) -> Tuple[str, Dict[str, Any], List[Dict[str, Any]]]:
    from app.services.cdr_service import cdr_columns, extract_cdr
    from app.services.ipdr_service import is_ipdr_header, extract_ipdr

    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        header = next(csv.reader(source), [])
    if is_ipdr_header(header):
        return extract_ipdr(path)
    if cdr_columns(header):
        return extract_cdr(path)
    raw_text = path.read_text(encoding="utf-8", errors="replace")
    cleaned = sanitize_text(raw_text, max_length=500000)
    lines = cleaned.splitlines()
    reader = csv.DictReader(lines)
    fieldnames = reader.fieldnames or []

    ts_col = None
    for col in fieldnames:
        low = col.strip().lower()
        if any(hint in low for hint in TIMESTAMP_COLUMN_HINTS):
            ts_col = col
            break

    records: List[Dict[str, Any]] = []
    text_rows: List[str] = [", ".join(fieldnames)]

    for row_num, row in enumerate(reader, start=1):
        clean_row = {str(k).strip(): sanitize_text(str(v or ""), max_length=1000).strip() for k, v in row.items() if k is not None}
        summary = " | ".join(f"{k}: {v}" for k, v in clean_row.items() if v != "")
        text_rows.append(f"Row {row_num}: {summary}")

        raw_ts = None
        dt_utc = None
        tz_label = "UNKNOWN"
        if ts_col and ts_col in clean_row:
            candidate = clean_row[ts_col]
            if candidate:
                raw_ts = candidate
                dt_utc, tz_label = parse_timestamp_to_utc(candidate)
        if not raw_ts and not ts_col:
            raw_ts, dt_utc, tz_label = extract_timestamp_from_text(summary)

        records.append(
            {
                "record_index": row_num - 1,
                "page_or_row": f"Row {row_num}",
                "timestamp_raw": raw_ts,
                "timestamp_normalized": dt_utc,
                "timezone_detected": tz_label,
                "content": summary,
                "structured_json": clean_row,
            }
        )

    metadata = {
        "columns": fieldnames,
        "row_count": len(records),
        "timestamp_column": ts_col,
    }
    return "\n".join(text_rows), metadata, records


def _extract_docx(path: Path) -> Tuple[str, Dict[str, Any], List[Dict[str, Any]]]:
    doc = Document(str(path))
    core = doc.core_properties
    metadata = {
        "author": core.author or "",
        "title": core.title or "",
        "created": core.created.isoformat() if core.created else "",
        "modified": core.modified.isoformat() if core.modified else "",
        "paragraph_count": len(doc.paragraphs),
        "table_count": len(doc.tables),
    }

    records: List[Dict[str, Any]] = []
    all_parts: List[str] = []
    rec_idx = 0

    for p_idx, para in enumerate(doc.paragraphs, start=1):
        txt = sanitize_text(para.text or "", max_length=10000).strip()
        if not txt:
            continue
        all_parts.append(txt)
        raw_ts, dt_utc, tz_label = extract_timestamp_from_text(txt)
        records.append(
            {
                "record_index": rec_idx,
                "page_or_row": f"Paragraph {p_idx}",
                "timestamp_raw": raw_ts,
                "timestamp_normalized": dt_utc,
                "timezone_detected": tz_label,
                "content": txt,
                "structured_json": {"paragraph": p_idx},
            }
        )
        rec_idx += 1

    for t_idx, table in enumerate(doc.tables, start=1):
        for r_idx, row in enumerate(table.rows, start=1):
            cells = [sanitize_text(c.text or "", max_length=1000).strip() for c in row.cells]
            row_txt = " | ".join(c for c in cells if c)
            if not row_txt:
                continue
            all_parts.append(row_txt)
            raw_ts, dt_utc, tz_label = extract_timestamp_from_text(row_txt)
            records.append(
                {
                    "record_index": rec_idx,
                    "page_or_row": f"Table {t_idx} Row {r_idx}",
                    "timestamp_raw": raw_ts,
                    "timestamp_normalized": dt_utc,
                    "timezone_detected": tz_label,
                    "content": row_txt,
                    "structured_json": {"table": t_idx, "row": r_idx},
                }
            )
            rec_idx += 1

    return "\n\n".join(all_parts), metadata, records


def _group_lines(lines: List[str], group_size: int = 3) -> List[str]:
    return ["\n".join(lines[i : i + group_size]) for i in range(0, len(lines), group_size)]
