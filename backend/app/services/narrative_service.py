"""Investigation Narrative Builder Service.

Generates an editable, source-linked investigative summary using LexRank + MMR
salience ranking and ML category classification while strictly separating Observed Facts,
Algorithmic Correlations, Investigative Hypotheses, and Unresolved Evidence Gaps.
Never alters source evidence or fabricates missing events.
"""

from app.services.performance import timed
from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple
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
from app.services.ai_models import (
    CHRONOTRACE_EXEMPLARS,
    classify_domain_texts,
    rank_salient_records_lexrank_mmr,
)
from app.services.evidence_classification import classify_evidence_role
from app.utils.security import generate_id


def _rank_cites_salience(items: List[Dict[str, Any]], top_k: int) -> Tuple[List[Dict[str, Any]], str]:
    if len(items) <= 1:
        return items, "all"
    # Cap LexRank graph construction to at most 120 representative items so O(N^2) PageRank
    # edge building stays sub-50ms on large log files while keeping top_k salience accurate.
    pool = items
    if len(items) > 120:
        step = len(items) / 120.0
        pool = [items[int(i * step)] for i in range(120)]
    salient_idx, backend = rank_salient_records_lexrank_mmr(
        [str(x.get("statement", "")) for x in pool],
        top_k=min(top_k, len(pool)),
    )
    chosen = [pool[i] for i in salient_idx]
    chosen_ids = {id(x) for x in chosen}
    rest = [x for x in items if id(x) not in chosen_ids]
    return chosen + rest, backend


@timed("build_investigation_narrative")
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
    stored = db.query(InvestigationNarrative).filter_by(investigation_id=investigation.id).first()
    if stored and (stored.sections_json or {}).get("structured_analysis"):
        if overwrite_user_summary and stored.sections_json.get("generated_summary"):
            stored.edited_summary = stored.sections_json["generated_summary"]
            stored.updated_at = stored.generated_at = datetime.now(timezone.utc)
        return stored
    incident_files = [e for e in evidence_files if classify_evidence_role(e) == "INCIDENT_EVIDENCE"]
    ev_map = {e.id: e for e in incident_files}

    # Organize sections with ML category classification + LexRank/MMR salience ordering
    communications: List[Dict[str, Any]] = []
    system_activities: List[Dict[str, Any]] = []
    transactions: List[Dict[str, Any]] = []

    rec_cats = (
        classify_domain_texts("chronotrace_category", CHRONOTRACE_EXEMPLARS, [r.content or "" for r in records])
        if records
        else []
    )
    for rec, (ml_cat, ml_conf, _, _) in zip(records, rec_cats):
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
        if (ev and ev.file_format == "EML") or "chat" in fname or "email" in fname or (ml_cat == "COMMUNICATION" and ml_conf >= 0.45):
            communications.append(cite)
        elif any(k in txt for k in ("txn", "utr", "transfer", "payment", "inr", "₹", "disbursement")) or (ml_cat == "TRANSACTION" and ml_conf >= 0.45):
            transactions.append(cite)
        elif "log" in fname or "auth" in fname or any(k in txt for k in ("login", "ip", "session", "http", "otp", "mfa")) or (ml_cat in {"AUTHENTICATION", "SYSTEM_LOG"} and ml_conf >= 0.45):
            system_activities.append(cite)

    communications, comm_ranker = _rank_cites_salience(communications, top_k=5)
    transactions, txn_ranker = _rank_cites_salience(transactions, top_k=5)
    system_activities, sys_ranker = _rank_cites_salience(system_activities, top_k=5)
    communications = communications[:15]
    transactions = transactions[:15]
    system_activities = system_activities[:15]
    salience_backend = next((b for b in (txn_ranker, comm_ranker, sys_ranker) if b != "all"), "LexRank+MMR")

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

    # Build readable source-cited draft prose summary via LexRank+MMR salience synthesis
    all_ops = communications + transactions + system_activities
    salient_ops, ops_ranker = _rank_cites_salience(all_ops, top_k=5)
    high_gaps = [g for g in missing_info if g["severity"] == "HIGH"]
    high_incs = [inc for inc in inconsistencies_list if inc["severity"] == "HIGH"]

    lines = [
        f"# Investigative Narrative Summary: {investigation.title} ({investigation.id})",
        "",
        f"Prepared from {len(incident_files)} incident evidence file(s) and {len(records)} extracted record(s) "
        f"using {ops_ranker if ops_ranker not in ('all', 'all-items') else salience_backend} salience selection. "
        "All statements below cite their underlying source record and distinguish direct observations from algorithmic correlations and unresolved evidence gaps.",
        "",
        "## Executive Synthesis (AI-Ranked Salient Highlights)",
        f"- **Case Coverage:** {len(communications)} communication(s), {len(transactions)} transaction record(s), and {len(system_activities)} authentication/system event(s) identified across {len(incident_files)} incident file(s).",
        f"- **Verification Posture:** {len(facts_vs_corr['algorithmic_correlations'])} cross-source correlation(s), {len(inconsistencies_list)} consistency flag(s) ({len(high_incs)} high severity), and {len(missing_info)} evidence gap(s) ({len(high_gaps)} high severity).",
    ]
    for top_op in salient_ops[:3]:
        lines.append(
            f"- **Key Cited Record** [{top_op['source_filename']} | {top_op['location']}]: {top_op['statement'][:180]}"
        )
    lines.extend([
        "",
        "## 1. Observed Facts (Salient Communications, System Activity & Transactions)",
    ])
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
