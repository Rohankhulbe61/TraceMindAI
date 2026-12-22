"""ECVE (Evidence Confidence & Verification Engine) & Investigator Review Workflow."""

from app.services.performance import timed
from datetime import datetime, timezone
import math
import re
from difflib import SequenceMatcher
from typing import Any, Dict, List

from fastapi import HTTPException, status
import networkx as nx
from sqlalchemy.orm import Session

from app.models.entities import (
    ConsistencyFinding,
    ECVEFinding,
    EvidenceRecord,
    ReviewAuditLog,
    TimelineEvent,
)
from app.schemas.schemas import ReviewActionRequest
from app.services.ai_models import CHRONOTRACE_EXEMPLARS, classify_domain_text
from app.services.provenance_service import log_provenance_event
from app.utils.security import generate_id


def _source_dependency(a: EvidenceRecord, b: EvidenceRecord) -> str:
    """Text overlap can suggest copying. Distinct files alone cannot prove independence."""
    if a.evidence_id == b.evidence_id:
        return "SAME_EVIDENCE_FILE"
    normalize = lambda text: re.sub(r"\W+", " ", (text or "").casefold()).strip()
    left, right = normalize(a.content), normalize(b.content)
    if min(len(left), len(right)) >= 20 and SequenceMatcher(None, left, right, autojunk=False).ratio() >= .90:
        return "POSSIBLY_DERIVED_OR_DUPLICATED"
    return "INDEPENDENCE_UNVERIFIED"


