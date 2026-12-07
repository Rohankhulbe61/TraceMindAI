"""Investigation Readiness Assessment Service.

Computes an explainable investigation readiness status ('READY_FOR_REVIEW',
'REVIEW_RECOMMENDED', or 'SIGNIFICANT_EVIDENCE_GAPS') from evidence coverage,
open high-severity gaps, pending entity resolutions, timestamp completeness,
and human verification progress.
"""

from datetime import datetime, timezone
from typing import Any, Dict, List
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
from app.utils.security import generate_id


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
) -> ReadinessAssessment:
    """Evaluate and persist an explainable readiness assessment for the investigation."""
    total_files = len(evidence_files)
    total_findings = len(ecve_findings)
    reviewed_findings = sum(1 for f in ecve_findings if f.review_status != "PENDING")
    verified_ratio = (reviewed_findings / total_findings) if total_findings else 0.0

    open_gaps = [g for g in evidence_gaps if g.resolution_status in {"NEW", "UNDER_REVIEW", "INCONCLUSIVE"}]
    high_gaps = [g for g in open_gaps if g.severity == "HIGH"]
    pending_entities = [c for c in entity_candidates if c.verification_status == "PENDING"]
    open_inconsistencies = [cf for cf in consistency_findings if cf.review_status == "PENDING"]

    total_events = len(timeline_events)
    missing_ts_events = sum(1 for te in timeline_events if te.timestamp_status == "MISSING_TIMESTAMP")
    ts_completeness = ((total_events - missing_ts_events) / total_events) if total_events else 0.0

    # Transparent weighted readiness score (0-100)
    score = 100.0
    if total_files < 2:
        score -= 22.0
    score -= min(30.0, len(high_gaps) * 10.0)
    score -= min(18.0, max(0, len(open_gaps) - len(high_gaps)) * 3.0)
    score -= min(15.0, len(pending_entities) * 4.0)
    score -= min(12.0, len(open_inconsistencies) * 4.0)
    if total_findings > 0:
        score -= round((1.0 - verified_ratio) * 15.0, 1)
    if total_events > 0:
        score -= round((1.0 - ts_completeness) * 10.0, 1)
    score = max(0.0, min(100.0, round(score, 1)))

    if total_files == 0 or len(high_gaps) >= 2 or len(open_gaps) >= 5 or score < 55.0:
        level = "SIGNIFICANT_EVIDENCE_GAPS"
        label = "Significant evidence gaps"
    elif len(open_gaps) > 0 or len(pending_entities) > 0 or len(open_inconsistencies) > 0 or verified_ratio < 0.7 or score < 82.0:
        level = "REVIEW_RECOMMENDED"
        label = "Review recommended"
    else:
        level = "READY_FOR_REVIEW"
        label = "Ready for review"

    factors: Dict[str, Any] = {
        "evidence_files_count": total_files,
        "findings_total": total_findings,
        "findings_reviewed": reviewed_findings,
        "findings_verified_ratio": round(verified_ratio, 3),
        "open_gaps_count": len(open_gaps),
        "high_severity_open_gaps": len(high_gaps),
        "pending_entity_candidates": len(pending_entities),
        "pending_inconsistencies": len(open_inconsistencies),
        "timeline_events_total": total_events,
        "missing_timestamp_events": missing_ts_events,
        "timestamp_completeness_ratio": round(ts_completeness, 3),
    }

    explanation_parts = [
        f"Status '{label}' (score {score}/100) computed from {total_files} evidence file(s).",
        f"{len(open_gaps)} unresolved evidence gap(s) ({len(high_gaps)} high severity).",
        f"{len(pending_entities)} unconfirmed entity resolution candidate(s) and {len(open_inconsistencies)} unreviewed inconsistency flag(s).",
        f"{reviewed_findings}/{total_findings} ECVE finding(s) reviewed by an investigator.",
    ]
    if missing_ts_events:
        explanation_parts.append(f"{missing_ts_events}/{total_events} timeline event(s) lack complete timestamps.")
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
