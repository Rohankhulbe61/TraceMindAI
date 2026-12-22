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

from app.services.performance import timed
from collections import Counter
from difflib import SequenceMatcher
import re
from typing import Any, Dict, List, Set, Tuple

from sqlalchemy.orm import Session

from app.models.entities import EntityResolutionCandidate, EvidenceRecord, ExtractedEntity
from app.services.ai_models import score_entity_pair_ml
from app.services.embedding_service import encode_texts_batch, get_embedding_model, pairwise_cosine_matrix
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


_LINK_TYPES = {"PERSON", "EMAIL", "ORGANISATION", "ACCOUNT_ID", "TRANSACTION_ID"}


def _character_similarity(nodes):
    """Fit the original pair corpus using one row per node and its exact multiplicity."""
    types = [node["entity_type"] for node in nodes]
    counts = Counter(types)
    weights = [counts[t] - 1 + (counts["EMAIL"] if t == "PERSON" else
                                counts["PERSON"] if t == "EMAIL" else 0) for t in types]
    names = [_canonical_name(node["value"].split("@")[0] if t == "EMAIL" else node["value"])
             for node, t in zip(nodes, types)]
    try:
        import numpy as np
        from sklearn.feature_extraction.text import CountVectorizer
        from sklearn.preprocessing import normalize

        terms = CountVectorizer(analyzer="char_wb", ngram_range=(2, 4)).fit_transform(names)
        df = np.asarray(terms.sign().T @ np.asarray(weights)).ravel()
        idf = np.log((1 + sum(weights)) / (1 + df)) + 1
        vectors = normalize(terms.multiply(idf).tocsr())
        # Only comparable entity types need a similarity lookup. Zero vectors retain
        # paired_cosine_distances semantics (half squared distance after normalization).
        eligible = [i for i, t in enumerate(types) if t in _LINK_TYPES]
        selected = vectors[eligible]
        sims = (selected @ selected.T).toarray()
        norms = np.asarray(selected.multiply(selected).sum(axis=1)).ravel()
        indices = {node_index: row for row, node_index in enumerate(eligible)}

        def similarity(i, j):
            a, b = indices[i], indices[j]
            return float(np.clip(1 - (norms[a] + norms[b]) / 2 + sims[a, b], 0, 1))

        return similarity
    except (ImportError, ValueError):
        return lambda i, j: SequenceMatcher(None, names[i], names[j]).ratio()


