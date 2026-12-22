"""Engine 2: ChronoTrace - AI-assisted digital incident timeline reconstruction."""

from app.services.performance import timed
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple
from app.models.entities import EvidenceFile, EvidenceRecord, TimelineEvent
from app.services.ai_models import (
    CHRONOTRACE_EXEMPLARS,
    WORKFLOW_STAGE_EXEMPLARS,
    classify_domain_text,
    classify_domain_texts,
    cluster_texts_semantically,
    detect_temporal_outliers,
    extract_nlp_signals,
)
from app.services.evidence_classification import filter_incident_records
from app.services.timestamp_utils import extract_timestamp_from_text, parse_timestamp_to_utc
import re
from app.utils.security import generate_id


EVENT_KEYWORDS = (
    "login",
    "logged",
    "auth",
    "transfer",
    "payment",
    "transaction",
    "initiated",
    "submitted",
    "approved",
    "email",
    "sent",
    "received",
    "reset",
    "password",
    "accessed",
    "session",
    "alert",
    "blocked",
    "failed",
    "created",
    "updated",
    "disbursement",
    "request",
)

_STAGE_ORDER = {
    "AUTHENTICATION": 0,
    "INITIATION": 1,
    "EXECUTION": 2,
    "CONFIRMATION": 3,
}


def _ocr_timestamp_events(records):
    """Recover explicitly labelled adjacent OCR date/time fields within one page.

    A report's date/time describes the report, not the underlying incident.
    The date record is retained in the event description for source review.
    """
    by_file = {}
    for rec in records:
        if (rec.structured_json or {}).get("kind") == "ocr_displayed_text":
            by_file.setdefault(rec.evidence_id, []).append(rec)
    recovered = {}
    date_re = re.compile(r"^(?:(transaction|report|incident|statement)\s+)?date\s*:\s*(\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}\s+[A-Za-z]+\s+\d{4})\s*$", re.I)
    time_re = re.compile(r"^(?:(transaction|report|incident|statement)\s+)?time\s*:\s*(\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM)(?:\s*(?:IST|UTC|GMT|[+-]\d{2}:?\d{2}))?)\s*$", re.I)
    for group in by_file.values():
        group.sort(key=lambda r: r.record_index)
        strip = lambda r: re.sub(r"^(?:Displayed text|Reviewer transcription of displayed text):\s*", "", r.content or "", flags=re.I).strip()
        header = " ".join(strip(r) for r in group[:12])
        is_report = bool(re.search(r"\b(?:incident|police)\s+report\b", header, re.I))
        is_email = bool(re.search(r"\bfrom\s*:", header, re.I) and re.search(r"\bto\s*:", header, re.I))
        for rec in group:
            # A dated email header or explicitly dated report describes the
            # communication/report itself. Other date metadata is not an event.
            match = re.fullmatch(
                r"(?:date|report date)\s*:\s*(\d{1,2}/\d{1,2}/\d{4}|\d{1,2}\s+[A-Za-z]+\s+\d{4})"
                r"(?:\s*,\s*|\s+time\s*:\s*|\s+)(\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM))",
                strip(rec), re.I,
            )
            if match and (is_report or is_email):
                raw = f"{match.group(1)} {match.group(2)}"
                dt, zone = parse_timestamp_to_utc(raw)
                if dt:
                    recovered[rec.id] = (raw, dt, zone, rec)
        # Chat exports often show a date separator followed by individual
        # clock-labelled messages. Never repair damaged digits or guess an
        # ambiguous numeric date.
        if re.search(r"\b(?:exported chat|chat export|messaging application)\b", header, re.I):
            chat_date = None
            previous_page = None
            for rec in group:
                page = (rec.page_or_row or "").split(" line ")[0]
                if page != previous_page:
                    chat_date = None
                    previous_page = page
                line = strip(rec)
                if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", line):
                    parts = list(map(int, line.split("/")))
                    chat_date = rec if parts[0] > 12 and parts[0] <= 31 else None
                    continue
                message = re.match(r"^((?:0?[1-9]|1[0-2]):[0-5]\d(?::[0-5]\d)?\s*(?:AM|PM))\s*[-–]\s*[^:]+:", line, re.I)
                if chat_date and message:
                    raw = f"{strip(chat_date)} {message.group(1)}"
                    dt, zone = parse_timestamp_to_utc(raw)
                    if dt:
                        recovered[rec.id] = (raw, dt, zone, chat_date)
        for date_rec, time_rec in zip(group, group[1:]):
            if time_rec.record_index != date_rec.record_index + 1:
                continue
            if (date_rec.page_or_row or "").split(" line ")[0] != (time_rec.page_or_row or "").split(" line ")[0]:
                continue
            d, t = date_re.fullmatch(strip(date_rec)), time_re.fullmatch(strip(time_rec))
            if not d or not t or (d.group(1) or "").lower() != (t.group(1) or "").lower():
                continue
            raw = f"{d.group(2)} {t.group(2)}"
            dt, zone = parse_timestamp_to_utc(raw)
            if dt:
                recovered[time_rec.id] = (raw, dt, zone, date_rec)
    return recovered


