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

from app.services.timestamp_utils import extract_timestamp_from_text, parse_timestamp_to_utc
from app.utils.security import sanitize_text


HTML_TAG_RE = re.compile(r"<[^>]+>")
TIMESTAMP_COLUMN_HINTS = ("timestamp", "time", "date", "created_at", "event_time", "logged_at", "datetime")


def _strip_html(raw_html: str) -> str:
    text = HTML_TAG_RE.sub(" ", raw_html)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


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

    from_addr = str(msg.get("From", "") or "")
    to_addr = str(msg.get("To", "") or "")
    cc_addr = str(msg.get("Cc", "") or "")
    subject = str(msg.get("Subject", "") or "")
    date_hdr = str(msg.get("Date", "") or "")
    message_id = str(msg.get("Message-ID", "") or "")
    received_headers = [str(h) for h in msg.get_all("Received", [])]
    x_orig_ip = str(msg.get("X-Originating-IP", "") or "")

    dt_utc, tz_label = parse_timestamp_to_utc(date_hdr)

    metadata = {
        "from": from_addr,
        "to": to_addr,
        "cc": cc_addr,
        "subject": subject,
        "date": date_hdr,
        "message_id": message_id,
        "x_originating_ip": x_orig_ip,
        "received_count": len(received_headers),
        "received_headers": received_headers[:5],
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
            },
        }
    ]

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", body_text) if p.strip()]
    if not paragraphs and body_text:
        paragraphs = [body_text]

    for idx, para in enumerate(paragraphs, start=1):
        p_raw_ts, p_dt_utc, p_tz = extract_timestamp_from_text(para)
        # Inherit email Date header only for chronological anchoring when body paragraph lacks explicit timestamp
        records.append(
            {
                "record_index": idx,
                "page_or_row": f"Body Paragraph {idx}",
                "timestamp_raw": p_raw_ts or (date_hdr or None),
                "timestamp_normalized": p_dt_utc or dt_utc,
                "timezone_detected": p_tz if p_raw_ts else tz_label,
                "content": para,
                "structured_json": {
                    "kind": "email_body",
                    "from": from_addr,
                    "to": to_addr,
                    "subject": subject,
                    "inherited_email_date": not bool(p_raw_ts),
                },
            }
        )

    full_text = f"{header_summary}\n\n{body_text}"
    return full_text, metadata, records


def _extract_txt(path: Path) -> Tuple[str, Dict[str, Any], List[Dict[str, Any]]]:
    raw_text = path.read_text(encoding="utf-8", errors="replace")
    cleaned = sanitize_text(raw_text, max_length=200000)
    lines = cleaned.splitlines()
    metadata = {
        "line_count": len(lines),
        "char_count": len(cleaned),
    }

    records: List[Dict[str, Any]] = []
    rec_idx = 0
    for line_no, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped:
            continue
        raw_ts, dt_utc, tz_label = extract_timestamp_from_text(stripped)
        records.append(
            {
                "record_index": rec_idx,
                "page_or_row": f"Line {line_no}",
                "timestamp_raw": raw_ts,
                "timestamp_normalized": dt_utc,
                "timezone_detected": tz_label,
                "content": stripped,
                "structured_json": {"line": line_no},
            }
        )
        rec_idx += 1

    return cleaned, metadata, records


def _extract_csv(path: Path) -> Tuple[str, Dict[str, Any], List[Dict[str, Any]]]:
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
