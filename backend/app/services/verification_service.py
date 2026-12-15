"""ECVE (Evidence Confidence & Verification Engine) & Investigator Review Workflow."""

from datetime import datetime, timezone
import math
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
        info = rec.content[:320] + (f" [Entities: {ent_summary}]" if ent_summary else "")

        ecve_items.append(
            ECVEFinding(
                id=generate_id("FND"),
                investigation_id=investigation_id,
                ecve_level="OBSERVED_FACT",
                title=title,
                extracted_information=info,
                evidence_ids_json=[rec.evidence_id],
                source_filename=rec.source_filename,
                source_record_id=rec.id,
                page_or_timestamp=f"{rec.page_or_row}" + (f" | {rec.timestamp_raw}" if rec.timestamp_raw else ""),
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
                score_breakdown_json={"note": "Direct observation; no similarity scoring applied."},
                uncertainty_indicator="LOW_UNCERTAINTY",
                review_status="PENDING",
            )
        )

    # LEVEL 2: CORRELATED FINDINGS (semantic similarity, exact/fuzzy entity match, temporal proximity)
    for corr in correlations:
        ra: EvidenceRecord = corr["record_a"]
        rb: EvidenceRecord = corr["record_b"]
        score = corr["combined_score"]
        methods_str = ", ".join(corr["methods"])
        ent_desc = ", ".join(f"{m['type']}={m['value']}" for m in corr["entity_matches"][:4])

        breakdown = dict(corr["breakdown"])
        signals = [float(breakdown.get("semantic_E", 0.0) or 0.0), float(breakdown.get("entity_M", 0.0) or 0.0)]
        if breakdown.get("temporal_T") is not None:
            signals.append(float(breakdown["temporal_T"]))
        active_signals = sum(1 for s in signals if s >= 0.35)
        mean_sig = sum(signals) / len(signals)
        dispersion = math.sqrt(sum((s - mean_sig) ** 2 for s in signals) / len(signals))
        breakdown["signal_agreement_count"] = active_signals
        breakdown["signal_dispersion"] = round(dispersion, 4)

        if score >= 0.65 and active_signals >= 2:
            uncertainty = "LOW_UNCERTAINTY"
        elif score >= 0.44 or active_signals >= 2:
            uncertainty = "MODERATE_UNCERTAINTY"
        else:
            uncertainty = "HIGH_UNCERTAINTY"

        title = f"Potential cross-source link: {ra.source_filename} <-> {rb.source_filename}"
        info = (
            f"Record in '{ra.source_filename}' ({ra.page_or_row}) and record in '{rb.source_filename}' ({rb.page_or_row}) "
            f"exhibit algorithmic correlation (S={score:.2f}, active_signals={active_signals}/{len(signals)}). "
            + (f"Shared signals: {ent_desc}. " if ent_desc else "Linked via semantic phrasing similarity. ")
            + "Algorithmic score reflects textual/entity overlap only and requires investigator verification."
        )

        ecve_items.append(
            ECVEFinding(
                id=generate_id("FND"),
                investigation_id=investigation_id,
                ecve_level="CORRELATED_FINDING",
                title=title,
                extracted_information=info,
                evidence_ids_json=sorted({ra.evidence_id, rb.evidence_id}),
                source_filename=f"{ra.source_filename}, {rb.source_filename}",
                source_record_id=ra.id,
                page_or_timestamp=f"{ra.page_or_row} / {rb.page_or_row}",
                matching_methodology=methods_str,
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
                uncertainty_indicator=uncertainty,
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

        ecve_items.append(
            ECVEFinding(
                id=generate_id("FND"),
                investigation_id=investigation_id,
                ecve_level="INVESTIGATIVE_HYPOTHESIS",
                title=f"Review Hypothesis: {cf.title}",
                extracted_information=(
                    f"{cf.explanation} [Investigative prompt: Verify primary source records and institutional logs "
                    "to determine whether this discrepancy stems from benign operational variance or requires escalation.]"
                ),
                evidence_ids_json=ev_ids,
                source_filename=cf.record_a_source + (f", {cf.record_b_source}" if cf.record_b_source else ""),
                source_record_id=cf.record_a_id,
                page_or_timestamp=cf.record_a_location + (f" vs {cf.record_b_location}" if cf.record_b_location else ""),
                matching_methodology=f"EvidenceX synthesis ({cf.matching_methodology})",
                supporting_records_json=supp,
                algorithmic_score=None,
                score_breakdown_json={
                    "inconsistency_type": cf.inconsistency_type,
                    "review_priority": cf.severity,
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
                        title=f"Multi-source {theme_lbl.lower().replace('_', ' ')} cluster hypothesis ({len(comm_ev_ids)} files)",
                        extracted_information=(
                            f"Graph modularity clustering grouped {len(comm)} correlated records across {len(comm_ev_ids)} distinct evidence files "
                            f"(dominant AI theme: {theme_lbl}, p={theme_conf:.2f}; central hub record: {hub_supp.get('source_filename', 'N/A')} "
                            f"{hub_supp.get('location', '')}). Investigators should verify each chronological link before adopting this hypothesis."
                        ),
                        evidence_ids_json=comm_ev_ids,
                        source_filename="Multiple sources",
                        source_record_id=hub_id,
                        page_or_timestamp=f"Graph cluster ({len(comm)} nodes)",
                        matching_methodology=f"NetworkX modularity community + {theme_backend}",
                        supporting_records_json=comm_supp,
                        algorithmic_score=None,
                        score_breakdown_json={
                            "cluster_nodes": len(comm),
                            "cluster_files": len(comm_ev_ids),
                            "dominant_theme": theme_lbl,
                            "theme_confidence": theme_conf,
                            "note": "Multi-source graph cluster prompt for investigator review.",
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