def _source_prior_category(record: EvidenceRecord, evidence: Optional[EvidenceFile]) -> Dict[str, float]:
    txt = (record.content or "").lower()
    fname = (record.source_filename or "").lower()
    priors = {k: 0.0 for k in CHRONOTRACE_EXEMPLARS}
    if "auth" in fname or any(w in txt for w in ("login", "password", "mfa", "otp", "token", "authenticated")):
        priors["AUTHENTICATION"] += 0.35
    is_network_data_transfer = "type=data_transfer" in txt or ("bytes=" in txt and "protocol=" in txt)
    if is_network_data_transfer:
        priors["SYSTEM_LOG"] += 0.55
    elif any(w in txt for w in ("txn", "payment", "transfer", "amount", "inr", "₹", "account", "disbursement")):
        priors["TRANSACTION"] += 0.30
    if (evidence and evidence.file_format == "EML") or "chat" in fname or "email" in fname:
        priors["COMMUNICATION"] += 0.35
    if "server" in fname or "log" in fname or any(w in txt for w in ("http", "endpoint", "api", "ip", "session")):
        priors["SYSTEM_LOG"] += 0.30
    if evidence and evidence.file_format in {"PDF", "DOCX"}:
        priors["INCIDENT_REPORT"] += 0.35
    return priors


def _blend_category_decision(
    record: EvidenceRecord,
    evidence: Optional[EvidenceFile],
    probs: Dict[str, float],
) -> Tuple[str, float]:
    if probs.get("GENERAL", 0.) >= .5:
        return "GENERAL", probs["GENERAL"]
    priors = _source_prior_category(record, evidence)
    combined = {
        cat: 0.68 * probs.get(cat, 0.0) + 0.32 * priors.get(cat, 0.0)
        for cat in CHRONOTRACE_EXEMPLARS
    }
    best_cat = max(combined, key=lambda c: combined[c])
    best_score = combined[best_cat]
    if best_score < 0.22:
        return "GENERAL", round(best_score, 4)
    return best_cat, round(min(0.99, best_score), 4)


def classify_event_category(record: EvidenceRecord, evidence: Optional[EvidenceFile]) -> str:
    """Classify timeline event category using neural embeddings + LogisticRegression + source priors."""
    _, _, probs, _ = classify_domain_text("chronotrace_category", CHRONOTRACE_EXEMPLARS, record.content or "")
    cat, _ = _blend_category_decision(record, evidence, probs)
    return cat


def is_event_worthy_record(record: EvidenceRecord, nlp_signals: Optional[Dict] = None) -> bool:
    """Determine if a record represents a timeline event via timestamps, NER dates, or action verbs."""
    structured = record.structured_json or {}
    if structured.get("kind") == "ocr_displayed_text":
        text = re.sub(r"^(?:Displayed text|Reviewer transcription of displayed text):\s*", "", record.content or "", flags=re.I)
        # Form labels and document metadata are not events, even when dated.
        if re.match(r"^[\w ]{1,40}:\s*", text):
            return False
        raw, normalized, _ = extract_timestamp_from_text(text)
        if raw and normalized and re.search(r"\b(?:discussion|conversation|meeting|login|transfer|received|sent|recorded|completed|initiated|approved|submitted)\b", text, re.I):
            return True
        # OCR lines can be fragments of a wrapped paragraph. Do not create
        # separate undated events from individual action words in those lines.
        return bool(re.match(r"^(?:event|activity)\s*:\s*\S", text, re.I))
    # Email body paragraphs without an independent timestamp inherit email date only for search/correlation;
    # Email Header already anchors the email's timestamp in ChronoTrace without duplicate entries.
    if structured.get("kind") == "email_body" and structured.get("inherited_email_date") and not record.timestamp_raw:
        return False
    # Static document headers (e.g., "Statement ID: ST-014", "Date: 2026-12-10", "Reported by: ...")
    # provide document metadata rather than independent chronological events.
    if structured.get("is_metadata_header") and not record.timestamp_raw:
        return False

    if record.timestamp_raw or record.timestamp_normalized:
        return True
    txt = (record.content or "").lower()
    if any(marker in txt for marker in ("timestamp", "missing", "time unknown", "undated")):
        return True
    sig = nlp_signals if nlp_signals is not None else extract_nlp_signals(record.content or "")
    if sig.get("has_action_verb"):
        return True
    return any(kw in txt for kw in EVENT_KEYWORDS)


