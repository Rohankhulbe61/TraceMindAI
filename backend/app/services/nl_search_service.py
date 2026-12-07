"""Natural Language Investigation Search Service.

Translates plain-English investigative questions into structured filters and
semantic/entity queries scoped strictly to the active investigation.
Every returned hit cites its exact source record, filename, and location.
"""

import re
from typing import Any, Dict, List
from sqlalchemy.orm import Session

from app.models.entities import (
    ConsistencyFinding,
    EntityResolutionCandidate,
    EvidenceGap,
    EvidenceRecord,
    TimelineEvent,
)
from app.services.correlation_service import search_records

ACC_PAT = re.compile(r"\b(?:ACC|ACCT)[-_]?\d{3,14}\b", re.IGNORECASE)
TXN_PAT = re.compile(r"\b(?:TXN|UTR|REF|INV-TXN)[-_]?\d{3,12}\b", re.IGNORECASE)
EMAIL_PAT = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
IP_PAT = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
TIME_AFTER_PAT = re.compile(r"after\s+(\d{1,2})(?::(\d{2}))?", re.IGNORECASE)


def execute_natural_language_search(
    db: Session,
    investigation_id: str,
    natural_query: str,
) -> Dict[str, Any]:
    """Parse NL intent into structured filters across gaps, findings, timeline, and records."""
    q_raw = (natural_query or "").strip()
    q_low = q_raw.lower()

    # Extract explicit entity filters
    acc_matches = [m.upper() for m in ACC_PAT.findall(q_raw)]
    txn_matches = [m.upper() for m in TXN_PAT.findall(q_raw)]
    email_matches = [m.lower() for m in EMAIL_PAT.findall(q_raw)]
    ip_matches = IP_PAT.findall(q_raw)
    explicit_identifiers = acc_matches + txn_matches + email_matches + ip_matches

    time_after_hour = None
    tm = TIME_AFTER_PAT.search(q_low)
    if tm:
        time_after_hour = int(tm.group(1))

    wants_gaps = any(w in q_low for w in ("gap", "missing", "unconfirmed", "not confirmed", "without confirmation", "uncorroborated"))
    wants_inconsistencies = any(w in q_low for w in ("inconsisten", "mismatch", "discrepancy", "conflict", "contradict", "amount"))
    wants_comms = any(w in q_low for w in ("email", "chat", "communication", "message", "sent"))
    wants_txns = any(w in q_low for w in ("transaction", "transfer", "payment", "disbursement", "utr", "txn"))
    wants_entities = any(w in q_low for w in ("entity", "identity", "alias", "same person", "resolved", "unresolved"))

    applied_filters: Dict[str, Any] = {
        "identifiers": explicit_identifiers,
        "after_hour": time_after_hour,
        "targets": [],
    }

    results: List[Dict[str, Any]] = []

    # 1. Search Evidence Gaps if gap/unconfirmed intent
    if wants_gaps or not (wants_comms or wants_inconsistencies):
        gaps = db.query(EvidenceGap).filter(EvidenceGap.investigation_id == investigation_id).all()
        if gaps and (wants_gaps or explicit_identifiers):
            applied_filters["targets"].append("evidence_gaps")
            for g in gaps:
                blob = f"{g.title} {g.description} {g.gap_category} {g.related_entities_json}".lower()
                id_ok = not explicit_identifiers or any(eid.lower() in blob for eid in explicit_identifiers)
                kw_ok = (
                    not wants_gaps
                    or any(w in blob for w in q_low.split() if len(w) > 3)
                    or ("unconfirmed" in q_low and g.gap_category == "MISSING_TRANSACTION_CONFIRMATION")
                    or ("missing" in q_low)
                )
                if id_ok and kw_ok:
                    src = (g.supporting_sources_json or [{}])[0]
                    results.append(
                        {
                            "result_type": "EVIDENCE_GAP",
                            "id": g.id,
                            "title": f"[{g.gap_category}] {g.title}",
                            "excerpt": g.description,
                            "source_filename": src.get("source_filename", "Cross-source analysis"),
                            "location": src.get("location", g.resolution_status),
                            "timestamp": src.get("timestamp"),
                            "evidence_id": src.get("evidence_id", ""),
                            "record_id": src.get("record_id", ""),
                            "relevance_score": round(g.confidence_indicator, 3),
                            "match_reason": f"Gap category {g.gap_category} ({g.resolution_status})",
                        }
                    )

    # 2. Search Consistency Findings if inconsistency/mismatch intent
    if wants_inconsistencies:
        applied_filters["targets"].append("consistency_findings")
        cfs = db.query(ConsistencyFinding).filter(ConsistencyFinding.investigation_id == investigation_id).all()
        for cf in cfs:
            blob = f"{cf.title} {cf.explanation} {cf.inconsistency_type} {cf.record_a_summary} {cf.record_b_summary or ''}".lower()
            id_ok = not explicit_identifiers or any(eid.lower() in blob for eid in explicit_identifiers)
            if id_ok and (
                "amount" not in q_low or cf.inconsistency_type == "AMOUNT_MISMATCH" or "amount" in blob
            ):
                results.append(
                    {
                        "result_type": "CONSISTENCY_FINDING",
                        "id": cf.id,
                        "title": f"[{cf.inconsistency_type}] {cf.title}",
                        "excerpt": cf.explanation,
                        "source_filename": cf.record_a_source,
                        "location": cf.record_a_location,
                        "timestamp": None,
                        "evidence_id": cf.record_a_evidence_id,
                        "record_id": cf.record_a_id,
                        "relevance_score": 0.91,
                        "match_reason": f"EvidenceX {cf.inconsistency_type} ({cf.severity})",
                    }
                )

    # 3. Search Entity Resolution Candidates if identity intent
    if wants_entities:
        applied_filters["targets"].append("entity_resolution")
        cands = (
            db.query(EntityResolutionCandidate)
            .filter(EntityResolutionCandidate.investigation_id == investigation_id)
            .all()
        )
        for c in cands:
            blob = f"{c.entity_a_value} {c.entity_b_value} {c.matching_methodology}".lower()
            if not explicit_identifiers or any(eid.lower() in blob for eid in explicit_identifiers):
                src = (c.source_records_json or [{}])[0]
                results.append(
                    {
                        "result_type": "ENTITY_CANDIDATE",
                        "id": c.id,
                        "title": f"Entity Link: {c.entity_a_value} <-> {c.entity_b_value}",
                        "excerpt": f"{c.matching_methodology} | Status: {c.verification_status}",
                        "source_filename": src.get("source_filename", "Cross-source"),
                        "location": src.get("location", c.verification_status),
                        "timestamp": None,
                        "evidence_id": src.get("evidence_id", ""),
                        "record_id": src.get("record_id", ""),
                        "relevance_score": round(c.similarity_score, 3),
                        "match_reason": f"Entity Resolution ({c.uncertainty})",
                    }
                )

    # 4. Always search EvidenceRecords with hybrid/entity/time filtering
    applied_filters["targets"].append("evidence_records")
    records = db.query(EvidenceRecord).filter(EvidenceRecord.investigation_id == investigation_id).all()
    mode = "transaction" if wants_txns else ("email" if wants_comms else ("entity" if explicit_identifiers else "hybrid"))
    rec_hits, _ = search_records(records, query=q_raw, mode=mode)
    rec_hits = rec_hits[:20]
    rec_map = {r.id: r for r in records}

    for hit in rec_hits:
        rec = rec_map.get(hit["record_id"])
        if not rec:
            continue
        blob = (rec.content or "").lower()
        if explicit_identifiers and not any(eid.lower() in blob for eid in explicit_identifiers):
            continue
        if wants_comms and not any(w in rec.source_filename.lower() for w in ("email", "chat", "eml")):
            continue
        if time_after_hour is not None:
            if not rec.timestamp_normalized or rec.timestamp_normalized.hour < time_after_hour:
                continue
        results.append(
            {
                "result_type": "EVIDENCE_RECORD",
                "id": hit["record_id"],
                "title": f"{hit['source_filename']} ({hit['page_or_row']})",
                "excerpt": hit["content"],
                "source_filename": hit["source_filename"],
                "location": hit["page_or_row"],
                "timestamp": hit["timestamp_raw"],
                "evidence_id": hit["evidence_id"],
                "record_id": hit["record_id"],
                "relevance_score": hit["similarity_score"],
                "match_reason": hit["match_reason"],
            }
        )

    # Also check TimelineEvents if time filter was specified and record search returned few
    if time_after_hour is not None:
        applied_filters["targets"].append("timeline_events")
        events = db.query(TimelineEvent).filter(TimelineEvent.investigation_id == investigation_id).all()
        for te in events:
            if te.normalized_timestamp and te.normalized_timestamp.hour >= time_after_hour:
                results.append(
                    {
                        "result_type": "TIMELINE_EVENT",
                        "id": te.id,
                        "title": f"[{te.event_category}] {te.source_filename} ({te.source_location})",
                        "excerpt": te.description,
                        "source_filename": te.source_filename,
                        "location": te.source_location,
                        "timestamp": te.original_timestamp,
                        "evidence_id": te.evidence_id,
                        "record_id": te.record_id,
                        "relevance_score": round(te.confidence_indicator, 3),
                        "match_reason": f"Timeline event at or after {time_after_hour:02d}:00",
                    }
                )

    # Deduplicate by (result_type, id) and sort by relevance
    deduped = []
    seen = set()
    for r in sorted(results, key=lambda x: -float(x.get("relevance_score", 0.0))):
        k = (r["result_type"], r["id"])
        if k not in seen:
            seen.add(k)
            deduped.append(r)

    intent_parts = []
    if wants_gaps:
        intent_parts.append("Evidence Gaps / Unconfirmed items")
    if wants_inconsistencies:
        intent_parts.append("Cross-source Inconsistencies")
    if wants_comms:
        intent_parts.append("Communications (Email/Chat)")
    if wants_txns:
        intent_parts.append("Transactions / Financial records")
    if explicit_identifiers:
        intent_parts.append(f"Identifiers: {', '.join(explicit_identifiers)}")
    if time_after_hour is not None:
        intent_parts.append(f"Events >= {time_after_hour:02d}:00")
    interpreted_intent = " | ".join(intent_parts) if intent_parts else "Hybrid semantic & entity evidence search"

    return {
        "investigation_id": investigation_id,
        "natural_query": q_raw,
        "interpreted_intent": interpreted_intent,
        "applied_filters": applied_filters,
        "results": deduped[:30],
    }