@timed("build_ecve_findings")
def build_ecve_findings(
    investigation_id: str,
    records: List[EvidenceRecord],
    correlations: List[Dict[str, Any]],
    timeline_events: List[TimelineEvent],
    consistency_findings: List[ConsistencyFinding],
) -> List[ECVEFinding]:
    """Classify extracted outputs into ECVE Levels 1, 2, and 3 with full source provenance."""
    ecve_items: List[ECVEFinding] = []

    # LEVEL 1: OBSERVED FACTS (directly extracted from uploaded evidence, no inference)
    for rec in records:
        ents = rec.entities_json or []
        # Include records containing key forensic identifiers, amounts, or timestamps
        has_key_data = bool(ents) or bool(rec.timestamp_raw)
        if not has_key_data:
            continue
        ent_summary = ", ".join(f"{e['entity_type']}: {e['value']}" for e in ents[:5])
        title = f"Observed record from {rec.source_filename} ({rec.page_or_row})"
        explicit_excerpt = rec.content[:320]
        info = f"Explicit source statement: \"{explicit_excerpt}\"" + (
            f" | Machine-extracted entities (verify against source): {ent_summary}" if ent_summary else ""
        )
        ev_quality = "DATED_UTC" if rec.timestamp_normalized else ("PARTIAL_TIMESTAMP" if rec.timestamp_raw else "UNDATED_TEXT")

        ecve_items.append(
            ECVEFinding(
                id=generate_id("FND"),
                investigation_id=investigation_id,
                ecve_level="OBSERVED_FACT",
                title=(title or "")[:255],
                extracted_information=info,
                evidence_ids_json=[rec.evidence_id],
                source_filename=(rec.source_filename or "")[:255],
                source_record_id=rec.id,
                page_or_timestamp=(f"{rec.page_or_row}" + (f" | {rec.timestamp_raw}" if rec.timestamp_raw else ""))[:128],
                matching_methodology="Direct extraction from working evidence copy",
                supporting_records_json=[
                    {
                        "record_id": rec.id,
                        "evidence_id": rec.evidence_id,
                        "source_filename": rec.source_filename,
                        "location": rec.page_or_row,
                        "excerpt": rec.content[:260],
                    }
                ],
                algorithmic_score=None,
                score_breakdown_json={
                    "tier": "LEVEL_1_OBSERVED_FACT",
                    "explicit_statement": explicit_excerpt,
                    "machine_extracted_entities": [
                        {
                            "entity_type": e.get("entity_type"),
                            "value": e.get("value"),
                            "method": e.get("extraction_method", "ner"),
                        }
                        for e in ents[:8]
                    ],
                    "evidence_quality": ev_quality,
                    "correlation_strength": None,
                    "note": "Direct observation only; machine-extracted entities are separated from verbatim text and require source verification.",
                },
                uncertainty_indicator="LOW_UNCERTAINTY" if rec.timestamp_normalized else "MODERATE_UNCERTAINTY",
                review_status="PENDING",
            )
        )

    # LEVEL 2: CORRELATED FINDINGS (semantic similarity, exact/fuzzy entity match, temporal proximity)
    for corr in correlations:
        ra: EvidenceRecord = corr["record_a"]
        rb: EvidenceRecord = corr["record_b"]
        score = float(corr["combined_score"])
        methods_str = ", ".join(corr["methods"])
        ent_desc = ", ".join(f"{m['type']}={m['value']}" for m in corr["entity_matches"][:4])

        breakdown = dict(corr["breakdown"])
        sem_val = float(breakdown.get("semantic_E", 0.0) or 0.0)
        ent_val = float(breakdown.get("entity_M", 0.0) or 0.0)
        temp_val = breakdown.get("temporal_T")
        signals = [sem_val, ent_val]
        active_list: List[str] = []
        if sem_val >= 0.40:
            active_list.append(f"semantic_E={sem_val:.2f}")
        if ent_val >= 0.35:
            active_list.append(f"entity_M={ent_val:.2f}")
        if temp_val is not None:
            t_float = float(temp_val)
            signals.append(t_float)
            if t_float >= 0.45:
                active_list.append(f"temporal_T={t_float:.2f}")

        active_signals = len(active_list)
        mean_sig = sum(signals) / len(signals)
        dispersion = math.sqrt(sum((s - mean_sig) ** 2 for s in signals) / len(signals))

        # Strict uncertainty & strength calibration:
        # Low overlap (e.g. S=0.39), single active signal, OR temporal-only match without entity anchor
        # and semantic < 0.65 must remain WEAK_SINGLE_SIGNAL / HIGH_UNCERTAINTY.
        if active_signals <= 1 or score < 0.45 or (ent_val == 0.0 and sem_val < 0.65):
            correlation_strength = "WEAK_SINGLE_SIGNAL"
            uncertainty = "HIGH_UNCERTAINTY"
            strength_label = "Weak single-signal or low-overlap indicator without entity anchor (NOT strong corroboration)"
        elif score >= 0.68 and active_signals >= 2 and ent_val >= 0.35 and sem_val >= 0.55:
            correlation_strength = "STRONG_CORROBORATION"
            uncertainty = "LOW_UNCERTAINTY"
            strength_label = "Strong multi-signal overlap requiring independent source verification"
        else:
            correlation_strength = "MODERATE_CORROBORATION"
            uncertainty = "MODERATE_UNCERTAINTY"
            strength_label = "Moderate multi-signal overlap requiring review"

        if ra.timestamp_normalized and rb.timestamp_normalized:
            ev_quality = "BOTH_DATED_UTC"
        elif ra.timestamp_normalized or rb.timestamp_normalized:
            ev_quality = "PARTIAL_TIMESTAMPS"
        else:
            ev_quality = "UNDATED_RECORDS"

        breakdown["signal_agreement_count"] = active_signals
        breakdown["active_signals"] = active_list
        breakdown["signal_dispersion"] = round(dispersion, 4)
        breakdown["correlation_strength"] = correlation_strength
        breakdown["source_dependency"] = _source_dependency(ra, rb)
        breakdown["independent_corroboration_verified"] = False
        breakdown["evidence_quality"] = ev_quality
        breakdown["confidence_formula"] = (
            "Weighted overlap S = wE*E + wM*M + wT*T; uncertainty reflects active signal agreement "
            "(<=1 signal or S<0.45 => HIGH_UNCERTAINTY). Algorithmic score is NOT probability of truth."
        )

        title = f"Potential cross-source link: {ra.source_filename} <-> {rb.source_filename}"
        info = (
            f"Record in '{ra.source_filename}' ({ra.page_or_row}) and record in '{rb.source_filename}' ({rb.page_or_row}) "
            f"show {strength_label} (overlap S={score:.2f}, active_signals={active_signals}/{len(signals)} "
            f"[{', '.join(active_list) or 'sub-threshold signals'}], evidence_quality={ev_quality}). "
            + (f"Shared signals: {ent_desc}. " if ent_desc else "Linked via semantic phrasing similarity. ")
            + "Overlap metric reflects feature similarity only — not probability of truth or guilt — and requires investigator verification."
        )

        ecve_items.append(
            ECVEFinding(
                id=generate_id("FND"),
                investigation_id=investigation_id,
                ecve_level="CORRELATED_FINDING",
                title=(title or "")[:255],
                extracted_information=info,
                evidence_ids_json=sorted({ra.evidence_id, rb.evidence_id}),
                source_filename=f"{ra.source_filename}, {rb.source_filename}"[:255],
                source_record_id=ra.id,
                page_or_timestamp=f"{ra.page_or_row} / {rb.page_or_row}"[:128],
                matching_methodology=(methods_str or "")[:255],
                supporting_records_json=[
                    {
                        "record_id": ra.id,
                        "evidence_id": ra.evidence_id,
                        "source_filename": ra.source_filename,
                        "location": ra.page_or_row,
                        "timestamp": ra.timestamp_raw,
                        "excerpt": ra.content[:240],
                    },
                    {
                        "record_id": rb.id,
                        "evidence_id": rb.evidence_id,
                        "source_filename": rb.source_filename,
                        "location": rb.page_or_row,
                        "timestamp": rb.timestamp_raw,
                        "excerpt": rb.content[:240],
                    },
                ],
                algorithmic_score=score,
                score_breakdown_json=breakdown,
                uncertainty_indicator=(uncertainty or "")[:64],
                review_status="PENDING",
            )
        )

    # LEVEL 3: INVESTIGATIVE HYPOTHESES (EvidenceX discrepancies + NetworkX graph community synthesis)
    for cf in consistency_findings:
        supp = [
            {
                "record_id": cf.record_a_id,
                "evidence_id": cf.record_a_evidence_id,
                "source_filename": cf.record_a_source,
                "location": cf.record_a_location,
                "excerpt": cf.record_a_summary[:240],
            }
        ]
        ev_ids = [cf.record_a_evidence_id]
        if cf.record_b_id and cf.record_b_evidence_id:
            supp.append(
                {
                    "record_id": cf.record_b_id,
                    "evidence_id": cf.record_b_evidence_id,
                    "source_filename": cf.record_b_source,
                    "location": cf.record_b_location,
                    "excerpt": (cf.record_b_summary or "")[:240],
                }
            )
            if cf.record_b_evidence_id not in ev_ids:
                ev_ids.append(cf.record_b_evidence_id)

        if cf.inconsistency_type == "CONFLICTING_STATEMENTS":
            counter_ev = (
                f"Alternative/counter context: '{cf.record_a_source}' reflects employee perspective while '{cf.record_b_source or 'log'}' "
                "reflects system authentication telemetry; apparent conflict could reflect credential compromise without user knowledge or unrecognized VPN/session reuse."
            )
            assumptions = [
                "Unverified assumption: Both records refer to the same user session or incident window.",
                "Unverified assumption: System IP/location metadata accurately reflects physical/network origin.",
            ]
        elif cf.inconsistency_type == "ENTITY_MISMATCH":
            counter_ev = (
                "Alternative/counter context: IP geolocation is only an investigative indicator requiring verification "
                "(e.g., VPN, carrier NAT, mobile handoff, or proxy relay) and is never proof of physical location or actor identity."
            )
            assumptions = [
                "Unverified assumption: Logged IP geolocation reflects distinct endpoints rather than VPN/proxy routing or ISP NAT.",
            ]
        elif cf.inconsistency_type == "TIMESTAMP_MISMATCH":
            counter_ev = (
                "Alternative/counter context: Differences may result from informal human time recall ('approximately'), clock skew, or timezone omission."
            )
            assumptions = [
                "Unverified assumption: Both sources captured the same underlying event.",
            ]
        else:
            counter_ev = (
                "Alternative/counter context: Omitted headers, query details, or summary items frequently stem from export redaction or manual reporting condensation rather than tampering."
            )
            assumptions = [
                "Unverified assumption: Missing log or header fields existed in upstream mail/server systems prior to collection.",
            ]

        ecve_items.append(
            ECVEFinding(
                id=generate_id("FND"),
                investigation_id=investigation_id,
                ecve_level="INVESTIGATIVE_HYPOTHESIS",
                title=f"Review Hypothesis: {cf.title}"[:255],
                extracted_information=(
                    f"Supporting evidence ({cf.record_a_source}"
                    + (f" vs {cf.record_b_source}" if cf.record_b_source else "")
                    + f"): {cf.explanation} {counter_ev} "
                    + " ".join(f"[{a}]" for a in assumptions)
                    + " Hypothesis for investigator examination only — no factual certainty or guilt probability is assigned."
                ),
                evidence_ids_json=ev_ids,
                source_filename=(cf.record_a_source + (f", {cf.record_b_source}" if cf.record_b_source else ""))[:255],
                source_record_id=cf.record_a_id,
                page_or_timestamp=(cf.record_a_location + (f" vs {cf.record_b_location}" if cf.record_b_location else ""))[:128],
                matching_methodology=f"EvidenceX synthesis ({cf.matching_methodology})"[:255],
                supporting_records_json=supp,
                algorithmic_score=None,
                score_breakdown_json={
                    "inconsistency_type": cf.inconsistency_type,
                    "review_priority": cf.severity,
                    "supporting_evidence": [f"{s['source_filename']} ({s['location']})" for s in supp],
                    "contradicting_or_alternative_evidence": [counter_ev],
                    "unverified_assumptions": assumptions,
                    "guilt_probability_assigned": False,
                    "note": "Investigative hypothesis for human examination; not a factual or legal determination.",
                },
                uncertainty_indicator="REQUIRES_CORROBORATION",
                review_status="PENDING",
            )
        )

    # Graph community & centrality synthesis across correlated findings
    corr_findings = [f for f in ecve_items if f.ecve_level == "CORRELATED_FINDING"]
    if corr_findings:
        G = nx.Graph()
        supp_by_rec: Dict[str, Dict[str, Any]] = {}
        for f in corr_findings:
            srs = f.supporting_records_json or []
            if len(srs) >= 2:
                ra_id, rb_id = srs[0]["record_id"], srs[1]["record_id"]
                supp_by_rec[ra_id] = srs[0]
                supp_by_rec[rb_id] = srs[1]
                G.add_node(ra_id, evidence_id=srs[0]["evidence_id"])
                G.add_node(rb_id, evidence_id=srs[1]["evidence_id"])
                G.add_edge(ra_id, rb_id, weight=float(f.algorithmic_score or 0.5))

        if G.number_of_edges() >= 2:
            if G.number_of_nodes() >= 4:
                communities = [set(c) for c in nx.community.greedy_modularity_communities(G, weight="weight")]
            else:
                communities = [set(c) for c in nx.connected_components(G)]

            centrality = nx.degree_centrality(G)
            communities.sort(key=lambda c: -len(c))
            emitted_clusters = 0
            for comm in communities:
                comm_ev_ids = sorted({G.nodes[nid]["evidence_id"] for nid in comm if "evidence_id" in G.nodes[nid]})
                if len(comm_ev_ids) < 2 or len(comm) < 3:
                    continue
                if emitted_clusters >= 3:
                    break
                hub_id = max(comm, key=lambda nid: centrality.get(nid, 0.0))
                hub_supp = supp_by_rec.get(hub_id, {})
                comm_supp = [supp_by_rec[nid] for nid in sorted(comm, key=lambda x: -centrality.get(x, 0.0)) if nid in supp_by_rec][:6]
                comm_text = " ".join(s.get("excerpt", "") for s in comm_supp)
                theme_lbl, theme_conf, _, theme_backend = classify_domain_text(
                    "chronotrace_category", CHRONOTRACE_EXEMPLARS, comm_text
                )
                emitted_clusters += 1
                ecve_items.append(
                    ECVEFinding(
                        id=generate_id("FND"),
                        investigation_id=investigation_id,
                        ecve_level="INVESTIGATIVE_HYPOTHESIS",
                        title=f"Multi-source {theme_lbl.lower().replace('_', ' ')} cluster hypothesis ({len(comm_ev_ids)} files)"[:255],
                        extracted_information=(
                            f"Graph modularity clustering grouped {len(comm)} correlated records across {len(comm_ev_ids)} distinct evidence files "
                            f"(dominant topic classification: {theme_lbl}, theme_fit={theme_conf:.2f}; central hub record: {hub_supp.get('source_filename', 'N/A')} "
                            f"{hub_supp.get('location', '')}). [Unverified assumption: Co-occurring records in the same cluster belong to a single causal episode "
                            "until verified by an investigator.] Hypothesis only; no guilt probability assigned."
                        ),
                        evidence_ids_json=comm_ev_ids,
                        source_filename="Multiple sources",
                        source_record_id=hub_id,
                        page_or_timestamp=f"Graph cluster ({len(comm)} nodes)"[:128],
                        matching_methodology=f"NetworkX modularity community + {theme_backend}"[:255],
                        supporting_records_json=comm_supp,
                        algorithmic_score=None,
                        score_breakdown_json={
                            "cluster_nodes": len(comm),
                            "cluster_files": len(comm_ev_ids),
                            "dominant_theme": theme_lbl,
                            "theme_confidence": theme_conf,
                            "supporting_evidence": [f"{s.get('source_filename')} ({s.get('location')})" for s in comm_supp],
                            "contradicting_or_alternative_evidence": [
                                "Individual cluster edges may represent coincidental keyword/temporal overlap across routine activity."
                            ],
                            "unverified_assumptions": [
                                "Assumes algorithmic cluster proximity corresponds to a connected operational sequence."
                            ],
                            "guilt_probability_assigned": False,
                            "note": "Multi-source graph cluster prompt for investigator review; not a factual conclusion.",
                        },
                        uncertainty_indicator="REQUIRES_CORROBORATION",
                        review_status="PENDING",
                    )
                )

    return ecve_items