@timed("reconstruct_timeline")
def reconstruct_timeline(
    investigation_id: str,
    evidence_files: List[EvidenceFile],
    records: List[EvidenceRecord],
    *, nlp_by_rec=None,
) -> List[TimelineEvent]:
    """Extract, AI-classify, normalize, sort, and flag timeline events with anomaly & inversion detection."""
    incident_files, incident_records, _ = filter_incident_records(evidence_files, records)
    ev_map = {e.id: e for e in incident_files}
    events: List[TimelineEvent] = []

    if not incident_records:
        return events

    recovered_times = _ocr_timestamp_events(incident_records)

    # Batch AI category classification across all eligible incident records
    cat_preds = classify_domain_texts(
        "chronotrace_category",
        CHRONOTRACE_EXEMPLARS,
        [r.content or "" for r in incident_records],
    )

    for rec, (_, _, probs, cat_backend) in zip(incident_records, cat_preds):
        nlp_sig = nlp_by_rec[rec.id] if nlp_by_rec is not None else extract_nlp_signals(rec.content or "")
        recovered = recovered_times.get(rec.id)
        if not recovered and not is_event_worthy_record(rec, nlp_signals=nlp_sig):
            continue

        ev = ev_map.get(rec.evidence_id)
        category, cat_conf = _blend_category_decision(rec, ev, probs)
        if (rec.structured_json or {}).get("kind") == "ocr_displayed_text":
            text = re.sub(r"^Displayed text:\s*", "", rec.content or "", flags=re.I)
            if re.search(r"\btransaction\s+(?:recorded|completed|initiated)\b|^transaction time\s*:", text, re.I):
                category = "TRANSACTION"
            elif re.search(r"\b(?:email received|chat discussion)\b", text, re.I):
                category = "COMMUNICATION"
            elif recovered and category == "GENERAL":
                category = "INCIDENT_REPORT" if re.search(r"\bincident report\b", (ev.original_filename if ev else "").replace("_", " "), re.I) else "COMMUNICATION"

        raw_ts = rec.timestamp_raw
        norm_ts = rec.timestamp_normalized
        tz_info = rec.timezone_detected or "UNKNOWN"
        if recovered:
            raw_ts, norm_ts, tz_info, date_rec = recovered
        if not raw_ts:
            raw_ts, norm_ts, tz_info = extract_timestamp_from_text(rec.content or "")

        # Check explicit missing timestamp indicators in structured CSV or text
        structured = rec.structured_json or {}
        explicit_missing = False
        for k, v in structured.items():
            if "time" in k.lower() or "date" in k.lower():
                if str(v).strip().upper() in {"", "MISSING", "N/A", "NULL", "NONE", "UNKNOWN"}:
                    explicit_missing = True

        temporal_mentions = nlp_sig.get("temporal_mentions") or []
        if not raw_ts or norm_ts is None or explicit_missing:
            ts_status = "PARTIAL_TIMESTAMP" if raw_ts and norm_ts is None else "MISSING_TIMESTAMP"
            if temporal_mentions and not raw_ts:
                uncertainty_note = (
                    f"Partial natural-language temporal cue ({', '.join(temporal_mentions[:2])}) detected via NER, "
                    f"but full timestamp is missing [AI: {cat_backend}, cat_conf={cat_conf:.2f}]."
                )
            elif not raw_ts:
                uncertainty_note = (
                    "Timestamp missing or incomplete in source record; event cannot be reliably sequenced without corroboration "
                    f"[AI: {cat_backend}, cat_conf={cat_conf:.2f}]."
                )
            else:
                uncertainty_note = (
                    f"Partial timestamp '{raw_ts}' lacks full date/timezone context "
                    f"[AI: {cat_backend}, cat_conf={cat_conf:.2f}]."
                )
            base_conf = 0.38
        else:
            ts_status = "VALID"
            uncertainty_note = (
                f"Parsed from original timestamp '{raw_ts}' ({tz_info}) "
                f"[AI: {cat_backend}, cat_conf={cat_conf:.2f}]."
            )
            base_conf = 0.86

        confidence = round(min(0.98, max(0.25, base_conf * 0.65 + cat_conf * 0.35)), 3)

        events.append(
            TimelineEvent(
                id=generate_id("EVT"),
                investigation_id=investigation_id,
                evidence_id=rec.evidence_id,
                record_id=rec.id,
                source_filename=(rec.source_filename or "")[:255],
                source_location=(rec.page_or_row or "")[:64],
                description=((rec.content or "") + (f" | Date field: {date_rec.page_or_row}: {date_rec.content}" if recovered and date_rec.id != rec.id else ""))[:500],
                event_category=(category or "")[:64],
                original_timestamp=raw_ts[:128] if raw_ts else None,
                normalized_timestamp=_as_utc(norm_ts),
                timezone_info=(tz_info or "")[:64],
                timestamp_status=(ts_status or "")[:32],
                discrepancy_note=None,
                uncertainty_note=(uncertainty_note or "")[:255],
                confidence_indicator=confidence,
                review_status="PENDING",
            )
        )

    # Detect timestamp discrepancies & causal workflow inversions using AI stage classifier + outlier detection
    _flag_timestamp_discrepancies(events, records)

    # Consolidate cross-source duplicate representations of the exact same event
    # (same UTC minute + compatible action / shared identifiers across distinct files)
    events = _consolidate_cross_source_events(events, records, ev_map)

    # Chronological sort: valid normalized timestamps first, missing timestamps at the end preserving source order
    events.sort(
        key=lambda e: (
            0 if e.normalized_timestamp is not None else 1,
            _as_utc(e.normalized_timestamp).timestamp() if e.normalized_timestamp is not None else float("inf"),
            e.source_filename,
        )
    )
    return events


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Normalize SQLite-naive or Postgres-aware datetimes to UTC for safe arithmetic."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _action_signature(text: str) -> str:
    low = (text or "").lower()
    if "password reset" in low or "reset password" in low or "reset my password" in low:
        return "PASSWORD_RESET"
    if "failed" in low and ("login" in low or "attempt" in low or "auth" in low):
        return "LOGIN_FAILED"
    if ("success" in low or "successful" in low or "authentication" in low) and ("login" in low or "auth" in low):
        if "failed" not in low:
            return "LOGIN_SUCCESS"
    if any(tok in low for tok in ("mailbox access", "mailbox accessed", "mailbox read", "accessed at")):
        return "MAILBOX_ACCESS"
    if "mailbox search" in low:
        return "MAILBOX_SEARCH"
    if "session activity" in low:
        return "SESSION_ACTIVITY"
    if any(tok in low for tok in ("verification email", "suspicious email", "urgent: account verification", "email received", "claiming to be from")):
        return "EMAIL_RECEIVED"
    return "OTHER"


