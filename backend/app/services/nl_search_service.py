"""Natural Language Investigation Search Service.

Translates plain-English investigative questions into ML-routed multi-target
queries (neural semantic intent + LogisticRegression + spaCy NER) and ranks hits
via semantic cosine similarity across gaps, findings, ER links, timeline, and records.
"""

import re
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy.orm import Session

from app.models.entities import (
    ConsistencyFinding,
    EntityResolutionCandidate,
    EvidenceGap,
    EvidenceRecord,
    TimelineEvent,
)
from app.services.ai_models import NL_INTENT_EXEMPLARS, classify_domain_text
from app.services.correlation_service import search_records
from app.services.embedding_service import compute_cross_cosine_matrix
from app.services.entity_service import get_spacy_nlp

ACC_PAT = re.compile(r"\b(?:ACC|ACCT)[-_]?\d{3,14}\b", re.IGNORECASE)
TXN_PAT = re.compile(r"\b(?:TXN|UTR|REF|INV-TXN)[-_]?\d{3,12}\b", re.IGNORECASE)
EMAIL_PAT = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
IP_PAT = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
TIME_FILTER_PAT = re.compile(r"(after|since|before)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", re.IGNORECASE)


def _extract_query_entities(q_raw: str) -> Tuple[List[str], List[str]]:
    """Extract forensic IDs via regex plus named entities (PERSON/ORG/GPE) via spaCy NER."""
    acc_matches = [m.upper() for m in ACC_PAT.findall(q_raw)]
    txn_matches = [m.upper() for m in TXN_PAT.findall(q_raw)]
    email_matches = [m.lower() for m in EMAIL_PAT.findall(q_raw)]
    ip_matches = IP_PAT.findall(q_raw)
    explicit_ids = list(dict.fromkeys(acc_matches + txn_matches + email_matches + ip_matches))

    nlp_names: List[str] = []
    nlp, _ = get_spacy_nlp()
    if nlp is not None and nlp.has_pipe("ner"):
        doc = nlp(q_raw[:500])
        for ent in doc.ents:
            if ent.label_ in {"PERSON", "ORG", "GPE"}:
                val = ent.text.strip()
                if len(val) >= 3 and val.lower() not in {x.lower() for x in explicit_ids}:
                    nlp_names.append(val)
    return explicit_ids, list(dict.fromkeys(nlp_names))


def _parse_time_filter(q_low: str) -> Tuple[Optional[str], Optional[int]]:
    tm = TIME_FILTER_PAT.search(q_low)
    if not tm:
        return None, None
    op = tm.group(1).lower()
    hour = int(tm.group(2))
    ampm = (tm.group(4) or "").lower()
    if ampm == "pm" and hour < 12:
        hour += 12
    elif ampm == "am" and hour == 12:
        hour = 0
    return ("before" if op == "before" else "after"), min(23, max(0, hour))


