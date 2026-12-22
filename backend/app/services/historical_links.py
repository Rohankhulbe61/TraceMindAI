"""Exact, source-scoped identifier retrieval. No names or identity merges."""
import hashlib
import re

from sqlalchemy import and_
from app.models.entities import (EvidenceFile, EvidenceRecord, HistoricalLink,
                                 IdentifierObservation, Investigation)

PATTERNS = (
    ("email", re.compile(r"(?<![\w.+-])[\w.+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![\w.-])")),
    ("phone", re.compile(r"(?<![\w+])\+[1-9]\d{7,14}(?!\d)")),
    ("upi", re.compile(r"\bUPI(?:\s+ID)?\s*[:=]\s*([\w.-]+@[\w.-]+)", re.I)),
    ("account", re.compile(r"\b(?:account|acct)\s*(?:number|no\.?|id)\s*[:=]\s*([\w-]+)\s+(?:bank|institution)\s*[:=]\s*([\w.-]+)", re.I)),
    ("transaction", re.compile(r"\b(?:transaction|txn)\s*(?:id|ref(?:erence)?)\s*[:=]\s*([\w-]+)\s+provider\s*[:=]\s*([\w.-]+)", re.I)),
)


def digest(*parts):
    return hashlib.sha256("\0".join(str(p) for p in parts).encode()).hexdigest()


def identifiers(text):
    text = text or ""
    upi_spans = [m.span(1) for m in PATTERNS[2][1].finditer(text)]
    for kind, pattern in PATTERNS:
        for match in pattern.finditer(text):
            if kind == "email" and any(a <= match.start() and match.end() <= b for a, b in upi_spans):
                continue
            raw = match.group(1) if match.lastindex else match.group()
            if kind == "email":
                local, domain = raw.rsplit("@", 1)
                norm = local + "@" + domain.lower()
            elif kind == "upi":
                norm = raw.lower()
            elif kind in {"account", "transaction"}:
                norm = match.group(2).lower() + ":" + raw
            else:
                norm = raw
            if len(norm) <= 255:
                yield kind, raw, norm


def index_case(db, inv, records):
    """Idempotent per source record. Only same-owner, non-demo cases are searched."""
    if inv.is_demo:
        return
    for rec in records:
        ev = db.get(EvidenceFile, rec.evidence_id)
        if not ev or ev.owner_uid != inv.owner_uid:
            continue
        values = list(identifiers(rec.content))
        first_id = (db.query(EvidenceRecord.id).filter_by(evidence_id=ev.id)
                    .order_by(EvidenceRecord.id).first())
        if first_id and first_id[0] == rec.id:
            values.append(("sha256", ev.sha256_hash, ev.sha256_hash))
        for kind, original, norm in set(values):
            oid = digest(inv.owner_uid, inv.id, ev.id, rec.id, kind, norm)
            existing = db.get(IdentifierObservation, oid)
            if existing:
                if existing.suppressed:
                    continue
                if not existing.active:
                    existing.active = True
                else:
                    continue
            obs = IdentifierObservation(id=oid, owner_uid=inv.owner_uid, investigation_id=inv.id,
                                        evidence_id=ev.id, record_id=rec.id, kind=kind,
                                        original=original, normalized=norm)
            if not existing:
                db.add(obs)
            db.flush()
            candidates = (db.query(IdentifierObservation)
                .join(Investigation, Investigation.id == IdentifierObservation.investigation_id)
                .join(EvidenceFile, EvidenceFile.id == IdentifierObservation.evidence_id)
                .filter(IdentifierObservation.owner_uid == inv.owner_uid,
                        Investigation.owner_uid == inv.owner_uid, Investigation.is_demo.is_(False),
                        EvidenceFile.owner_uid == inv.owner_uid,
                        IdentifierObservation.active.is_(True),
                        IdentifierObservation.investigation_id != inv.id,
                        IdentifierObservation.kind == kind, IdentifierObservation.normalized == norm)
                .order_by(IdentifierObservation.id).limit(50).all())
            for other in candidates:
                left, right = sorted((oid, other.id))
                lid = digest(inv.owner_uid, *sorted((inv.id, other.investigation_id)), kind, norm)
                link = db.get(HistoricalLink, lid)
                if not link:
                    db.add(HistoricalLink(id=lid, owner_uid=inv.owner_uid,
                                          left_observation_id=left, right_observation_id=right,
                                          status="PENDING", history=[]))
                elif link.status == "STALE":
                    link.history = [*(link.history or []), {"status": "STALE", "reason": "Sources reindexed"}]
                    link.left_observation_id, link.right_observation_id = left, right
                    link.status = "PENDING"
            db.flush()


