"""Engine 2: ChronoTrace - AI-assisted digital incident timeline reconstruction."""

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


def _source_prior_category(record: EvidenceRecord, evidence: Optional[EvidenceFile]) -> Dict[str, float]:
    txt = (record.content or "").lower()
    fname = (record.source_filename or "").lower()
    priors = {k: 0.0 for k in CHRONOTRACE_EXEMPLARS}
    if "auth" in fname or any(w in txt for w in ("login", "password", "mfa", "otp", "token", "authenticated")):
        priors["AUTHENTICATION"] += 0.35
    if any(w in txt for w in ("txn", "payment", "transfer", "amount", "inr", "₹", "account", "disbursement")):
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
    if record.timestamp_raw or record.timestamp_normalized:
        return True
    txt = (record.content or "").lower()
    if any(marker in txt for marker in ("timestamp", "missing", "time unknown", "undated")):
        return True
    sig = nlp_signals if nlp_signals is not None else extract_nlp_signals(record.content or "")
    if sig.get("has_action_verb") or sig.get("temporal_mentions"):
        return True
    return any(kw in txt for kw in EVENT_KEYWORDS)


def reconstruct_timeline(
    investigation_id: str,
    evidence_files: List[EvidenceFile],
    records: List[EvidenceRecord],
) -> List[TimelineEvent]:
    """Extract, AI-classify, normalize, sort, and flag timeline events with anomaly & inversion detection."""
    ev_map = {e.id: e for e in evidence_files}
    events: List[TimelineEvent] = []

    if not records:
        return events

    # Batch AI category classification across all records
    cat_preds = classify_domain_texts(
        "chronotrace_category",
        CHRONOTRACE_EXEMPLARS,
        [r.content or "" for r in records],
    )

    for rec, (_, _, probs, cat_backend) in zip(records, cat_preds):
        nlp_sig = extract_nlp_signals(rec.content or "")
        if not is_event_worthy_record(rec, nlp_signals=nlp_sig):
            continue

        ev = ev_map.get(rec.evidence_id)
        category, cat_conf = _blend_category_decision(rec, ev, probs)

        raw_ts = rec.timestamp_raw
        norm_ts = rec.timestamp_normalized
        tz_info = rec.timezone_detected or "UNKNOWN"

        # Check explicit missing timestamp indicators in structured CSV or text
        structured = rec.structured_json or {}
        explicit_missing = False
        for k, v in structured.items():
            if "time" in k.lower() or "date" in k.lower():
                if str(v).strip().upper() in {"", "MISSING", "N/A", "NULL", "NONE", "UNKNOWN"}:
                    explicit_missing = True

        temporal_mentions = nlp_sig.get("temporal_mentions") or []
        if not raw_ts or norm_ts is None or explicit_missing:
            ts_status = "MISSING_TIMESTAMP"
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
                source_filename=rec.source_filename,
                source_location=rec.page_or_row,
                description=rec.content[:500],
                event_category=category,
                original_timestamp=raw_ts,
                normalized_timestamp=norm_ts,
                timezone_info=tz_info,
                timestamp_status=ts_status,
                discrepancy_note=None,
                uncertainty_note=uncertainty_note,
                confidence_indicator=confidence,
                review_status="PENDING",
            )
        )

    # Detect timestamp discrepancies & causal workflow inversions using AI stage classifier + outlier detection
    _flag_timestamp_discrepancies(events, records)

    # Chronological sort: valid normalized timestamps first, missing timestamps at the end preserving source order
    events.sort(
        key=lambda e: (
            0 if e.normalized_timestamp is not None else 1,
            e.normalized_timestamp.timestamp() if e.normalized_timestamp is not None else float("inf"),
            e.source_filename,
        )
    )
    return events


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
                diff_minutes = abs((a.normalized_timestamp - b.normalized_timestamp).total_seconds()) / 60.0

                stage_a, conf_a, _ = stage_by_evt.get(a.id, ("INITIATION", 0.0, ""))
                stage_b, conf_b, _ = stage_by_evt.get(b.id, ("INITIATION", 0.0, ""))
                ord_a, ord_b = _STAGE_ORDER.get(stage_a, 1), _STAGE_ORDER.get(stage_b, 1)
                ai_stage_inversion = (
                    conf_a >= 0.42
                    and conf_b >= 0.42
                    and (
                        (ord_a < ord_b and b.normalized_timestamp < a.normalized_timestamp)
                        or (ord_b < ord_a and a.normalized_timestamp < b.normalized_timestamp)
                    )
                )

                a_low, b_low = a.description.lower(), b.description.lower()
                lexical_inversion = (
                    ("initiated" in a_low or "request" in a_low)
                    and ("executed" in b_low or "processed" in b_low or "completed" in b_low)
                    and b.normalized_timestamp < a.normalized_timestamp
                ) or (
                    ("initiated" in b_low or "request" in b_low)
                    and ("executed" in a_low or "processed" in a_low or "completed" in a_low)
                    and a.normalized_timestamp < b.normalized_timestamp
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


def build_advanced_timeline_insights(events: List[TimelineEvent], cluster_window_minutes: int = 30) -> Dict:
    """Compute ChronoTrace temporal/semantic clusters, timezone comparisons, and sequence completeness."""
    dated = [e for e in events if e.normalized_timestamp is not None]
    undated = [e for e in events if e.normalized_timestamp is None]

    # 1. Event clustering by temporal proximity
    clusters: List[Dict] = []
    if dated:
        current: List[TimelineEvent] = [dated[0]]
        for evt in dated[1:]:
            prev = current[-1]
            diff_min = abs((evt.normalized_timestamp - prev.normalized_timestamp).total_seconds()) / 60.0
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
    semantic_clusters: List[Dict] = []
    clustering_backend = "none"
    if len(events) >= 2:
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

    # 4. Sequence completeness assessment
    present_cats = {e.event_category for e in events}
    expected_stages = ["AUTHENTICATION", "COMMUNICATION", "SYSTEM_LOG", "TRANSACTION"]
    present_stages = [s for s in expected_stages if s in present_cats]
    missing_stages = [s for s in expected_stages if s not in present_cats]

    return {
        "cluster_window_minutes": cluster_window_minutes,
        "clusters": clusters,
        "semantic_clusters": semantic_clusters,
        "clustering_backend": clustering_backend,
        "timezone_counts": tz_counts,
        "timezone_samples": tz_samples,
        "missing_timestamp_groups": missing_timestamp_groups,
        "sequence_completeness": {
            "present_stages": present_stages,
            "missing_stages": missing_stages,
            "completeness_ratio": round(len(present_stages) / len(expected_stages), 2),
        },
    }
