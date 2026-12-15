"""Engine 3: EvidenceX - Explainable cross-source consistency and discrepancy analysis."""

import re
from typing import Any, Dict, List, Optional, Tuple

from app.models.entities import ConsistencyFinding, EvidenceFile, EvidenceRecord, TimelineEvent
from app.services.ai_models import (
    AUTHORIZATION_STANCE_EXEMPLARS,
    classify_domain_texts,
    detect_temporal_outliers,
    extract_nlp_signals,
)
from app.services.embedding_service import ensure_record_embeddings, pairwise_cosine_matrix
from app.utils.security import generate_id


AMOUNT_NUM_RE = re.compile(r"(?:₹|INR|Rs\.?|USD|\$)\s?([\d,]+(?:\.\d{1,2})?)", re.IGNORECASE)
AFFIRM_WORDS = ("authorized", "approved", "confirmed", "valid", "verified", "initiated by user")
DENIAL_WORDS = ("unauthorized", "not authorized", "never requested", "did not initiate", "denied", "disputed", "unknown")


def _extract_numeric_amounts(record: EvidenceRecord, nlp_sig: Optional[Dict[str, Any]] = None) -> List[Tuple[str, float]]:
    """Extract numeric amounts from structured fields, regex, and spaCy MONEY/scaled-number NLP."""
    amounts: List[Tuple[str, float]] = []
    seen = set()

    def _add_val(raw_str: str, val: float) -> None:
        key = round(float(val), 2)
        if key <= 0 or key in seen:
            return
        seen.add(key)
        amounts.append((raw_str, key))

    # Check structured CSV fields first
    for k, v in (record.structured_json or {}).items():
        if any(tok in k.lower() for tok in ("amount", "value", "inr", "total")):
            raw = str(v).strip()
            cleaned = re.sub(r"[^\d.]", "", raw)
            if cleaned:
                try:
                    _add_val(raw, float(cleaned))
                except ValueError:
                    pass

    # Check exact currency text patterns
    for m in AMOUNT_NUM_RE.finditer(record.content or ""):
        num_str = m.group(1).replace(",", "")
        try:
            _add_val(m.group(0).strip(), float(num_str))
        except ValueError:
            pass

    # Merge spaCy MONEY / CARDINAL + scaled-number extractions ("INR 25k", "twenty-five thousand rupees")
    sig = nlp_sig if nlp_sig is not None else extract_nlp_signals(record.content or "")
    for raw_m, val_m in sig.get("monetary_amounts", []):
        _add_val(raw_m, val_m)

    return amounts


def _get_entity_values(record: EvidenceRecord, entity_type: str) -> List[str]:
    return [
        e["normalized_value"]
        for e in (record.entities_json or [])
        if e.get("entity_type") == entity_type
    ]


def _determine_auth_polarity(
    content: str,
    stance_label: str,
    stance_probs: Dict[str, float],
    nlp_sig: Dict[str, Any],
) -> Tuple[str, float, str]:
    """Combine ML stance classification with spaCy dependency negation cues."""
    low = (content or "").lower()
    p_aff = float(stance_probs.get("AFFIRMATIVE", 0.0))
    p_den = float(stance_probs.get("DENIAL_DISPUTE", 0.0))

    if nlp_sig.get("is_negated_auth"):
        cues = ", ".join(nlp_sig.get("negation_cues", [])[:2]) or "negated_predicate"
        return "DENIAL", max(p_den, 0.78), f"spaCy negation ({cues})"

    if stance_label == "DENIAL_DISPUTE" and p_den >= 0.45:
        return "DENIAL", p_den, f"ML stance DENIAL_DISPUTE (p={p_den:.2f})"

    if any(w in low for w in DENIAL_WORDS) and "not unauthorized" not in low:
        return "DENIAL", max(p_den, 0.70), "lexical denial cue"

    if nlp_sig.get("is_affirmed_auth") and p_aff >= 0.32:
        return "AFFIRMATIVE", max(p_aff, 0.72), f"spaCy predicate + ML stance (p={p_aff:.2f})"

    if stance_label == "AFFIRMATIVE" and p_aff >= 0.48:
        return "AFFIRMATIVE", p_aff, f"ML stance AFFIRMATIVE (p={p_aff:.2f})"

    if any(w in low for w in AFFIRM_WORDS):
        return "AFFIRMATIVE", max(p_aff, 0.66), "lexical affirmation cue"

    return "NEUTRAL", max(stance_probs.get("NEUTRAL", 0.5), 0.5), "neutral"