def apply_review_action(
    db: Session,
    finding_id: str,
    payload: ReviewActionRequest,
) -> Dict[str, Any]:
    """Persist human verification decision and append an immutable ReviewAuditLog entry."""
    now = datetime.now(timezone.utc)
    target_type = payload.target_type

    if target_type == "ECVE_FINDING":
        item = db.query(ECVEFinding).filter(ECVEFinding.id == finding_id).first()
        if not item:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ECVE finding not found.")
        prev_status = item.review_status
        item.review_status = payload.review_status
        item.reviewer_notes = payload.reviewer_notes
        item.reviewed_at = now
        inv_id = item.investigation_id
    elif target_type == "CONSISTENCY_FINDING":
        item = db.query(ConsistencyFinding).filter(ConsistencyFinding.id == finding_id).first()
        if not item:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Consistency finding not found.")
        prev_status = item.review_status
        item.review_status = payload.review_status
        item.reviewer_notes = payload.reviewer_notes
        inv_id = item.investigation_id
    else:
        item = db.query(TimelineEvent).filter(TimelineEvent.id == finding_id).first()
        if not item:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Timeline event not found.")
        prev_status = item.review_status
        item.review_status = payload.review_status
        inv_id = item.investigation_id

    audit = ReviewAuditLog(
        id=generate_id("AUD"),
        investigation_id=inv_id,
        target_type=target_type,
        target_id=finding_id,
        previous_status=prev_status,
        new_status=payload.review_status,
        notes=payload.reviewer_notes,
        reviewer=payload.reviewer,
        created_at=now,
    )
    db.add(audit)
    log_provenance_event(
        db,
        investigation_id=inv_id,
        evidence_id=getattr(item, "evidence_id", None) or getattr(item, "record_a_evidence_id", None),
        action_type="FINDING_VERIFIED",
        title=f"Investigator marked {target_type} {finding_id} as {payload.review_status}",
        integrity_status="N/A",
        actor=payload.reviewer,
        details={
            "target_type": target_type,
            "target_id": finding_id,
            "previous_status": prev_status,
            "new_status": payload.review_status,
            "notes": payload.reviewer_notes,
        },
    )
    db.commit()
    db.refresh(item)
    db.refresh(audit)

    return {"updated_id": finding_id, "target_type": target_type, "review_status": payload.review_status, "audit_id": audit.id}