def visible_links(db, inv, limit=50, offset=0, link_id=None, status=None):
    from sqlalchemy.orm import aliased
    a, b = aliased(IdentifierObservation), aliased(IdentifierObservation)
    ia, ib = aliased(Investigation), aliased(Investigation)
    ea, eb = aliased(EvidenceFile), aliased(EvidenceFile)
    q = (db.query(HistoricalLink, a, b, ea, eb)
         .join(a, HistoricalLink.left_observation_id == a.id)
         .join(b, HistoricalLink.right_observation_id == b.id)
         .join(ia, ia.id == a.investigation_id).join(ib, ib.id == b.investigation_id)
         .join(ea, ea.id == a.evidence_id).join(eb, eb.id == b.evidence_id)
         .filter(HistoricalLink.owner_uid == inv.owner_uid,
                 a.owner_uid == inv.owner_uid, b.owner_uid == inv.owner_uid,
                 ia.owner_uid == inv.owner_uid, ib.owner_uid == inv.owner_uid,
                 ea.owner_uid == inv.owner_uid, eb.owner_uid == inv.owner_uid,
                 a.active.is_(True), b.active.is_(True),
                 ia.is_demo.is_(False), ib.is_demo.is_(False),
                 (a.investigation_id == inv.id) | (b.investigation_id == inv.id)))
    if link_id:
        q = q.filter(HistoricalLink.id == link_id)
    if status:
        q = q.filter(HistoricalLink.status == status)
    return q.order_by(HistoricalLink.created_at.desc(), HistoricalLink.id).offset(offset).limit(limit).all()


def serialize(row):
    link, a, b, ea, eb = row
    def source(obs, ev):
        return dict(observation_id=obs.id, investigation_id=obs.investigation_id, evidence_id=obs.evidence_id,
                    record_id=obs.record_id, value=obs.original, filename=ev.original_filename,
                    uploaded_at=ev.uploaded_at, sha256=ev.sha256_hash,
                    source_note="Verify source text and identifier context")
    return dict(id=link.id, status=link.status, kind=a.kind,
                sources=[source(a, ea), source(b, eb)],
                independent_files=ea.sha256_hash != eb.sha256_hash,
                uncertainty="Exact identifier match only. Sharing, reassignment and OCR errors require review.")


def reviewed_section(db, inv):
    """Return only current, owner-visible accepted links with source references."""
    return [serialize(row) for row in visible_links(db, inv, 100, 0, status="ACCEPTED")]

def append_report_links(db, inv, path):
    """Append a separate reviewed-links section to the generated dossier."""
    import io
    import os
    import tempfile
    import pymupdf
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import simpleSplit

    links = reviewed_section(db, inv)
    if not links:
        return
    buf = io.BytesIO()
    canvas = Canvas(buf, pagesize=A4)
    y = 800
    canvas.setFont("Helvetica-Bold", 14)
    canvas.drawString(40, y, "Reviewed historical relationships")
    y -= 26
    canvas.setFont("Helvetica", 10)
    for link in links:
        lines = ["Accepted " + link["kind"] + " match. Identity is not established."]
        for src in link["sources"]:
            lines.append(f"Case {src['investigation_id']} | Evidence {src['evidence_id']}")
            lines.append(f"Record {src['record_id']} | {src['value']}")
        for line in lines + [""]:
            for part in simpleSplit(line, "Helvetica", 10, 510) or [""]:
                if y < 45:
                    canvas.showPage()
                    canvas.setFont("Helvetica", 10)
                    y = 800
                canvas.drawString(40, y, part)
                y -= 14
    canvas.save()
    with pymupdf.open(str(path)) as doc, pymupdf.open(stream=buf.getvalue(), filetype="pdf") as extra:
        doc.insert_pdf(extra)
        data = doc.tobytes()
    fd, temp = tempfile.mkstemp(dir=str(path.parent), suffix=".pdf")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