def _source_priority(ev: Optional[EvidenceFile], filename: str) -> int:
    fmt = (ev.file_format if ev else "").upper()
    low = (filename or "").lower()
    if fmt == "CSV" and ("login" in low or "auth" in low):
        return 0
    if fmt == "CSV":
        return 1
    if fmt == "EML":
        return 2
    if "chat" in low:
        return 3
    if "statement" in low:
        return 4
    return 5


def _consolidate_cross_source_events(
    events: List[TimelineEvent],
    records: List[EvidenceRecord],
    ev_map: Dict[str, EvidenceFile],
) -> List[TimelineEvent]:
    """Merge cross-file duplicates of the same real-world timestamped event while keeping all source refs."""
    if len(events) < 2:
        return events

    rec_map = {r.id: r for r in records}
    dated = [e for e in events if e.normalized_timestamp is not None and e.timestamp_status != "MISSING_TIMESTAMP"]
    undated = [e for e in events if e not in dated]

    # Sort dated canonically by timestamp then primary source priority so machine logs win as canonical record
    dated.sort(
        key=lambda e: (
            _as_utc(e.normalized_timestamp).timestamp(),
            _source_priority(ev_map.get(e.evidence_id), e.source_filename),
            e.source_filename,
        )
    )

    consolidated: List[TimelineEvent] = []
    consumed: set[str] = set()

    for i, anchor in enumerate(dated):
        if anchor.id in consumed:
            continue
        consumed.add(anchor.id)
        group = [anchor]
        anchor_sig = _action_signature(anchor.description)
        anchor_rec = rec_map.get(anchor.record_id)
        anchor_ips = {
            e.get("normalized_value")
            for e in (anchor_rec.entities_json or [] if anchor_rec else [])
            if e.get("entity_type") == "IP_ADDRESS"
        }

        for j in range(i + 1, len(dated)):
            cand = dated[j]
            delta_sec = (_as_utc(cand.normalized_timestamp) - _as_utc(anchor.normalized_timestamp)).total_seconds()
            if delta_sec > 60:
                break
            if cand.id in consumed or cand.evidence_id == anchor.evidence_id:
                continue
            # Do not merge events already flagged with conflicting timestamps unless they share the exact minute
            cand_sig = _action_signature(cand.description)
            if anchor_sig == "OTHER" or cand_sig == "OTHER":
                continue
            if anchor_sig != cand_sig:
                continue
            cand_rec = rec_map.get(cand.record_id)
            cand_ips = {
                e.get("normalized_value")
                for e in (cand_rec.entities_json or [] if cand_rec else [])
                if e.get("entity_type") == "IP_ADDRESS"
            }
            if anchor_ips and cand_ips and anchor_ips.isdisjoint(cand_ips):
                continue
            group.append(cand)
            consumed.add(cand.id)

        if len(group) > 1:
            refs = [f"{e.source_filename} ({e.source_location})" for e in group]
            reason_parts = [f"UTC timestamp match ({anchor.normalized_timestamp.strftime('%Y-%m-%d %H:%MZ')})"]
            reason_parts.append(f"matching action '{anchor_sig}'")
            if anchor_ips:
                reason_parts.append(f"shared IP {', '.join(sorted(anchor_ips))}")
            anchor.uncertainty_note = (
                f"Corroborated across {len(group)} sources: {', '.join(refs)}. "
                f"Grouped via {'; '.join(reason_parts)}. Original note: {anchor.uncertainty_note}"
            )[:255]
            anchor.confidence_indicator = round(min(0.99, anchor.confidence_indicator + 0.06), 3)
            # Keep the highest-priority source filename cleanly while preserving full source list in uncertainty_note
        consolidated.append(anchor)

    return consolidated + undated


