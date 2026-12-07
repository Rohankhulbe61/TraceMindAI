"""Investigation Narrative Builder Service.

Generates an editable, source-linked investigative summary organized by evidence category
while strictly separating Observed Facts, Algorithmic Correlations, Investigative Hypotheses,
and Unresolved Evidence Gaps. Never alters source evidence or fabricates missing events.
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
    EvidenceRecord,
    ExtractedEntity,
    Investigation,
    InvestigationNarrative,
    TimelineEvent,
)
from app.utils.security import generate_id


def build_investigation_narrative(
    db: Session,
    investigation: Investigation,
    *,
    evidence_files: List[EvidenceFile],
    records: List[EvidenceRecord],
    entities: List[ExtractedEntity],
    timeline_events: List[TimelineEvent],
    consistency_findings: List[ConsistencyFinding],
    ecve_findings: List[ECVEFinding],
    entity_candidates: List[EntityResolutionCandidate],
    evidence_gaps: List[EvidenceGap],
    overwrite_user_summary: bool = False,
) -> InvestigationNarrative:
    """Synthesize or refresh an evidence-linked narrative without altering source records."""
    ev_map = {e.id: e for e in evidence_files}

    # Organize sections with explicit citations
    communications: List[Dict[str, Any]] = []
    system_activities: List[Dict[str, Any]] = []
    transactions: List[Dict[str, Any]] = []

    for rec in records:
        ev = ev_map.get(rec.evidence_id)
        fname = (rec.source_filename or "").lower()
        txt = (rec.content or "").lower()
        cite = {
            "evidence_id": rec.evidence_id,
            "record_id": rec.id,
            "source_filename": rec.source_filename,
            "location": rec.page_or_row,
            "timestamp": rec.timestamp_raw or "Timestamp missing",
            "statement": rec.content[:260],
        }
        if (ev and ev.file_format == "EML") or "chat" in fname or "email" in fname:
            if len(communications) < 15:
                communications.append(cite)
        elif any(k in txt for k in ("txn", "utr", "transfer", "payment", "inr", "₹", "disbursement")):
            if len(transactions) < 15:
                transactions.append(cite)
        elif "log" in fname or "auth" in fname or any(k in txt for k in ("login", "ip", "session", "http", "otp", "mfa")):
            if len(system_activities) < 15:
                system_activities.append(cite)

    # Unique entities summary
    ent_summary_map: Dict[tuple, Dict[str, Any]] = {}
    for ent in entities:
        k = (ent.entity_type, ent.normalized_value)
        if k not in ent_summary_map:
            ent_summary_map[k] = {
                "entity_type": ent.entity_type,
                "value": ent.value,
                "occurrences": 1,
                "evidence_ids": [ent.evidence_id],
            }
        else:
            ent_summary_map[k]["occurrences"] += 1
            if ent.evidence_id not in ent_summary_map[k]["evidence_ids"]:
                ent_summary_map[k]["evidence_ids"].append(ent.evidence_id)

    entities_list = sorted(ent_summary_map.values(), key=lambda x: -x["occurrences"])[:20]

    chronological = [
        {
            "event_id": te.id,
            "timestamp": te.original_timestamp or "Missing timestamp",
            "timestamp_status": te.timestamp_status,
            "category": te.event_category,
            "source_filename": te.source_filename,
            "location": te.source_location,
            "description": te.description[:240],
        }
        for te in sorted(
            timeline_events,
            key=lambda e: (
                0 if e.normalized_timestamp else 1,
                e.normalized_timestamp.timestamp() if e.normalized_timestamp else float("inf"),
            ),
        )[:20]
    ]

    inconsistencies_list = [
        {
            "finding_id": cf.id,
            "type": cf.inconsistency_type,
            "severity": cf.severity,
            "title": cf.title,
            "explanation": cf.explanation,
            "sources": f"{cf.record_a_source} ({cf.record_a_location})"
            + (f" vs {cf.record_b_source} ({cf.record_b_location})" if cf.record_b_source else ""),
            "review_status": cf.review_status,
        }
        for cf in consistency_findings
    ]

    missing_info = [
        {
            "gap_id": g.id,
            "category": g.gap_category,
            "severity": g.severity,
            "title": g.title,
            "expected_evidence": g.expected_evidence_type,
            "resolution_status": g.resolution_status,
        }
        for g in evidence_gaps
    ]

    unresolved_questions: List[Dict[str, Any]] = []
    for cand in entity_candidates:
        if cand.verification_status == "PENDING":
            unresolved_questions.append(
                {
                    "type": "ENTITY_RESOLUTION",
                    "id": cand.id,
                    "question": (
                        f"Do '{cand.entity_a_value}' ({cand.entity_a_type}) and '{cand.entity_b_value}' "
                        f"({cand.entity_b_type}) refer to the same real-world entity? (S={cand.similarity_score:.2f})"
                    ),
                }
            )
    for g in evidence_gaps:
        if g.resolution_status in {"NEW", "UNDER_REVIEW", "INCONCLUSIVE"}:
            unresolved_questions.append(
                {
                    "type": "EVIDENCE_GAP",
                    "id": g.id,
                    "question": f"Can '{g.expected_evidence_type}' be obtained to address: {g.title}?",
                }
            )
    for f in ecve_findings:
        if f.ecve_level == "INVESTIGATIVE_HYPOTHESIS" and f.review_status == "PENDING":
            unresolved_questions.append(
                {
                    "type": "HYPOTHESIS_VERIFICATION",
                    "id": f.id,
                    "question": f"Investigator verification pending for hypothesis: {f.title}",
                }
            )

    sections = {
        "communications": communications,
        "entities": entities_list,
        "system_activities": system_activities,
        "transactions": transactions,
        "chronological_relationships": chronological,
        "inconsistencies": inconsistencies_list,
        "missing_information": missing_info,
        "unresolved_questions": unresolved_questions[:20],
    }

    facts_vs_corr = {
        "observed_facts": [
            {
                "id": f.id,
                "title": f.title,
                "source": f"{f.source_filename} ({f.page_or_timestamp})",
                "statement": f.extracted_information[:240],
                "review_status": f.review_status,
            }
            for f in ecve_findings
            if f.ecve_level == "OBSERVED_FACT"
        ][:15],
        "algorithmic_correlations": [
            {
                "id": f.id,
                "title": f.title,
                "score": f.algorithmic_score,
                "source": f.source_filename,
                "statement": f.extracted_information[:240],
                "review_status": f.review_status,
            }
            for f in ecve_findings
            if f.ecve_level == "CORRELATED_FINDING"
        ][:15],
        "investigative_hypotheses": [
            {
                "id": f.id,
                "title": f.title,
                "source": f.source_filename,
                "statement": f.extracted_information[:260],
                "review_status": f.review_status,
            }
            for f in ecve_findings
            if f.ecve_level == "INVESTIGATIVE_HYPOTHESIS"
        ][:15],
        "unresolved_gaps": missing_info[:15],
    }

    # Build readable source-cited draft prose summary
    lines = [
        f"# Investigative Narrative Summary: {investigation.title} ({investigation.id})",
        "",
        f"Prepared from {len(evidence_files)} uploaded evidence file(s) and {len(records)} extracted record(s). "
        "All statements below cite their underlying source record and distinguish direct observations from algorithmic correlations and unresolved evidence gaps.",
        "",
        "## 1. Observed Facts (Communications, System Activity & Transactions)",
    ]
    for item in (communications[:4] + transactions[:4] + system_activities[:4]):
        lines.append(
            f"- [{item['source_filename']} | {item['location']} | {item['timestamp']}]: {item['statement']}"
        )
    if not (communications or transactions or system_activities):
        lines.append("- No extracted operational records available yet.")

    lines.extend(["", "## 2. Chronological Sequence & Timezone Observations"])
    for ch in chronological[:8]:
        lines.append(
            f"- [{ch['timestamp']} | {ch['timestamp_status']}] ({ch['source_filename']} {ch['location']}): {ch['description']}"
        )

    lines.extend(["", "## 3. Algorithmic Correlations & Detected Inconsistencies (Requires Verification)"])
    for corr in facts_vs_corr["algorithmic_correlations"][:5]:
        lines.append(
            f"- [Correlation S={corr['score']} | {corr['review_status']}] {corr['title']}: {corr['statement']}"
        )
    for inc in inconsistencies_list[:6]:
        lines.append(
            f"- [Inconsistency: {inc['type']} | {inc['severity']}] {inc['title']} ({inc['sources']}) — {inc['explanation']}"
        )

    lines.extend(["", "## 4. Missing Evidence & Unresolved Questions"])
    for gap in missing_info[:6]:
        lines.append(
            f"- [Gap: {gap['category']} | {gap['resolution_status']}] {gap['title']} (Expected: {gap['expected_evidence']})"
        )
    for q in unresolved_questions[:5]:
        lines.append(f"- [Open Question] {q['question']}")

    generated_prose = "\n".join(lines)

    existing = (
        db.query(InvestigationNarrative)
        .filter(InvestigationNarrative.investigation_id == investigation.id)
        .first()
    )
    now = datetime.now(timezone.utc)
    if existing:
        existing.sections_json = sections
        existing.facts_vs_correlations_json = facts_vs_corr
        if overwrite_user_summary or not (existing.edited_summary or "").strip():
            existing.edited_summary = generated_prose
        existing.generated_at = now
        existing.updated_at = now
        db.flush()
        return existing

    narrative = InvestigationNarrative(
        id=generate_id("NAR"),
        investigation_id=investigation.id,
        sections_json=sections,
        facts_vs_correlations_json=facts_vs_corr,
        edited_summary=generated_prose,
        reviewer_notes="",
        generated_at=now,
        updated_at=now,
    )
    db.add(narrative)
    db.flush()
    return narrative
