"""Explicit, offline, single-case review export. No database connection on import."""
import hashlib
import hmac
import math

from app.models.entities import Investigation, EvidenceRecord, EntityResolutionCandidate, ECVEFinding


def reviewed_rows(db, owner, case, key, *, authorized=False, validated_links=None):
    """Caller must supply authenticated owner and explicit per-case training authorization.

    validated_links is a separately adjudicated mapping of finding ID to relationship validity.
    A generic accepted/rejected review by itself is insufficient.
    """
    if not authorized or not owner or not isinstance(key, bytes) or len(key) < 32:
        raise PermissionError("Explicit authorization and a private per-export key required")
    if not db.query(Investigation).filter_by(id=case, owner_uid=owner).first():
        raise PermissionError("Case unavailable")
    valid = {(r.id, r.evidence_id) for r in db.query(EvidenceRecord).filter_by(investigation_id=case)}

    def token(value):
        return hmac.new(key, str(value).encode(), hashlib.sha256).hexdigest()

    seen = set()
    for table in (EntityResolutionCandidate, ECVEFinding):
        for item in db.query(table).filter_by(investigation_id=case):
            if not item.reviewed_at:
                continue
            if table is EntityResolutionCandidate:
                status = item.verification_status
                if status not in ("CONFIRMED", "REJECTED"):
                    continue
                label = status == "CONFIRMED"
                refs = item.source_records_json
                kind = "candidate_association"
                score = item.similarity_score
                identity = item.candidate_key
            else:
                status = item.review_status
                label = (validated_links or {}).get(item.id)
                if (item.ecve_level != "CORRELATED_FINDING" or type(label) is not bool
                        or status != ("ACCEPTED" if label else "REJECTED")):
                    continue
                refs = item.supporting_records_json
                kind = "correlation"
                score = item.algorithmic_score
                identity = kind
            if not refs or score is None or not math.isfinite(score) or not 0 <= score <= 1:
                continue
            pairs = {(r.get("record_id"), r.get("evidence_id")) for r in refs}
            if not pairs <= valid or (kind == "correlation" and len(pairs) < 2):
                continue
            ids = sorted(token(pair) for pair in pairs)
            fingerprint = token((case, identity, ids))
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            yield dict(owner=token(owner), case=token(case), refs=ids, fingerprint=fingerprint,
                       kind=kind, decision=status, label=int(label), schema="review-score-v1",
                       model="historical-version-unrecorded", reviewed_at=item.reviewed_at.isoformat(),
                       input=[round(score, 4)])


def fit_review_calibrator(rows):
    """Fit an offline candidate score calibrator, never publish it automatically."""
    from sklearn.linear_model import LogisticRegression
    rows = list(rows)
    scopes = {(r["owner"], r["case"], r["kind"], r["schema"]) for r in rows}
    if len(scopes) != 1 or len({r["fingerprint"] for r in rows}) != len(rows):
        raise ValueError("Expected unique examples from one authorized case and task")
    if any(r["schema"] != "review-score-v1" or len(r["input"]) != 1 or
           not 0 <= r["input"][0] <= 1 or r["label"] not in (0, 1) for r in rows):
        raise ValueError("Invalid feedback")
    if min(sum(r["label"] == label for r in rows) for label in (0, 1)) < 10:
        raise ValueError("Need at least ten reviewed examples per class")
    return LogisticRegression().fit([r["input"] for r in rows], [r["label"] for r in rows])
