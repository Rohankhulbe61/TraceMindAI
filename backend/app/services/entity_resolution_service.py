"""Intelligent Cross-Source Entity Resolution Service.

Identifies potentially related entities across emails, chat logs, server/auth logs,
transactions, and documents using:
  - Exact normalized identifier matching (account IDs, transaction IDs, emails, IPs)
  - Email-to-person handle correlation & domain matching
  - Initial/abbreviation and fuzzy name matching (e.g. 'R. Mehta' / 'Rahul Mehta')
  - Contextual co-occurrence semantic clues

STRICT FORENSIC GUARDRAIL:
  Never merge entities automatically solely because names are similar. Every candidate
  link starts as PENDING human verification and maintains separate entity identities
  until an investigator explicitly confirms or rejects the link.
"""

from difflib import SequenceMatcher
import re
from typing import Any, Dict, List, Set, Tuple

from sqlalchemy.orm import Session

from app.models.entities import EntityResolutionCandidate, EvidenceRecord, ExtractedEntity
from app.utils.security import generate_id


def _canonical_name(val: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (val or "").lower())
    return " ".join(cleaned.split())


def _canonical_id(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (val or "").lower())


def _email_local_tokens(email_val: str) -> List[str]:
    local = (email_val or "").split("@")[0].lower()
    return [tok for tok in re.split(r"[._\-+]", local) if len(tok) >= 2]


def _is_initial_name_match(name_a: str, name_b: str) -> Tuple[bool, float]:
    """Check patterns like 'R. Mehta' vs 'Rahul Mehta' or 'Rahul M.' vs 'Rahul Mehta'."""
    ta = _canonical_name(name_a).split()
    tb = _canonical_name(name_b).split()
    if len(ta) < 2 or len(tb) < 2:
        return False, 0.0
    if ta[-1] == tb[-1]:
        if ta[0][0] == tb[0][0] and (len(ta[0]) == 1 or len(tb[0]) == 1):
            return True, 0.84
    if ta[0] == tb[0] and ta[-1][0] == tb[-1][0] and (len(ta[-1]) == 1 or len(tb[-1]) == 1):
        return True, 0.82
    return False, 0.0


def _make_candidate_key(type_a: str, norm_a: str, type_b: str, norm_b: str) -> str:
    pair = sorted([(type_a, norm_a), (type_b, norm_b)])
    return f"{pair[0][0]}:{pair[0][1]}<->{pair[1][0]}:{pair[1][1]}"


