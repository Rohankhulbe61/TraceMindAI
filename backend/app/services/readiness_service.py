"""Investigation Readiness Assessment Service.

Computes an explainable investigation readiness status ('READY_FOR_REVIEW',
'REVIEW_RECOMMENDED', or 'SIGNIFICANT_EVIDENCE_GAPS') using calibrated ML
regression/classification with feature attributions and forensic guardrails.
"""

from app.services.performance import timed
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from app.models.entities import (
    ConsistencyFinding,
    ECVEFinding,
    EntityResolutionCandidate,
    EvidenceFile,
    EvidenceGap,
    ReadinessAssessment,
    TimelineEvent,
)
from app.services.ai_models import predict_readiness_ml
from app.services.evidence_classification import classify_evidence_role
from app.utils.security import generate_id


@timed("compute_readiness_assessment")
def compute_readiness_assessment(
    db: Session,
    investigation_id: str,
    *,
    evidence_files: List[EvidenceFile],
    timeline_events: List[TimelineEvent],
    consistency_findings: List[ConsistencyFinding],
    ecve_findings: List[ECVEFinding],
    entity_candidates: List[EntityResolutionCandidate],
    evidence_gaps: List[EvidenceGap],
    structured_inputs: Optional[Dict[str, Any]] = None,
) -> ReadinessAssessment:
    """Evaluate and persist an explainable readiness assessment with strict methodological transparency."""
    incident_files = [ev for ev in evidence_files if classify_evidence_role(ev) == "INCIDENT_EVIDENCE"]
    total_files = len(incident_files)
    ecve_findings = [f for f in ecve_findings if f.review_status != "PENDING" or
                     (getattr(f, "score_breakdown_json", None) or {}).get("label") != "explained"]
    total_findings = len(ecve_findings)
    reviewed_findings = sum(1 for f in ecve_findings if f.review_status != "PENDING")
    verified_ratio = (reviewed_findings / total_findings) if total_findings else 0.0

    open_gaps = [g for g in evidence_gaps if g.resolution_status in {"NEW", "UNDER_REVIEW", "INCONCLUSIVE"}]
    high_gaps = [g for g in open_gaps if g.severity == "HIGH"]
    pending_entities = [c for c in entity_candidates if c.verification_status == "PENDING"]
    open_inconsistencies = [cf for cf in consistency_findings if cf.review_status == "PENDING"
                            and not (getattr(cf, "title", "") or "").startswith("RESOLVED_BY_CORRECTION")]

    total_events = len(timeline_events)
    missing_ts_events = sum(1 for te in timeline_events if te.timestamp_status == "MISSING_TIMESTAMP")
    ts_completeness = ((total_events - missing_ts_events) / total_events) if total_events else 0.0

    incident_ids = {ev.id for ev in incident_files}
    correlated_files = {
        eid
        for f in ecve_findings
        if f.ecve_level == "CORRELATED_FINDING"
        for eid in (f.evidence_ids_json or [])
        if eid in incident_ids
    }
    cross_file_corroboration = (len(correlated_files) / total_files) if total_files else 0.0

    # Normalized ML telemetry features in [0, 1]
    ml_features = {
        "file_coverage": min(1.0, total_files / 3.0) if total_files else 0.0,
        "verified_ratio": verified_ratio,
        "open_gap_ratio": min(1.0, len(open_gaps) / 6.0) if total_files else 1.0,
        "high_gap_density": min(1.0, len(high_gaps) / 3.0),
        "pending_entity_ratio": min(1.0, len(pending_entities) / 4.0),
        "pending_inconsistency_ratio": min(1.0, len(open_inconsistencies) / 4.0),
        "ts_completeness": ts_completeness,
        "cross_file_corroboration": min(1.0, cross_file_corroboration),
    }

    if structured_inputs:
        # WI-14: Structured-log readiness combines parse rate, entity resolution coverage,
        # clock-sync confidence, independent corroborating sources, meaningful open gaps, and review progress.
        parse_rate = float(structured_inputs.get("parse_success_rate", 1.0))
        ent_cov = float(structured_inputs.get("entity_resolution_coverage", 1.0))
        clk_conf = float(structured_inputs.get("clock_sync_confidence", 0.8))
        ind_sources = int(structured_inputs.get("independent_sources_count", 0))
        src_factor = min(1.0, ind_sources / 6.0)
        gap_factor = max(0.0, 1.0 - (len(open_gaps) / 20.0))
        ml_features["file_coverage"] = max(ml_features["file_coverage"], src_factor)
        ml_features["cross_file_corroboration"] = max(ml_features["cross_file_corroboration"], src_factor)
        ml_features["open_gap_ratio"] = min(1.0, len(open_gaps) / 20.0)
        ml_features["high_gap_density"] = min(1.0, len(high_gaps) / 10.0)
        ml_out = predict_readiness_ml(ml_features)
        det_score = (
            20.0 * parse_rate
            + 18.0 * ent_cov
            + 17.0 * clk_conf
            + 20.0 * src_factor
            + 15.0 * gap_factor
            + 10.0 * verified_ratio
        )
        score = round(min(99.0, max(10.0, 0.70 * det_score + 0.30 * float(ml_out["score"]))), 1)
    else:
        ml_out = predict_readiness_ml(ml_features)
        score = float(ml_out["score"])
    if total_files == 0:
        score = min(score, 18.0)

    # Apply strict forensic guardrails on top of ML readiness prediction
    level = ml_out["level"]
    uncapped = level
    if total_files == 0 or len(high_gaps) >= 2 or len(open_gaps) >= 5 or score < 55.0:
        level = "SIGNIFICANT_EVIDENCE_GAPS"
    elif (
        len(open_gaps) > 0
        or len(pending_entities) > 0
        or len(open_inconsistencies) > 0
        or verified_ratio < 0.7
        or score < 82.0
    ):
        if level == "READY_FOR_REVIEW":
            level = "REVIEW_RECOMMENDED"

    coverage = (structured_inputs or {}).get("schema_coverage")
    incomplete_schema = coverage is not None and min(coverage["event_share"], coverage["pair_share"]) < .60
    if incomplete_schema:
        level = "SIGNIFICANT_EVIDENCE_GAPS"
        score = min(score, 54.0)

    label_map = {
        "READY_FOR_REVIEW": "Ready for review",
        "REVIEW_RECOMMENDED": "Review recommended",
        "SIGNIFICANT_EVIDENCE_GAPS": "Significant evidence gaps",
    }
    label = label_map.get(level, "Review recommended")
    probs = ml_out.get("class_probabilities", {})

    technical_completeness = round(
        (
            (min(1.0, total_files / 3.0) if total_files else 0.0)
            + ts_completeness
            + min(1.0, cross_file_corroboration)
        )
        / 3.0,
        3,
    )

    factors: Dict[str, Any] = {
        "evidence_files_count": total_files,
        "incomplete_schema": int(incomplete_schema),
        "findings_total": total_findings,
        "findings_reviewed": reviewed_findings,
        "findings_verified_ratio": round(verified_ratio, 3),
        "human_review_completion_ratio": round(verified_ratio, 3),
        "technical_completeness_ratio": technical_completeness,
        "open_gaps_count": len(open_gaps),
        "high_severity_open_gaps": len(high_gaps),
        "pending_entity_candidates": len(pending_entities),
        "pending_inconsistencies": len(open_inconsistencies),
        "timeline_events_total": total_events,
        "missing_timestamp_events": missing_ts_events,
        "timestamp_completeness_ratio": round(ts_completeness, 3),
        "cross_file_corroboration_ratio": round(cross_file_corroboration, 3),
        "ml_predicted_score": round(score, 1),
        "ml_ready_probability": float(probs.get("READY_FOR_REVIEW", 0.0)),
        "ml_review_probability": float(probs.get("REVIEW_RECOMMENDED", 0.0)),
        "ml_gaps_probability": float(probs.get("SIGNIFICANT_EVIDENCE_GAPS", 0.0)),
    }
    if structured_inputs:
        factors["parse_success_rate"] = round(float(structured_inputs.get("parse_success_rate", 0.0)), 4)
        factors["entity_resolution_coverage"] = round(float(structured_inputs.get("entity_resolution_coverage", 0.0)), 4)
        factors["clock_sync_confidence"] = round(float(structured_inputs.get("clock_sync_confidence", 0.0)), 4)
        factors["independent_sources_count"] = int(structured_inputs.get("independent_sources_count", 0))
        factors["meaningful_open_gaps"] = len(open_gaps)
        factors["explainability_coverage"] = round(float(structured_inputs.get("explainability_coverage", 1.0)), 4)

    backend_id = str(ml_out.get("model_backend") or "linear-scoring-fallback")
    is_ml_backend = backend_id.startswith("sklearn")
    method_label = (
        f"ML-calibrated readiness score ({score}/100 via {backend_id})"
        if is_ml_backend
        else f"Deterministic weighted linear fallback ({score}/100 via {backend_id}; scikit-learn ML model unavailable)"
    )

    contribs = ml_out.get("contributions", {})
    top_neg = sorted(((k, v) for k, v in contribs.items() if v < -0.5), key=lambda x: x[1])[:3]
    attr_note = (
        " Top score risk drivers: " + ", ".join(f"{k} ({v:+.1f})" for k, v in top_neg) + "."
        if top_neg
        else ""
    )

    explanation_parts = [
        f"Status '{label}' — {method_label} computed from {total_files} incident evidence file(s) (excluding archive containers and documentation).",
        f"Technical evidence completeness: {round(technical_completeness * 100)}%; human review completion: {reviewed_findings}/{total_findings} ({round(verified_ratio * 100)}%).",
        f"{len(open_gaps)} unresolved evidence gap(s) ({len(high_gaps)} high severity).",
        f"{len(pending_entities)} unconfirmed entity resolution candidate(s) and {len(open_inconsistencies)} unreviewed inconsistency flag(s).{attr_note}",
    ]
    if missing_ts_events:
        explanation_parts.append(f"{missing_ts_events}/{total_events} incident timeline item(s) lack complete timestamps.")
    # Persist the prediction as a numeric factor for existing dashboard consumers.
    factors["uncapped_level_index"] = list(label_map).index(uncapped) if uncapped in label_map else 1
    explanation = " ".join(explanation_parts)

    existing = (
        db.query(ReadinessAssessment)
        .filter(ReadinessAssessment.investigation_id == investigation_id)
        .first()
    )
    now = datetime.now(timezone.utc)
    if existing:
        existing.readiness_level = level
        existing.readiness_label = label
        existing.readiness_score = score
        existing.factors_json = factors
        existing.explanation = explanation
        existing.computed_at = now
        db.flush()
        return existing

    rec = ReadinessAssessment(
        id=generate_id("RDY"),
        investigation_id=investigation_id,
        readiness_level=level,
        readiness_label=label,
        readiness_score=score,
        factors_json=factors,
        explanation=explanation,
        computed_at=now,
    )
    db.add(rec)
    db.flush()
    return rec