def execute_natural_language_search(
    db: Session,
    investigation_id: str,
    natural_query: str,
) -> Dict[str, Any]:
    """Route NL intent via ML classifier + spaCy NER and semantically rank cross-table results."""
    q_raw = (natural_query or "").strip()
    q_low = q_raw.lower()

    explicit_identifiers, named_entities = _extract_query_entities(q_raw)
    anchor_terms = explicit_identifiers + named_entities
    time_op, time_hour = _parse_time_filter(q_low)

    # ML intent classification (SentenceTransformer prototypes + calibrated LogisticRegression)
    top_intent, top_conf, intent_probs, intent_backend = classify_domain_text(
        "nl_search_intent", NL_INTENT_EXEMPLARS, q_raw
    )

    wants_gaps = (
        intent_probs.get("EVIDENCE_GAPS", 0.0) >= 0.24
        or any(w in q_low for w in ("gap", "missing", "unconfirmed", "not confirmed", "without confirmation", "uncorroborated", "proof"))
    )
    wants_inconsistencies = (
        intent_probs.get("CONSISTENCY_FINDINGS", 0.0) >= 0.24
        or any(w in q_low for w in ("inconsisten", "mismatch", "discrepancy", "conflict", "contradict", "disagree", "amount"))
    )
    wants_entities = (
        intent_probs.get("ENTITY_RESOLUTION", 0.0) >= 0.24
        or any(w in q_low for w in ("entity", "identity", "alias", "same person", "resolved", "unresolved", "link"))
    )
    wants_comms = (
        intent_probs.get("COMMUNICATIONS", 0.0) >= 0.28
        or any(w in q_low for w in ("email", "chat", "communication", "message", "sent"))
    )
    wants_txns = (
        intent_probs.get("TRANSACTIONS", 0.0) >= 0.28
        or any(w in q_low for w in ("transaction", "transfer", "payment", "disbursement", "utr", "txn", "money"))
    )
    wants_timeline = (
        time_hour is not None
        or intent_probs.get("TIMELINE_EVENTS", 0.0) >= 0.26
        or any(w in q_low for w in ("timeline", "chronolog", "sequence", "when", "order"))
    )

    applied_filters: Dict[str, Any] = {
        "identifiers": explicit_identifiers,
        "nlp_entities": named_entities,
        "time_filter": f"{time_op} {time_hour:02d}:00" if time_hour is not None else None,
        "after_hour": time_hour if time_op == "after" else None,
        "top_ml_intent": top_intent,
        "intent_confidence": top_conf,
        "intent_backend": intent_backend,
        "intent_scores": intent_probs,
        "targets": [],
    }

    results: List[Dict[str, Any]] = []

    # 1. Search Evidence Gaps with semantic similarity ranking
    if wants_gaps or explicit_identifiers or (not wants_comms and not wants_inconsistencies and not wants_entities):
        gaps = db.query(EvidenceGap).filter(EvidenceGap.investigation_id == investigation_id).all()
        if gaps and (wants_gaps or explicit_identifiers or named_entities):
            applied_filters["targets"].append("evidence_gaps")
            gap_texts = [f"{g.gap_category} {g.title}. {g.description}" for g in gaps]
            gap_sims, _ = compute_cross_cosine_matrix([q_raw], gap_texts)
            for idx, g in enumerate(gaps):
                blob = f"{g.title} {g.description} {g.gap_category} {g.related_entities_json}".lower()
                id_ok = not explicit_identifiers or any(eid.lower() in blob for eid in explicit_identifiers)
                ent_bonus = 0.25 if any(t.lower() in blob for t in anchor_terms) else 0.0
                sem_s = float(gap_sims[0][idx])
                if id_ok and (sem_s >= 0.18 or ent_bonus > 0 or wants_gaps):
                    src = (g.supporting_sources_json or [{}])[0]
                    rel_score = min(0.99, max(0.35, 0.65 * sem_s + 0.35 * g.confidence_indicator + ent_bonus))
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
                            "relevance_score": round(rel_score, 3),
                            "match_reason": f"AI gap match (sem={sem_s:.2f}, {g.gap_category})",
                        }
                    )

    # 2. Search Consistency Findings with semantic similarity ranking
    if wants_inconsistencies:
        applied_filters["targets"].append("consistency_findings")
        cfs = db.query(ConsistencyFinding).filter(ConsistencyFinding.investigation_id == investigation_id).all()
        if cfs:
            cf_texts = [f"{cf.inconsistency_type} {cf.title}. {cf.explanation}" for cf in cfs]
            cf_sims, _ = compute_cross_cosine_matrix([q_raw], cf_texts)
            for idx, cf in enumerate(cfs):
                blob = f"{cf.title} {cf.explanation} {cf.inconsistency_type} {cf.record_a_summary} {cf.record_b_summary or ''}".lower()
                id_ok = not explicit_identifiers or any(eid.lower() in blob for eid in explicit_identifiers)
                sem_s = float(cf_sims[0][idx])
                ent_bonus = 0.22 if any(t.lower() in blob for t in anchor_terms) else 0.0
                if id_ok and (sem_s >= 0.16 or ent_bonus > 0 or "amount" not in q_low or cf.inconsistency_type == "TRANSACTION_MISMATCH"):
                    rel_score = min(0.99, max(0.45, 0.70 * sem_s + 0.30 + ent_bonus))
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
                            "relevance_score": round(rel_score, 3),
                            "match_reason": f"EvidenceX {cf.inconsistency_type} (sem={sem_s:.2f}, {cf.severity})",
                        }
                    )

    # 3. Search Entity Resolution Candidates with semantic similarity ranking
    if wants_entities:
        applied_filters["targets"].append("entity_resolution")
        cands = (
            db.query(EntityResolutionCandidate)
            .filter(EntityResolutionCandidate.investigation_id == investigation_id)
            .all()
        )
        if cands:
            cand_texts = [f"{c.entity_a_value} {c.entity_b_value} {c.matching_methodology}" for c in cands]
            cand_sims, _ = compute_cross_cosine_matrix([q_raw], cand_texts)
            for idx, c in enumerate(cands):
                blob = f"{c.entity_a_value} {c.entity_b_value} {c.matching_methodology}".lower()
                if not explicit_identifiers or any(eid.lower() in blob for eid in explicit_identifiers):
                    src = (c.source_records_json or [{}])[0]
                    sem_s = float(cand_sims[0][idx])
                    rel_score = min(0.99, 0.55 * c.similarity_score + 0.45 * sem_s)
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
                            "relevance_score": round(rel_score, 3),
                            "match_reason": f"ML Entity Resolution (S={c.similarity_score:.2f}, sem={sem_s:.2f})",
                        }
                    )

    # 4. Always search EvidenceRecords with neural semantic + entity + time filtering
    applied_filters["targets"].append("evidence_records")
    records = db.query(EvidenceRecord).filter(EvidenceRecord.investigation_id == investigation_id).all()
    mode = "transaction" if wants_txns and explicit_identifiers else ("email" if wants_comms and explicit_identifiers else ("entity" if explicit_identifiers else "hybrid"))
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
        if wants_comms and not explicit_identifiers and not any(w in rec.source_filename.lower() for w in ("email", "chat", "eml")):
            continue
        if time_hour is not None:
            if not rec.timestamp_normalized:
                continue
            if time_op == "after" and rec.timestamp_normalized.hour < time_hour:
                continue
            if time_op == "before" and rec.timestamp_normalized.hour >= time_hour:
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

    # 5. Search TimelineEvents if timeline intent or time filter is active
    if wants_timeline:
        applied_filters["targets"].append("timeline_events")
        events = db.query(TimelineEvent).filter(TimelineEvent.investigation_id == investigation_id).all()
        if events:
            evt_texts = [f"{te.event_category} {te.description}" for te in events]
            evt_sims, _ = compute_cross_cosine_matrix([q_raw], evt_texts)
            for idx, te in enumerate(events):
                if time_hour is not None:
                    if not te.normalized_timestamp:
                        continue
                    if time_op == "after" and te.normalized_timestamp.hour < time_hour:
                        continue
                    if time_op == "before" and te.normalized_timestamp.hour >= time_hour:
                        continue
                sem_s = float(evt_sims[0][idx])
                blob = (te.description or "").lower()
                ent_bonus = 0.25 if any(t.lower() in blob for t in anchor_terms) else 0.0
                if time_hour is not None or sem_s >= 0.24 or ent_bonus > 0:
                    rel_score = min(0.99, 0.55 * sem_s + 0.45 * te.confidence_indicator + ent_bonus)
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
                            "relevance_score": round(rel_score, 3),
                            "match_reason": (
                                f"Timeline event {time_op} {time_hour:02d}:00 (sem={sem_s:.2f})"
                                if time_hour is not None
                                else f"AI timeline match (sem={sem_s:.2f})"
                            ),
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

    intent_parts = [f"ML Intent: {top_intent} ({top_conf:.2f}, {intent_backend})"]
    if wants_gaps:
        intent_parts.append("Evidence Gaps")
    if wants_inconsistencies:
        intent_parts.append("Cross-source Inconsistencies")
    if wants_entities:
        intent_parts.append("Entity Resolution")
    if wants_comms:
        intent_parts.append("Communications")
    if wants_txns:
        intent_parts.append("Transactions")
    if anchor_terms:
        intent_parts.append(f"Entities: {', '.join(anchor_terms)}")
    if time_hour is not None:
        intent_parts.append(f"Time {time_op} {time_hour:02d}:00")
    interpreted_intent = " | ".join(intent_parts)

    return {
        "investigation_id": investigation_id,
        "natural_query": q_raw,
        "interpreted_intent": interpreted_intent,
        "applied_filters": applied_filters,
        "results": deduped[:30],
    }