@timed("generate_entity_resolution_candidates")
def generate_entity_resolution_candidates(
    db: Session,
    investigation_id: str,
    records: List[EvidenceRecord],
    entities: List[ExtractedEntity],
) -> List[EntityResolutionCandidate]:
    """Discover cross-source entity resolution candidates while preserving existing human decisions."""
    # Preserve prior human verification decisions by candidate_key
    existing = (
        db.query(EntityResolutionCandidate.candidate_key, EntityResolutionCandidate.verification_status,
                 EntityResolutionCandidate.reviewer_notes, EntityResolutionCandidate.reviewed_at)
        .filter(EntityResolutionCandidate.investigation_id == investigation_id,
                EntityResolutionCandidate.verification_status.in_(["CONFIRMED", "REJECTED"]))
        .all()
    )
    prior_decisions = {
        c.candidate_key: (c.verification_status, c.reviewer_notes, c.reviewed_at)
        for c in existing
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
            vars_sorted = sorted(node["variants"], key=lambda value: (-len(value), value))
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

    # 2. Pairwise cross-entity candidate discovery using contextual semantic embeddings + ML classifier
    ctx_sim_mat = None
    ctx_backend = "none"
    indices = [i for i, node in enumerate(nodes) if node["entity_type"] in _LINK_TYPES]
    if len(indices) >= 2:
        ctx_texts = [
            " | ".join(s.get("excerpt", "") for s in node["sources"][:4]) or node["value"]
            for node in nodes
        ]
        model, _ = get_embedding_model()
        if model is None:
            # TF-IDF depends on the vocabulary and document frequencies of the full corpus.
            all_vectors, ctx_backend = encode_texts_batch(ctx_texts)
            ctx_vectors = [all_vectors[i] for i in indices]
        else:
            ctx_vectors, ctx_backend = encode_texts_batch([ctx_texts[i] for i in indices])
        ctx_sim_mat = pairwise_cosine_matrix(ctx_vectors)

    char_similarity = _character_similarity(nodes)

    for row, i in enumerate(indices):
        for col in range(row + 1, len(indices)):
            j = indices[col]
            a = nodes[i]
            b = nodes[j]
            ta, tb = a["entity_type"], b["entity_type"]
            na, nb = a["normalized_value"], b["normalized_value"]
            # Legacy OCR runs may have stored form labels as people. Exclude
            # those labels even before the investigation is re-extracted.
            from app.services.entity_service import OCR_FIELD_TYPES
            if any(t == "PERSON" and v.lower().strip() in OCR_FIELD_TYPES.keys() | {
                "transaction date", "transaction time", "transaction type", "transaction amount",
                "date", "time", "amount", "status", "reference number", "payment method"
            } for t, v in ((ta, na), (tb, nb))):
                continue

            if ta != tb and not {ta, tb} <= {"PERSON", "EMAIL", "ACCOUNT_ID"}:
                continue
            combined_ev_ids = a["evidence_ids"] | b["evidence_ids"]
            shared_records = a["record_ids"] & b["record_ids"]
            ctx_sem_sim = max(0.0, float(ctx_sim_mat[row][col])) if ctx_sim_mat is not None else 0.0
            char_ngram_sim = char_similarity(i, j) if ta == tb or {ta, tb} == {"PERSON", "EMAIL"} else 0.0

            matched_attrs: List[str] = []
            methodology = ""
            score = 0.0
            uncertainty = "MODERATE_UNCERTAINTY"

            # Case A: Same-type exact canonical ID match with punctuation difference (e.g. ACC-8891 vs ACC8891)
            if ta == tb and ta in {"ACCOUNT_ID", "TRANSACTION_ID", "IP_ADDRESS"}:
                ca, cb = _canonical_id(na), _canonical_id(nb)
                if ca == cb and na != nb:
                    ml_prob, ml_method = score_entity_pair_ml(
                        char_ngram_sim=max(char_ngram_sim, 0.92),
                        token_jaccard=1.0,
                        initial_match=0.0,
                        context_sem_sim=ctx_sem_sim,
                        shared_records_count=len(shared_records),
                        cross_source=len(combined_ev_ids) > 1,
                    )
                    matched_attrs.append(f"Canonical {ta} match ({ca})")
                    matched_attrs.append(f"Context semantic sim ({ctx_sem_sim:.2f}), ML p={ml_prob:.2f}")
                    methodology = f"Canonical identifier match + {ml_method}"
                    score = max(0.90, 0.55 * ml_prob + 0.45 * 0.95)
                    uncertainty = "LOW_UNCERTAINTY"

            # Case B: PERSON <-> EMAIL handle or display-name correlation
            elif {ta, tb} == {"PERSON", "EMAIL"}:
                person_node = a if ta == "PERSON" else b
                email_node = b if ta == "PERSON" else a
                person_tokens = set(_canonical_name(person_node["value"]).split())
                email_tokens = set(_email_local_tokens(email_node["value"]))
                overlap = person_tokens & email_tokens
                union_sz = len(person_tokens | email_tokens) or 1
                tok_jaccard = len(overlap) / union_sz

                p_toks = _canonical_name(person_node["value"]).split()
                e_local = email_node["value"].split("@")[0].lower()
                init_handle_ok = bool(len(p_toks) >= 2 and p_toks[-1] in e_local and p_toks[0][0] == e_local[0])

                if overlap or init_handle_ok or (char_ngram_sim >= 0.62 and ctx_sem_sim >= 0.45):
                    if overlap:
                        matched_attrs.append(f"Email handle token overlap: {', '.join(sorted(overlap))}")
                    if init_handle_ok:
                        matched_attrs.append(f"Initial + surname pattern in email handle ({e_local})")
                    if shared_records:
                        matched_attrs.append(f"Co-occurs in {len(shared_records)} record(s)")
                    matched_attrs.append(f"Char n-gram cos={char_ngram_sim:.2f}, context sem={ctx_sem_sim:.2f}")

                    ml_prob, ml_method = score_entity_pair_ml(
                        char_ngram_sim=char_ngram_sim,
                        token_jaccard=tok_jaccard,
                        initial_match=1.0 if init_handle_ok else 0.0,
                        context_sem_sim=ctx_sem_sim,
                        shared_records_count=len(shared_records),
                        cross_source=len(combined_ev_ids) > 1,
                    )
                    rule_prior = 0.88 if (len(overlap) >= 2 or shared_records) else (0.78 if overlap else 0.74)
                    score = round(0.55 * ml_prob + 0.45 * rule_prior, 3)
                    methodology = f"Email-to-person handle + {ml_method}"
                    uncertainty = "LOW_UNCERTAINTY" if score >= 0.85 else "MODERATE_UNCERTAINTY"

            # Case C: PERSON <-> PERSON / ORGANISATION <-> ORGANISATION ML + lexical matching (NEVER auto-merged!)
            elif ta == tb and ta in {"PERSON", "ORGANISATION"}:
                ca, cb = _canonical_name(a["value"]), _canonical_name(b["value"])
                if ca and cb and ca != cb:
                    init_ok, init_score = _is_initial_name_match(a["value"], b["value"]) if ta == "PERSON" else (False, 0.0)
                    ta_toks, tb_toks = set(ca.split()), set(cb.split())
                    tok_jaccard = len(ta_toks & tb_toks) / (len(ta_toks | tb_toks) or 1)
                    if init_ok or char_ngram_sim >= 0.62 or (tok_jaccard >= 0.5 and ctx_sem_sim >= 0.45):
                        fuzzy = SequenceMatcher(None, ca, cb).ratio()
                    else:
                        sm = SequenceMatcher(None, ca, cb)
                        fuzzy = sm.ratio() if sm.quick_ratio() >= 0.76 else 0.0
                    if init_ok or char_ngram_sim >= 0.62 or fuzzy >= 0.76 or (tok_jaccard >= 0.5 and ctx_sem_sim >= 0.45):
                        ml_prob, ml_method = score_entity_pair_ml(
                            char_ngram_sim=max(char_ngram_sim, fuzzy),
                            token_jaccard=tok_jaccard,
                            initial_match=1.0 if init_ok else 0.0,
                            context_sem_sim=ctx_sem_sim,
                            shared_records_count=len(shared_records),
                            cross_source=len(combined_ev_ids) > 1,
                        )
                        if init_ok:
                            matched_attrs.append("Initial/surname name alignment")
                        matched_attrs.append(f"Char n-gram cos={char_ngram_sim:.2f}, seq={fuzzy:.2f}")
                        if ctx_sem_sim >= 0.25:
                            matched_attrs.append(f"Context semantic sim ({ctx_sem_sim:.2f} via {ctx_backend})")
                        if shared_records:
                            matched_attrs.append(f"Shared record context ({len(shared_records)} record)")
                        if len(combined_ev_ids) > 1:
                            matched_attrs.append(f"Cross-source appearance ({len(combined_ev_ids)} files)")

                        lex_prior = max(init_score, fuzzy, char_ngram_sim) + (0.04 if shared_records else 0.0)
                        score = round(min(0.92, 0.55 * ml_prob + 0.45 * lex_prior), 3)
                        methodology = f"{ml_method} (human confirmation required; never auto-merged)"
                        uncertainty = "HIGH_UNCERTAINTY" if not shared_records and fuzzy < 0.86 else "MODERATE_UNCERTAINTY"

            # Case D: EMAIL <-> EMAIL same local part on different domain
            elif ta == "EMAIL" and tb == "EMAIL":
                la, da = na.split("@")[0], na.split("@")[-1]
                lb, db_dom = nb.split("@")[0], nb.split("@")[-1]
                if la == lb and da != db_dom:
                    ml_prob, ml_method = score_entity_pair_ml(
                        char_ngram_sim=max(char_ngram_sim, 0.90),
                        token_jaccard=1.0,
                        initial_match=0.0,
                        context_sem_sim=ctx_sem_sim,
                        shared_records_count=len(shared_records),
                        cross_source=len(combined_ev_ids) > 1,
                    )
                    matched_attrs.append(f"Identical email local-part '{la}' across domains ({da} vs {db_dom})")
                    matched_attrs.append(f"Context semantic sim ({ctx_sem_sim:.2f})")
                    # A handle is scoped to its domain. A collision alone cannot establish identity.
                    score = min(0.69, round(0.55 * ml_prob + 0.45 * 0.79, 3))
                    methodology = f"Unverified cross-domain handle association + {ml_method}"
                    uncertainty = "HIGH_UNCERTAINTY"

            # Case E: Co-occurring PERSON/EMAIL + ACCOUNT_ID indicating contextual association
            elif (
                ({ta, tb} == {"PERSON", "ACCOUNT_ID"} or {ta, tb} == {"EMAIL", "ACCOUNT_ID"})
                and len(shared_records) >= 1
            ):
                ml_prob, ml_method = score_entity_pair_ml(
                    char_ngram_sim=0.25,
                    token_jaccard=0.0,
                    initial_match=0.0,
                    context_sem_sim=max(ctx_sem_sim, 0.72),
                    shared_records_count=len(shared_records),
                    cross_source=len(combined_ev_ids) > 1,
                )
                matched_attrs.append(f"Direct contextual association in {len(shared_records)} record(s)")
                matched_attrs.append(f"Context semantic sim ({ctx_sem_sim:.2f})")
                rule_s = min(0.89, 0.68 + 0.08 * len(shared_records))
                score = round(0.45 * ml_prob + 0.55 * rule_s, 3)
                methodology = f"Account association only, ownership unverified + {ml_method}"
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
    if candidates:
        db.add_all(candidates)
    return candidates