def analyze_consistency(
    investigation_id: str,
    evidence_files: List[EvidenceFile],
    records: List[EvidenceRecord],
    timeline_events: List[TimelineEvent],
) -> List[ConsistencyFinding]:
    """Compare records across sources using ML stance/NER/outlier checks and generate explainable findings."""
    findings: List[ConsistencyFinding] = []
    seen_keys = set()

    def add_finding(
        inc_type: str,
        title: str,
        explanation: str,
        severity: str,
        uncertainty: str,
        rec_a: EvidenceRecord,
        rec_b: Optional[EvidenceRecord],
        methodology: str,
        dedupe_key: str,
    ) -> None:
        if dedupe_key in seen_keys:
            return
        seen_keys.add(dedupe_key)
        findings.append(
            ConsistencyFinding(
                id=generate_id("CON"),
                investigation_id=investigation_id,
                inconsistency_type=inc_type,
                title=title,
                explanation=explanation,
                severity=severity,
                uncertainty_indicator=uncertainty,
                record_a_id=rec_a.id,
                record_a_evidence_id=rec_a.evidence_id,
                record_a_source=rec_a.source_filename,
                record_a_location=rec_a.page_or_row,
                record_a_summary=rec_a.content[:400],
                record_b_id=rec_b.id if rec_b else None,
                record_b_evidence_id=rec_b.evidence_id if rec_b else None,
                record_b_source=rec_b.source_filename if rec_b else None,
                record_b_location=rec_b.page_or_row if rec_b else None,
                record_b_summary=rec_b.content[:400] if rec_b else None,
                matching_methodology=methodology,
                review_status="PENDING",
            )
        )

    # Precompute NLP signals + ML stance predictions once per record
    nlp_by_rec: Dict[str, Dict[str, Any]] = {r.id: extract_nlp_signals(r.content or "") for r in records}
    stance_preds = classify_domain_texts(
        "authorization_stance",
        AUTHORIZATION_STANCE_EXEMPLARS,
        [r.content or "" for r in records],
    )
    polarity_by_rec: Dict[str, Tuple[str, float, str, str]] = {}
    for rec, (lbl, _, probs, st_backend) in zip(records, stance_preds):
        pol, p_score, pol_reason = _determine_auth_polarity(rec.content or "", lbl, probs, nlp_by_rec[rec.id])
        polarity_by_rec[rec.id] = (pol, p_score, pol_reason, st_backend)

    # Precompute cross-record semantic similarity matrix for semantic pairing beyond exact IDs
    sem_matrix = None
    emb_backend = "none"
    if len(records) >= 2:
        emb_vecs, emb_backend = ensure_record_embeddings(records)
        sem_matrix = pairwise_cosine_matrix(emb_vecs)

    # Index records by Transaction ID and Account ID
    by_txn: Dict[str, List[EvidenceRecord]] = {}
    by_acc: Dict[str, List[EvidenceRecord]] = {}
    for rec in records:
        for txn in _get_entity_values(rec, "TRANSACTION_ID"):
            by_txn.setdefault(txn, []).append(rec)
        for acc in _get_entity_values(rec, "ACCOUNT_ID"):
            by_acc.setdefault(acc, []).append(rec)

    # 1. TRANSACTION_MISMATCH, TIMESTAMP_MISMATCH, CONFLICTING_STATEMENTS across shared TXNs
    ts_candidate_pairs: List[Tuple[str, EvidenceRecord, EvidenceRecord, float]] = []
    flagged_conflict_pairs = set()

    for txn_id, group in by_txn.items():
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                ra, rb = group[i], group[j]
                if ra.evidence_id == rb.evidence_id:
                    continue

                # Check amount discrepancies (hybrid regex + spaCy MONEY/scaled numbers)
                amts_a = _extract_numeric_amounts(ra, nlp_by_rec.get(ra.id))
                amts_b = _extract_numeric_amounts(rb, nlp_by_rec.get(rb.id))
                if amts_a and amts_b:
                    vals_a = {v for _, v in amts_a}
                    vals_b = {v for _, v in amts_b}
                    if vals_a.isdisjoint(vals_b):
                        disp_a = ", ".join(s for s, _ in amts_a)
                        disp_b = ", ".join(s for s, _ in amts_b)
                        pair = tuple(sorted([ra.id, rb.id]))
                        add_finding(
                            "TRANSACTION_MISMATCH",
                            f"Transaction amount discrepancy for {txn_id}",
                            (
                                f"Both '{ra.source_filename}' ({ra.page_or_row}) and '{rb.source_filename}' ({rb.page_or_row}) "
                                f"reference {txn_id}, but list different amounts ({disp_a} vs {disp_b}). "
                                "This could arise from fee deductions, partial settlements, clerical entry error, or altered reporting, "
                                "and requires investigator verification against primary bank statements."
                            ),
                            "HIGH",
                            "MODERATE_UNCERTAINTY (hybrid NER + numeric comparison)",
                            ra,
                            rb,
                            "Exact Transaction ID match + spaCy NER/scaled numeric currency comparison",
                            f"TXN_AMT:{txn_id}:{pair}",
                        )

                # Collect timestamp pairs for outlier + threshold evaluation
                if ra.timestamp_normalized and rb.timestamp_normalized:
                    diff_mins = abs((ra.timestamp_normalized - rb.timestamp_normalized).total_seconds()) / 60.0
                    ts_candidate_pairs.append((txn_id, ra, rb, diff_mins))

                # Check conflicting authorization/status statements via spaCy negation + ML stance classifier
                pol_a, score_a, reason_a, st_backend = polarity_by_rec[ra.id]
                pol_b, score_b, reason_b, _ = polarity_by_rec[rb.id]
                if {pol_a, pol_b} == {"AFFIRMATIVE", "DENIAL"}:
                    pair = tuple(sorted([ra.id, rb.id]))
                    flagged_conflict_pairs.add(pair)
                    contrast_conf = round((score_a + score_b) / 2.0, 2)
                    add_finding(
                        "CONFLICTING_STATEMENTS",
                        f"Conflicting authorization status reported for {txn_id}",
                        (
                            f"'{ra.source_filename}' ({reason_a}) and '{rb.source_filename}' ({reason_b}) "
                            f"express contrasting assertions regarding authorization of {txn_id} "
                            f"(AI contrast={contrast_conf:.2f}). Investigator review of original communications and authentication logs is recommended."
                        ),
                        "HIGH",
                        f"MODERATE_UNCERTAINTY (AI stance contrast={contrast_conf:.2f})",
                        ra,
                        rb,
                        f"Shared Transaction ID + {st_backend} & spaCy dependency negation",
                        f"TXN_STMT:{txn_id}:{pair}",
                    )

    if ts_candidate_pairs:
        outlier_flags, outlier_backend = detect_temporal_outliers([p[3] for p in ts_candidate_pairs])
        for (txn_id, ra, rb, diff_mins), is_outlier in zip(ts_candidate_pairs, outlier_flags):
            if diff_mins >= 45 or is_outlier:
                pair = tuple(sorted([ra.id, rb.id]))
                add_finding(
                    "TIMESTAMP_MISMATCH",
                    f"Timestamp discrepancy of {diff_mins:.0f} mins on {txn_id}",
                    (
                        f"Records referencing {txn_id} show timestamps differing by {diff_mins:.0f} minutes: "
                        f"'{ra.source_filename}' records '{ra.timestamp_raw}' whereas '{rb.source_filename}' records '{rb.timestamp_raw}'. "
                        "Timestamp differences may reflect local device clock drift, timezone conversion omissions, or asynchronous batch logging; "
                        "further corroboration is needed before drawing conclusions."
                    ),
                    "HIGH" if diff_mins >= 90 else "MEDIUM",
                    f"MODERATE_UNCERTAINTY (UTC delta + {outlier_backend})",
                    ra,
                    rb,
                    f"Shared Transaction ID + UTC delta & {outlier_backend}",
                    f"TXN_TS:{txn_id}:{pair}",
                )

    # 1b. Cross-source semantic conflict detection (even when explicit TXN ID is omitted in one source)
    if sem_matrix is not None and len(records) >= 2:
        for i in range(len(records)):
            ra = records[i]
            pol_a, score_a, reason_a, st_backend = polarity_by_rec[ra.id]
            if pol_a == "NEUTRAL":
                continue
            ents_a = {
                (e.get("entity_type"), e.get("normalized_value"))
                for e in (ra.entities_json or [])
                if e.get("entity_type") in {"ACCOUNT_ID", "PERSON", "EMAIL", "TRANSACTION_ID"}
            }
            for j in range(i + 1, len(records)):
                rb = records[j]
                if ra.evidence_id == rb.evidence_id:
                    continue
                pair = tuple(sorted([ra.id, rb.id]))
                if pair in flagged_conflict_pairs:
                    continue
                pol_b, score_b, reason_b, _ = polarity_by_rec[rb.id]
                if {pol_a, pol_b} != {"AFFIRMATIVE", "DENIAL"}:
                    continue
                sem_sim = float(sem_matrix[i][j])
                ents_b = {
                    (e.get("entity_type"), e.get("normalized_value"))
                    for e in (rb.entities_json or [])
                    if e.get("entity_type") in {"ACCOUNT_ID", "PERSON", "EMAIL", "TRANSACTION_ID"}
                }
                shared_ents = ents_a & ents_b
                if sem_sim >= 0.52 or (shared_ents and sem_sim >= 0.30):
                    flagged_conflict_pairs.add(pair)
                    contrast_conf = round((score_a + score_b) / 2.0, 2)
                    shared_label = ", ".join(v for _, v in sorted(shared_ents)[:2]) or "semantic context"
                    add_finding(
                        "CONFLICTING_STATEMENTS",
                        f"Cross-source authorization conflict ({shared_label})",
                        (
                            f"'{ra.source_filename}' ({reason_a}) and '{rb.source_filename}' ({reason_b}) "
                            f"appear semantically linked (sim={sem_sim:.2f}, anchor={shared_label}) yet convey opposing "
                            "authorization stances. Requires human verification."
                        ),
                        "HIGH" if shared_ents else "MEDIUM",
                        f"MODERATE_UNCERTAINTY (AI semantic sim={sem_sim:.2f}, stance={contrast_conf:.2f})",
                        ra,
                        rb,
                        f"Semantic pairing ({emb_backend}, sim={sem_sim:.2f}) + {st_backend} & spaCy negation",
                        f"SEM_STMT:{pair}",
                    )

    # 2. ENTITY_MISMATCH across shared Account IDs (conflicting person associations)
    for acc_id, group in by_acc.items():
        if len(group) < 2:
            continue
        people_by_rec = [(r, set(_get_entity_values(r, "PERSON"))) for r in group if _get_entity_values(r, "PERSON")]
        for i in range(len(people_by_rec)):
            for j in range(i + 1, len(people_by_rec)):
                ra, pa = people_by_rec[i]
                rb, pb = people_by_rec[j]
                if ra.evidence_id == rb.evidence_id:
                    continue
                if pa and pb and pa.isdisjoint(pb):
                    pair = tuple(sorted([ra.id, rb.id]))
                    add_finding(
                        "ENTITY_MISMATCH",
                        f"Multiple distinct persons linked to {acc_id}",
                        (
                            f"Account identifier {acc_id} appears alongside '{', '.join(sorted(pa))}' in '{ra.source_filename}' "
                            f"and '{', '.join(sorted(pb))}' in '{rb.source_filename}'. This may represent a beneficiary/sender relationship, "
                            "shared corporate account, or identity mismatch requiring human review."
                        ),
                        "MEDIUM",
                        "MODERATE_UNCERTAINTY (entity co-occurrence)",
                        ra,
                        rb,
                        "Shared Account ID + distinct PERSON entity co-occurrence",
                        f"ACC_PERSON:{acc_id}:{pair}",
                    )

    # 3. METADATA_DISCREPANCY (e.g. Email header Date vs body timestamp or multi-IP auth)
    rec_map = {r.id: r for r in records}
    for ev in evidence_files:
        if ev.file_format == "EML":
            meta = ev.metadata_json or {}
            if meta.get("date") and meta.get("x_originating_ip"):
                sender_email = (meta.get("from") or "").lower()
                x_ip = meta.get("x_originating_ip", "").strip("[] ")
                for rec in records:
                    if rec.evidence_id == ev.id:
                        continue
                    ips = _get_entity_values(rec, "IP_ADDRESS")
                    emails = _get_entity_values(rec, "EMAIL")
                    if x_ip and ips and x_ip not in ips and any(em in sender_email for em in emails):
                        header_rec = next((r for r in records if r.evidence_id == ev.id), None)
                        if header_rec:
                            add_finding(
                                "METADATA_DISCREPANCY",
                                f"Originating IP differs between email header and log for {ev.original_filename}",
                                (
                                    f"Email header in '{ev.original_filename}' lists X-Originating-IP '{x_ip}', whereas "
                                    f"'{rec.source_filename}' ({rec.page_or_row}) associates the same account/email with IP '{', '.join(ips)}'. "
                                    "Different IPs may reflect VPN usage, mobile roaming, proxy relays, or separate sessions."
                                ),
                                "MEDIUM",
                                "MODERATE_UNCERTAINTY (metadata header vs log IP)",
                                header_rec,
                                rec,
                                "EML X-Originating-IP metadata vs log IP comparison",
                                f"META_IP:{ev.id}:{rec.id}",
                            )

    # 4. MISSING_INFORMATION (missing timestamps from ChronoTrace)
    for evt in timeline_events:
        if evt.timestamp_status == "MISSING_TIMESTAMP":
            rec = rec_map.get(evt.record_id)
            if rec:
                add_finding(
                    "MISSING_INFORMATION",
                    f"Missing or incomplete timestamp in {evt.source_filename} ({evt.source_location})",
                    (
                        f"Record '{evt.source_location}' in '{evt.source_filename}' lacks a complete parseable timestamp "
                        f"(raw value: '{evt.original_timestamp or 'None'}'). Without a verified timestamp, chronological placement "
                        "carries elevated uncertainty and requires corroborating log entries."
                    ),
                    "LOW",
                    "HIGH_UNCERTAINTY (missing temporal field)",
                    rec,
                    None,
                    "ChronoTrace timestamp completeness check",
                    f"MISSING_TS:{rec.id}",
                )

    return findings
