"""Read bounded, existing case findings for investigator review."""
import json

from sqlalchemy.orm import Session

from app.models.entities import (
    ConsistencyFinding, ECVEFinding, EntityResolutionCandidate, EvidenceGap,
    InvestigationNarrative, TimelineEvent,
)


def case_brief(db: Session, case) -> dict:
    def rows(model, order, limit):
        return (db.query(model).filter_by(investigation_id=case.id)
                .order_by(order.desc(), model.id).limit(limit).all())

    items = []
    gaps = (db.query(EvidenceGap).filter_by(investigation_id=case.id)
            .filter(EvidenceGap.resolution_status.notin_(["RESOLVED", "EXPLAINED"]))
            .order_by(EvidenceGap.created_at.desc(), EvidenceGap.id).limit(8).all())
    for g in gaps:
        items.append(dict(id=g.id, kind="gap", title=g.title, detail=g.description[:600],
                          status=g.resolution_status, route="/gaps",
                          check=f"Check whether {g.expected_evidence_type or 'the missing evidence'} is available."))
    for f in rows(ConsistencyFinding, ConsistencyFinding.created_at, 6):
        items.append(dict(id=f.id, kind="conflict", title=f.title, detail=f.explanation[:600],
                          status=f.review_status, route="/evidencex",
                          check="Compare both source records and check timestamps and context."))
    for c in rows(EntityResolutionCandidate, EntityResolutionCandidate.similarity_score, 6):
        if c.verification_status != "PENDING":
            continue
        items.append(dict(id=c.id, kind="link", title=f"{c.entity_a_value} / {c.entity_b_value}",
                          detail="Possible entity match requiring review.", status=c.verification_status,
                          route="/intelligence", check="Compare independent identifiers before treating these as the same entity."))
    for f in rows(ECVEFinding, ECVEFinding.created_at, 5):
        if f.review_status != "PENDING":
            continue
        items.append(dict(id=f.id, kind="finding", title=f.title,
                          detail=f.extracted_information[:600], status=f.review_status,
                          route="/verification", check="Review the source record and record your decision."))
    for event in rows(TimelineEvent, TimelineEvent.normalized_timestamp, 4):
        items.append(dict(id=event.id, kind="event", title=event.event_category,
                          detail=event.description[:600], status=event.timestamp_status,
                          route="/chronotrace", check="Verify the source timestamp and timezone."))
    return {"title": case.title, "items": items}


def chat_context(db: Session, case, include_links=False) -> str:
    narrative = db.query(InvestigationNarrative).filter_by(investigation_id=case.id).first()
    summary = (narrative.edited_summary if narrative else "") or case.description or ""
    brief = case_brief(db, case)
    data = {"title": case.title, "summary": summary[:3000], "findings": brief["items"]}
    if include_links:
        from app.services.historical_links import serialize, visible_links
        data["historical_links"] = [serialize(row) for row in visible_links(db, case, 20)]
    return json.dumps(data, ensure_ascii=False, default=str)