def _flag_timestamp_discrepancies(events: List[TimelineEvent], records: List[EvidenceRecord]) -> None:
    """Flag temporal anomalies and AI-inferred causal sequence inversions across correlated entities."""
    if not events:
        return

    rec_map = {r.id: r for r in records}

    # Batch-predict workflow stage for all dated events
    dated_events = [e for e in events if e.normalized_timestamp is not None]
    stage_preds = classify_domain_texts(
        "workflow_stage",
        WORKFLOW_STAGE_EXEMPLARS,
        [e.description for e in dated_events],
    )
    stage_by_evt: Dict[str, Tuple[str, float, str]] = {
        evt.id: (lbl, conf, backend)
        for evt, (lbl, conf, _, backend) in zip(dated_events, stage_preds)
    }

    # Group dated events by shared strong identifiers (TXN, ACCOUNT)
    by_identifier: Dict[str, List[TimelineEvent]] = {}
    for evt in dated_events:
        rec = rec_map.get(evt.record_id)
        if not rec:
            continue
        for ent in rec.entities_json or []:
            if ent.get("entity_type") in {"TRANSACTION_ID", "ACCOUNT_ID"}:
                key = f"{ent['entity_type']}:{ent['normalized_value']}"
                by_identifier.setdefault(key, []).append(evt)

    candidate_pairs: List[Tuple[str, TimelineEvent, TimelineEvent, float, bool]] = []
    for key, group in by_identifier.items():
        if len(group) < 2:
            continue
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                if a.evidence_id == b.evidence_id:
                    continue
                diff_minutes = abs((_as_utc(a.normalized_timestamp) - _as_utc(b.normalized_timestamp)).total_seconds()) / 60.0

                stage_a, conf_a, _ = stage_by_evt.get(a.id, ("INITIATION", 0.0, ""))
                stage_b, conf_b, _ = stage_by_evt.get(b.id, ("INITIATION", 0.0, ""))
                ord_a, ord_b = _STAGE_ORDER.get(stage_a, 1), _STAGE_ORDER.get(stage_b, 1)
                ts_a_utc = _as_utc(a.normalized_timestamp)
                ts_b_utc = _as_utc(b.normalized_timestamp)
                ai_stage_inversion = (
                    stage_a in _STAGE_ORDER and stage_b in _STAGE_ORDER
                    and conf_a >= 0.42
                    and conf_b >= 0.42
                    and (
                        (ord_a < ord_b and ts_b_utc < ts_a_utc)
                        or (ord_b < ord_a and ts_a_utc < ts_b_utc)
                    )
                )

                a_low, b_low = a.description.lower(), b.description.lower()
                lexical_inversion = (
                    ("initiated" in a_low or "request" in a_low)
                    and ("executed" in b_low or "processed" in b_low or "completed" in b_low)
                    and ts_b_utc < ts_a_utc
                ) or (
                    ("initiated" in b_low or "request" in b_low)
                    and ("executed" in a_low or "processed" in a_low or "completed" in a_low)
                    and ts_a_utc < ts_b_utc
                )
                candidate_pairs.append((key, a, b, diff_minutes, ai_stage_inversion or lexical_inversion))

    if not candidate_pairs:
        return

    outlier_flags, outlier_backend = detect_temporal_outliers([p[3] for p in candidate_pairs])

    for (key, a, b, diff_minutes, seq_inversion), is_outlier in zip(candidate_pairs, outlier_flags):
        if diff_minutes >= 45 or is_outlier or seq_inversion:
            stage_a, _, st_backend = stage_by_evt.get(a.id, ("UNKNOWN", 0.0, ""))
            stage_b, _, _ = stage_by_evt.get(b.id, ("UNKNOWN", 0.0, ""))
            cues = []
            if seq_inversion:
                cues.append(f"causal stage inversion ({stage_a} vs {stage_b} via {st_backend})")
            if diff_minutes >= 45 or is_outlier:
                cues.append(f"{diff_minutes:.0f}-minute temporal delta ({outlier_backend})")
            reason = (
                f"Potential discrepancy ({'; '.join(cues)}) observed for {key} "
                f"between '{a.source_filename}' ({a.original_timestamp}) and '{b.source_filename}' ({b.original_timestamp}). "
                "May reflect clock skew, timezone formatting differences, or delayed logging; requires human review."
            )
            a.timestamp_status = "DISCREPANCY_FLAGGED"
            b.timestamp_status = "DISCREPANCY_FLAGGED"
            a.discrepancy_note = reason
            b.discrepancy_note = reason