def generate_entity_resolution_candidates(
    db: Session,
    investigation_id: str,
    records: List[EvidenceRecord],
    entities: List[ExtractedEntity],
) -> List[EntityResolutionCandidate]:
    """Discover cross-source entity resolution candidates while preserving existing human decisions."""
    # Preserve prior human verification decisions by candidate_key
    existing = (
        db.query(EntityResolutionCandidate)
        .filter(EntityResolutionCandidate.investigation_id == investigation_id)
        .all()
    )
    prior_decisions = {
        c.candidate_key: (c.verification_status, c.reviewer_notes, c.reviewed_at)
        for c in existing
        if c.verification_status in {"CONFIRMED", "REJECTED"}
    }
    db.query(EntityResolutionCandidate).filter(
        EntityResolutionCandidate.investigation_id == investigation_id
    ).delete()
    db.flush()

    rec_map = {r.id: r for r in records}

    # Aggregate unique (entity_type, normalized_value) entries with all source occurrences
    grouped: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for ent in entities:
        key = (ent.entity_type, ent.normalized_value)
        rec = rec_map.get(ent.record_id)
        if key not in grouped:
            grouped[key] = {
                "entity_type": ent.entity_type,
                "value": ent.value,
                "normalized_value": ent.normalized_value,
                "variants": {ent.value},
                "evidence_ids": set(),
                "record_ids": set(),
                "sources": [],
            }
        else:
            grouped[key]["variants"].add(ent.value)
        grouped[key]["evidence_ids"].add(ent.evidence_id)
        grouped[key]["record_ids"].add(ent.record_id)
        if rec and len(grouped[key]["sources"]) < 6:
            if not any(s["record_id"] == rec.id for s in grouped[key]["sources"]):
                grouped[key]["sources"].append(
                    {
                        "evidence_id": rec.evidence_id,
                        "record_id": rec.id,
                        "source_filename": rec.source_filename,
                        "location": rec.page_or_row,
                        "excerpt": rec.content[:180],
                    }
                )

    nodes = list(grouped.values())
    candidates: List[EntityResolutionCandidate] = []
    seen_keys: Set[str] = set()

    # 1. Cross-source variant/surface difference on same normalized entity (e.g. 'ACC-8891' vs 'acc_8891', 'Rahul Mehta' vs 'RAHUL MEHTA')
    for node in nodes:
        if len(node["variants"]) > 1 and len(node["evidence_ids"]) >= 1:
            vars_sorted = sorted(node["variants"], key=len, reverse=True)
            val_a, val_b = vars_sorted[0], vars_sorted[1]
            ckey = _make_candidate_key(node["entity_type"], val_a.lower(), node["entity_type"], val_b.lower())
            if ckey in seen_keys:
                continue
            seen_keys.add(ckey)
            status, notes, reviewed_at = prior_decisions.get(ckey, ("PENDING", "", None))
            candidates.append(
                EntityResolutionCandidate(
                    id=generate_id("ERC"),
                    investigation_id=investigation_id,
                    candidate_key=ckey,
                    entity_a_value=val_a,
                    entity_a_type=node["entity_type"],
                    entity_a_norm=node["normalized_value"],
                    entity_b_value=val_b,
                    entity_b_type=node["entity_type"],
                    entity_b_norm=node["normalized_value"],
                    source_records_json=node["sources"],
                    matching_attributes_json=["Normalized identifier normalization", "Cross-record surface variation"],
                    matching_methodology="Exact identifier normalization across surface variants",
                    similarity_score=0.96,
                    uncertainty="LOW_UNCERTAINTY",
                    verification_status=status,
                    reviewer_notes=notes,
                    reviewed_at=reviewed_at,
                )
            )

    # 2. Pairwise cross-entity candidate discovery
    n = len(nodes)
    for i in range(n):
        for j in range(i + 1, n):
            a = nodes[i]
            b = nodes[j]
            ta, tb = a["entity_type"], b["entity_type"]
            na, nb = a["normalized_value"], b["normalized_value"]

            # Skip single-source-only noise unless directly identifying Person <-> Email
            combined_ev_ids = a["evidence_ids"] | b["evidence_ids"]
            shared_records = a["record_ids"] & b["record_ids"]

            matched_attrs: List[str] = []
            methodology = ""
            score = 0.0
            uncertainty = "MODERATE_UNCERTAINTY"

            # Case A: Same-type exact canonical ID match with punctuation difference (e.g. ACC-8891 vs ACC8891)
            if ta == tb and ta in {"ACCOUNT_ID", "TRANSACTION_ID", "IP_ADDRESS"}:
                ca, cb = _canonical_id(na), _canonical_id(nb)
                if ca == cb and na != nb:
                    matched_attrs.append(f"Canonical {ta} match ({ca})")
                    methodology = "Exact identifier normalization (punctuation/separator stripped)"
                    score = 0.94
                    uncertainty = "LOW_UNCERTAINTY"

            # Case B: PERSON <-> EMAIL handle or display-name correlation
            elif {ta, tb} == {"PERSON", "EMAIL"}:
                person_node = a if ta == "PERSON" else b
                email_node = b if ta == "PERSON" else a
                person_tokens = set(_canonical_name(person_node["value"]).split())
                email_tokens = set(_email_local_tokens(email_node["value"]))
                overlap = person_tokens & email_tokens
                if overlap:
                    matched_attrs.append(f"Email handle token overlap: {', '.join(sorted(overlap))}")
                    if shared_records:
                        matched_attrs.append(f"Co-occurs in {len(shared_records)} record(s)")
                    score = 0.88 if (len(overlap) >= 2 or shared_records) else 0.76
                    methodology = "Email-to-person handle token matching" + (" + record co-occurrence" if shared_records else "")
                    uncertainty = "LOW_UNCERTAINTY" if score >= 0.85 else "MODERATE_UNCERTAINTY"
                else:
                    # Check initial + last name in email local part (e.g. r.mehta@ for Rahul Mehta)
                    p_toks = _canonical_name(person_node["value"]).split()
                    e_local = email_node["value"].split("@")[0].lower()
                    if len(p_toks) >= 2 and p_toks[-1] in e_local and p_toks[0][0] == e_local[0]:
                        matched_attrs.append(f"Initial + surname pattern in email handle ({e_local})")
                        if shared_records:
                            matched_attrs.append(f"Co-occurs in {len(shared_records)} record(s)")
                        score = 0.80 if shared_records else 0.72
                        methodology = "Initial-surname email handle heuristic"
                        uncertainty = "MODERATE_UNCERTAINTY"

            # Case C: PERSON <-> PERSON fuzzy / initial matching (NEVER auto-merged!)
            elif ta == "PERSON" and tb == "PERSON":
                ca, cb = _canonical_name(a["value"]), _canonical_name(b["value"])
                if ca and cb and ca != cb:
                    init_ok, init_score = _is_initial_name_match(a["value"], b["value"])
                    fuzzy = SequenceMatcher(None, ca, cb).ratio()
                    if init_ok or fuzzy >= 0.76:
                        if init_ok:
                            matched_attrs.append("Initial/surname name alignment")
                        if fuzzy >= 0.76:
                            matched_attrs.append(f"Fuzzy lexical name similarity ({fuzzy:.2f})")
                        if shared_records:
                            matched_attrs.append(f"Shared record context ({len(shared_records)} record)")
                        if len(combined_ev_ids) > 1:
                            matched_attrs.append(f"Cross-source appearance ({len(combined_ev_ids)} files)")
                        score = round(max(init_score, fuzzy) + (0.04 if shared_records else 0.0), 3)
                        score = min(score, 0.92)  # Always retain uncertainty for name-only similarity
                        methodology = "Fuzzy name & initial matching (human confirmation required; never auto-merged)"
                        uncertainty = "HIGH_UNCERTAINTY" if not shared_records and fuzzy < 0.86 else "MODERATE_UNCERTAINTY"

            # Case D: EMAIL <-> EMAIL same local part on different domain, or high similarity
            elif ta == "EMAIL" and tb == "EMAIL":
                la, da = na.split("@")[0], na.split("@")[-1]
                lb, db_dom = nb.split("@")[0], nb.split("@")[-1]
                if la == lb and da != db_dom:
                    matched_attrs.append(f"Identical email local-part '{la}' across domains ({da} vs {db_dom})")
                    score = 0.79
                    methodology = "Email local-part cross-domain matching"
                    uncertainty = "MODERATE_UNCERTAINTY"

            # Case E: Co-occurring PERSON/ACCOUNT or PERSON/IP across >=2 records indicating contextual association
            elif (
                ({ta, tb} == {"PERSON", "ACCOUNT_ID"} or {ta, tb} == {"EMAIL", "ACCOUNT_ID"})
                and len(shared_records) >= 1
            ):
                matched_attrs.append(f"Direct contextual association in {len(shared_records)} record(s)")
                score = round(min(0.89, 0.68 + 0.08 * len(shared_records)), 3)
                methodology = "Contextual co-occurrence in transaction/communication records"
                uncertainty = "MODERATE_UNCERTAINTY" if len(shared_records) == 1 else "LOW_UNCERTAINTY"

            if not matched_attrs or score < 0.65:
                continue

            ckey = _make_candidate_key(ta, na, tb, nb)
            if ckey in seen_keys:
                continue
            seen_keys.add(ckey)

            merged_sources = []
            seen_srec = set()
            for src in a["sources"] + b["sources"]:
                if src["record_id"] not in seen_srec:
                    seen_srec.add(src["record_id"])
                    merged_sources.append(src)

            status, notes, reviewed_at = prior_decisions.get(ckey, ("PENDING", "", None))
            candidates.append(
                EntityResolutionCandidate(
                    id=generate_id("ERC"),
                    investigation_id=investigation_id,
                    candidate_key=ckey,
                    entity_a_value=a["value"],
                    entity_a_type=ta,
                    entity_a_norm=na,
                    entity_b_value=b["value"],
                    entity_b_type=tb,
                    entity_b_norm=nb,
                    source_records_json=merged_sources[:8],
                    matching_attributes_json=matched_attrs,
                    matching_methodology=methodology,
                    similarity_score=round(score, 3),
                    uncertainty=uncertainty,
                    verification_status=status,
                    reviewer_notes=notes,
                    reviewed_at=reviewed_at,
                )
            )

    candidates.sort(key=lambda c: (-c.similarity_score, c.entity_a_value))
    for cand in candidates:
        db.add(cand)
    db.flush()
    return candidates