def build_advanced_timeline_insights(
    events: List[TimelineEvent],
    cluster_window_minutes: int = 30,
    include_semantic: bool = True,
) -> Dict:
    """Compute ChronoTrace temporal/semantic clusters, timezone comparisons, and sequence completeness."""
    dated = [e for e in events if e.normalized_timestamp is not None]
    undated = [e for e in events if e.normalized_timestamp is None]

    # 1. Event clustering by temporal proximity
    clusters: List[Dict] = []
    if dated:
        current: List[TimelineEvent] = [dated[0]]
        for evt in dated[1:]:
            prev = current[-1]
            diff_min = abs((_as_utc(evt.normalized_timestamp) - _as_utc(prev.normalized_timestamp)).total_seconds()) / 60.0
            if diff_min <= cluster_window_minutes:
                current.append(evt)
            else:
                clusters.append(
                    {
                        "cluster_id": f"CLU-{len(clusters)+1:02d}",
                        "start_time": current[0].normalized_timestamp.isoformat(),
                        "end_time": current[-1].normalized_timestamp.isoformat(),
                        "event_count": len(current),
                        "categories": sorted({e.event_category for e in current}),
                        "sources": sorted({e.source_filename for e in current}),
                        "event_ids": [e.id for e in current],
                    }
                )
                current = [evt]
        clusters.append(
            {
                "cluster_id": f"CLU-{len(clusters)+1:02d}",
                "start_time": current[0].normalized_timestamp.isoformat(),
                "end_time": current[-1].normalized_timestamp.isoformat(),
                "event_count": len(current),
                "categories": sorted({e.event_category for e in current}),
                "sources": sorted({e.source_filename for e in current}),
                "event_ids": [e.id for e in current],
            }
        )

    # 1b. Semantic event clustering via embeddings + AgglomerativeClustering
    # Skip O(N^2) embedding clustering on large templated logs (>250 events).
    semantic_clusters: List[Dict] = []
    clustering_backend = "none"
    if include_semantic and 2 <= len(events) <= 250:
        sem_groups, clustering_backend = cluster_texts_semantically(
            [e.description for e in events],
            similarity_threshold=0.68,
        )
        for idx, member_indices in enumerate(sem_groups):
            members = [events[m] for m in member_indices]
            semantic_clusters.append(
                {
                    "topic_cluster_id": f"SEM-{idx+1:02d}",
                    "event_count": len(members),
                    "categories": sorted({m.event_category for m in members}),
                    "sources": sorted({m.source_filename for m in members}),
                    "event_ids": [m.id for m in members],
                }
            )

    # 2. Timezone comparison
    tz_counts: Dict[str, int] = {}
    tz_samples: List[Dict] = []
    seen_tz = set()
    for e in events:
        tz = e.timezone_info or "UNKNOWN"
        tz_counts[tz] = tz_counts.get(tz, 0) + 1
        if e.normalized_timestamp and tz not in seen_tz:
            seen_tz.add(tz)
            tz_samples.append(
                {
                    "timezone": tz,
                    "source_filename": e.source_filename,
                    "original_timestamp": e.original_timestamp,
                    "normalized_utc": e.normalized_timestamp.isoformat(),
                }
            )

    # 3. Missing-timestamp grouping
    missing_groups_map: Dict[str, List[Dict]] = {}
    for e in undated:
        missing_groups_map.setdefault(e.source_filename, []).append(
            {
                "event_id": e.id,
                "location": e.source_location,
                "category": e.event_category,
                "description": e.description[:140],
            }
        )
    missing_timestamp_groups = [
        {"source_filename": fname, "count": len(items), "events": items}
        for fname, items in missing_groups_map.items()
    ]

    # 4. Sequence completeness assessment (distinctly separating stage coverage & timestamp completeness)
    present_cats = {e.event_category for e in events}
    expected_stages = ["AUTHENTICATION", "COMMUNICATION", "SYSTEM_LOG", "TRANSACTION"]
    present_stages = [s for s in expected_stages if s in present_cats]
    missing_stages = [s for s in expected_stages if s not in present_cats]

    total_count = len(events)
    dated_count = len(dated)
    missing_count = len(undated)
    discrepancy_count = sum(1 for e in events if e.timestamp_status == "DISCREPANCY_FLAGGED")

    stage_coverage_ratio = round(len(present_stages) / len(expected_stages), 4) if expected_stages else 0.0
    timestamp_completeness_ratio = round(dated_count / total_count, 4) if total_count else 0.0
    # Strict invariant: missing timestamps prevent reporting 100% temporal completeness
    completeness_ratio = round(stage_coverage_ratio * timestamp_completeness_ratio, 4)

    corroborated_events = [
        {
            "event_id": e.id,
            "normalized_timestamp": e.normalized_timestamp.isoformat() if e.normalized_timestamp else None,
            "primary_source": f"{e.source_filename} ({e.source_location})",
            "explanation": e.uncertainty_note,
        }
        for e in events
        if "Corroborated across " in (e.uncertainty_note or "")
    ]

    return {
        "cluster_window_minutes": cluster_window_minutes,
        "clusters": clusters,
        "semantic_clusters": semantic_clusters,
        "clustering_backend": clustering_backend,
        "timezone_counts": tz_counts,
        "timezone_samples": tz_samples,
        "missing_timestamp_groups": missing_timestamp_groups,
        "corroborated_events": corroborated_events,
        "sequence_completeness": {
            "present_stages": present_stages,
            "missing_stages": missing_stages,
            "stage_coverage_ratio": stage_coverage_ratio,
            "timestamp_completeness_ratio": timestamp_completeness_ratio,
            "total_events": total_count,
            "dated_events": dated_count,
            "missing_timestamp_count": missing_count,
            "discrepancy_count": discrepancy_count,
            "completeness_ratio": completeness_ratio,
            "formula": "sequence_completeness = stage_coverage_ratio * timestamp_completeness_ratio",
        },
    }
