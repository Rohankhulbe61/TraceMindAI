"""Engine 3: EvidenceX - Explainable cross-source consistency and discrepancy analysis."""

from app.services.performance import timed
from app.services.text_features import unresolved_authorization
from datetime import datetime, timezone
import ipaddress
import re
from typing import Any, Dict, List, Optional, Tuple

from app.models.entities import ConsistencyFinding, EvidenceFile, EvidenceRecord, TimelineEvent
from app.services.ai_models import (
    AUTHORIZATION_STANCE_EXEMPLARS,
    classify_domain_texts,
    detect_temporal_outliers,
    extract_nlp_signals,
)
from app.services.embedding_service import ensure_record_embeddings
from app.utils.security import generate_id


AMOUNT_NUM_RE = re.compile(r"(?:₹|INR|Rs\.?|USD|\$)\s?([\d,]+(?:\.\d{1,2})?)", re.IGNORECASE)
AFFIRM_WORDS = ("authorized", "approved", "confirmed", "valid", "verified", "initiated by user")
DENIAL_WORDS = ("unauthorized", "not authorized", "never requested", "did not initiate", "denied", "disputed")


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Normalize SQLite-naive or Postgres-aware datetimes into UTC for safe comparison."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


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

    if unresolved_authorization(content):
        return "NEUTRAL", 0.5, "authorization unresolved or queried"

    if re.search(
        r"\b(?:neither|nobody|no one|wasn['’]t me|was not me)\b[^.;!?]{0,55}"
        r"\b(?:agreed|approved|consented|authori[sz]ed)\b"
        r"|\b(?:refused|withheld|declined) (?:my |their |the )?(?:permission|approval|consent)\b",
        low,
    ):
        return "DENIAL", max(p_den, .7), "explicit refusal or denied attribution"
    if nlp_sig.get("is_negated_auth"):
        cues = ", ".join(nlp_sig.get("negation_cues", [])[:2]) or "negated_predicate"
        return "DENIAL", max(p_den, 0.78), f"spaCy negation ({cues})"

    if stance_label == "DENIAL_DISPUTE" and p_den >= 0.45:
        return "DENIAL", p_den, f"ML stance DENIAL_DISPUTE (p={p_den:.2f})"

    if any(w in low for w in DENIAL_WORDS) and "not unauthorized" not in low:
        return "DENIAL", max(p_den, 0.70), "lexical denial cue"

    if re.search(r"\b(?:checksum|digest|certificate|file hash|signature validation)\b", low) and not re.search(
        r"\b(?:approv\w*|consent\w*|authori[sz]\w*)\b", low
    ):
        return "NEUTRAL", .5, "technical verification alone does not establish authorization"
    if nlp_sig.get("is_affirmed_auth") and p_aff >= 0.32:
        return "AFFIRMATIVE", max(p_aff, 0.72), f"spaCy predicate + ML stance (p={p_aff:.2f})"

    # A model score alone cannot turn routine record metadata into consent.
    assertion = re.search(
        r"\b(?:authori[sz]ed|approved|consented|granted|agreed|sanctioned|signed off|"
        r"(?:authori[sz]ation|consent|approval|permission) (?:was |is |has been )?(?:given|granted|provided)|"
        r"(?:gave|given) (?:written |explicit |my |the )?(?:consent|permission|go-ahead)|(?:received|had) (?:my |their )?(?:full |explicit )?approval|with my (?:express )?(?:permission|consent))\b",
        low,
    )
    if stance_label == "AFFIRMATIVE" and p_aff >= 0.48 and assertion:
        return "AFFIRMATIVE", p_aff, f"ML stance AFFIRMATIVE (p={p_aff:.2f})"

    if any(w in low for w in AFFIRM_WORDS):
        return "AFFIRMATIVE", max(p_aff, 0.66), "lexical affirmation cue"

    return "NEUTRAL", max(stance_probs.get("NEUTRAL", 0.5), 0.5), "neutral"


@timed("analyze_consistency")
def analyze_consistency(
    investigation_id: str,
    evidence_files: List[EvidenceFile],
    records: List[EvidenceRecord],
    timeline_events: List[TimelineEvent],
    *, nlp_by_rec=None,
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
                inconsistency_type=(inc_type or "")[:64],
                title=(title or "")[:255],
                explanation=explanation,
                severity=(severity or "")[:32],
                uncertainty_indicator=(uncertainty or "")[:128],
                record_a_id=rec_a.id,
                record_a_evidence_id=rec_a.evidence_id,
                record_a_source=(rec_a.source_filename or "")[:255],
                record_a_location=(rec_a.page_or_row or "")[:64],
                record_a_summary=(rec_a.content or "")[:400],
                record_b_id=rec_b.id if rec_b else None,
                record_b_evidence_id=rec_b.evidence_id if rec_b else None,
                record_b_source=(rec_b.source_filename or "")[:255] if rec_b else None,
                record_b_location=(rec_b.page_or_row or "")[:64] if rec_b else None,
                record_b_summary=(rec_b.content or "")[:400] if rec_b else None,
                matching_methodology=(methodology or "")[:255],
                review_status="PENDING",
            )
        )

    # Precompute NLP signals + ML stance predictions once per record
    if nlp_by_rec is None:
        nlp_by_rec = {r.id: extract_nlp_signals(r.content or "") for r in records}
    stance_preds = classify_domain_texts(
        "authorization_stance",
        AUTHORIZATION_STANCE_EXEMPLARS,
        [r.content or "" for r in records],
    )
    polarity_by_rec: Dict[str, Tuple[str, float, str, str]] = {}
    for rec, (lbl, _, probs, st_backend) in zip(records, stance_preds):
        pol, p_score, pol_reason = _determine_auth_polarity(rec.content or "", lbl, probs, nlp_by_rec[rec.id])
        polarity_by_rec[rec.id] = (pol, p_score, pol_reason, st_backend)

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
                ta_utc = _as_utc(ra.timestamp_normalized)
                tb_utc = _as_utc(rb.timestamp_normalized)
                if ta_utc and tb_utc:
                    diff_mins = abs((ta_utc - tb_utc).total_seconds()) / 60.0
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
        # Compare like source pairs. A slow batch feed should not set the baseline
        # for unrelated interactive evidence. Small groups use only the review rule.
        groups = {}
        for i, (_, left, right, _) in enumerate(ts_candidate_pairs):
            key = tuple(sorted((left.evidence_id, right.evidence_id)))
            groups.setdefault(key, []).append(i)
        decisions = [(False, "45 minute review threshold")] * len(ts_candidate_pairs)
        for indices in groups.values():
            if len({ts_candidate_pairs[i][0] for i in indices}) < 6:
                continue
            flags, method = detect_temporal_outliers([ts_candidate_pairs[i][3] for i in indices])
            for i, flag in zip(indices, flags, strict=True):
                decisions[i] = flag, f"source pair {method} (n={len(indices)})"
        for (txn_id, ra, rb, diff_mins), (is_outlier, outlier_backend) in zip(
            ts_candidate_pairs, decisions, strict=True
        ):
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
    if len({r.evidence_id for r in records}) >= 2:
        emb_vecs, emb_backend = ensure_record_embeddings(records)
        ents_by_rec = {
            r.id: {
                (e.get("entity_type"), e.get("normalized_value"))
                for e in (r.entities_json or [])
                if e.get("normalized_value") and e.get("entity_type") in {"ACCOUNT_ID", "PERSON", "EMAIL", "TRANSACTION_ID"}
            }
            for r in records
        }
        non_neutral_indices = [
            idx for idx, r in enumerate(records)
            if polarity_by_rec[r.id][0] != "NEUTRAL"
        ]
        postings = {}
        for i in non_neutral_indices:
            for key in ents_by_rec[records[i].id]:
                postings.setdefault(key, []).append(i)
        for i in non_neutral_indices:
            ra = records[i]
            pol_a, score_a, reason_a, st_backend = polarity_by_rec[ra.id]
            ents_a = ents_by_rec[ra.id]
            candidates = {j for key in ents_a for j in postings[key] if j > i}
            for j in sorted(candidates):
                rb = records[j]
                if ra.evidence_id == rb.evidence_id:
                    continue
                pair = tuple(sorted([ra.id, rb.id]))
                if pair in flagged_conflict_pairs:
                    continue
                pol_b, score_b, reason_b, _ = polarity_by_rec[rb.id]
                if {pol_a, pol_b} != {"AFFIRMATIVE", "DENIAL"}:
                    continue
                ents_b = ents_by_rec[rb.id]
                shared_ents = ents_a & ents_b
                tx_a = {v for k, v in ents_a if k == "TRANSACTION_ID"}
                tx_b = {v for k, v in ents_b if k == "TRANSACTION_ID"}
                if tx_a and tx_b and tx_a.isdisjoint(tx_b):
                    continue
                a, b = emb_vecs[i], emb_vecs[j]
                if isinstance(a, dict):
                    sem_sim = sum(v*b.get(k, 0) for k, v in a.items())
                else:
                    import numpy as np
                    sem_sim = float(np.dot(a, b) / max(1e-12, np.linalg.norm(a)*np.linalg.norm(b)))
                if sem_sim >= 0.30:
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

    # 3. METADATA_DISCREPANCY (e.g. Email X-Originating-IP vs logs, missing EML transport headers, cross-log IP shifts)
    rec_map = {r.id: r for r in records}
    ev_map = {e.id: e for e in evidence_files}
    for ev in evidence_files:
        if ev.file_format == "EML":
            meta = ev.metadata_json or {}
            header_rec = next((r for r in records if r.evidence_id == ev.id), None)
            missing_hdrs = meta.get("missing_transport_headers") or []
            if missing_hdrs and header_rec:
                add_finding(
                    "MISSING_INFORMATION",
                    f"Missing email transport/authentication headers in {ev.original_filename}",
                    (
                        f"Email header in '{ev.original_filename}' ({header_rec.page_or_row}) omits server transport and "
                        f"authentication headers ({', '.join(missing_hdrs)}). Without relay Received headers or SPF/DKIM/DMARC "
                        "records, sender IP origin and mail-server authenticity require external gateway logs for verification."
                    ),
                    "MEDIUM",
                    "HIGH_UNCERTAINTY (missing email transport provenance)",
                    header_rec,
                    None,
                    "RFC-822 EML transport & authentication header completeness check",
                    f"EML_MISSING_HDRS:{ev.id}",
                )

            if meta.get("date") and meta.get("x_originating_ip"):
                sender_email = (meta.get("from") or "").lower()
                x_ip = meta.get("x_originating_ip", "").strip("[] ")
                for rec in records:
                    if rec.evidence_id == ev.id:
                        continue
                    ips = _get_entity_values(rec, "IP_ADDRESS")
                    emails = _get_entity_values(rec, "EMAIL")
                    if x_ip and ips and x_ip not in ips and any(em in sender_email for em in emails):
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

    # 3b. Cross-source user IP / location shift & log corroboration checks
    def _is_private_ip(ip_str: str) -> bool:
        try:
            return ipaddress.ip_address(ip_str).is_private
        except ValueError:
            return False

    recs_by_user_ip: Dict[str, List[EvidenceRecord]] = {}
    for rec in records:
        struct = rec.structured_json or {}
        if struct.get("is_metadata_header"):
            continue
        ips = _get_entity_values(rec, "IP_ADDRESS")
        if not ips:
            continue
        user_val = str(struct.get("user") or "").strip().lower()
        if not user_val:
            persons = _get_entity_values(rec, "PERSON")
            user_val = persons[0] if persons else ""
        if user_val:
            recs_by_user_ip.setdefault(user_val, []).append(rec)

    for user_key, u_recs in recs_by_user_ip.items():
        by_ip: Dict[str, List[EvidenceRecord]] = {}
        assigned_only_ips: set[str] = set()
        src_or_dst_ips: set[str] = set()
        for r in u_recs:
            content_str = r.content or ""
            assigned_matches = set(re.findall(r"\bassigned_ip=(\d{1,3}(?:\.\d{1,3}){3})\b", content_str))
            for ip in _get_entity_values(r, "IP_ADDRESS"):
                by_ip.setdefault(ip, []).append(r)
                if ip in assigned_matches and f"src_ip={ip}" not in content_str and f"dst_ip={ip}" not in content_str:
                    assigned_only_ips.add(ip)
                else:
                    src_or_dst_ips.add(ip)
        ip_keys = sorted(ip for ip in by_ip if ip in src_or_dst_ips or ip not in assigned_only_ips)
        if len(ip_keys) >= 2:
            # Prioritize anomalous external/public IP transitions and explicit location mismatches
            ordered_pairs = []
            for idx_a in range(len(ip_keys)):
                for idx_b in range(idx_a + 1, len(ip_keys)):
                    ip_a, ip_b = ip_keys[idx_a], ip_keys[idx_b]
                    ra = sorted(
                        by_ip[ip_a],
                        key=lambda r: (0 if "success" in (r.content or "").lower() else 1, _as_utc(r.timestamp_normalized).timestamp() if r.timestamp_normalized else 0.0),
                    )[0]
                    rb = sorted(
                        by_ip[ip_b],
                        key=lambda r: (0 if "success" in (r.content or "").lower() else 1, _as_utc(r.timestamp_normalized).timestamp() if r.timestamp_normalized else 0.0),
                    )[0]
                    loc_a = (ra.structured_json or {}).get("location") or "unspecified location"
                    loc_b = (rb.structured_json or {}).get("location") or "unspecified location"
                    distinct_real_locs = (
                        loc_a != loc_b
                        and loc_a != "unspecified location"
                        and loc_b != "unspecified location"
                    )
                    has_public_ip = (not _is_private_ip(ip_a)) or (not _is_private_ip(ip_b))
                    if not distinct_real_locs and not has_public_ip:
                        continue
                    priority = (0 if distinct_real_locs else 1, 0 if has_public_ip else 1)
                    ordered_pairs.append((priority, ip_a, ip_b, ra, rb, loc_a, loc_b))
            ordered_pairs.sort(key=lambda item: item[0])
            for _, ip_a, ip_b, ra, rb, loc_a, loc_b in ordered_pairs[:2]:
                delta_note = ""
                ta_utc = _as_utc(ra.timestamp_normalized)
                tb_utc = _as_utc(rb.timestamp_normalized)
                if ta_utc and tb_utc:
                    mins = abs((tb_utc - ta_utc).total_seconds()) / 60.0
                    delta_note = f" within {mins:.0f} minutes"
                add_finding(
                    "ENTITY_MISMATCH",
                    f"Concurrent/rapid IP and location shift indicator for {user_key}: {ip_a} vs {ip_b}",
                    (
                        f"User '{user_key}' appears alongside IP {ip_a} (reported location '{loc_a}') in '{ra.source_filename}' ({ra.page_or_row}) "
                        f"and IP {ip_b} (reported location '{loc_b}') in '{rb.source_filename}' ({rb.page_or_row}){delta_note}. "
                        "IP geolocation is an investigative indicator requiring verification (e.g., via VPN, proxy, DHCP, or ISP logs) — "
                        "never proof of physical location or user identity."
                    ),
                    "HIGH",
                    "MODERATE_UNCERTAINTY (IP geolocation indicator; requires network/ISP verification)",
                    ra,
                    rb,
                    "Exact user & IPv4 entity extraction + UTC temporal window check",
                    f"IP_SHIFT:{user_key}:{ip_a}:{ip_b}",
                )

    # 3c. Employee statement / narrative claims vs primary authentication & chat records
    statement_recs = [
        r for r in records
        if "statement" in (r.source_filename or "").lower() or (ev_map.get(r.evidence_id) and ev_map[r.evidence_id].file_format == "DOCX")
    ]
    auth_success_recs = [
        r for r in records
        if (ev_map.get(r.evidence_id) and ev_map[r.evidence_id].file_format == "CSV")
        and any(w in (r.content or "").lower() for w in ("success", "authentication", "mailbox access", "mailbox read"))
        and _get_entity_values(r, "IP_ADDRESS")
    ]
    for st_rec in statement_recs:
        st_low = (st_rec.content or "").lower()
        st_locs = set(_get_entity_values(st_rec, "LOCATION"))
        pol_st, _, reason_st, st_backend = polarity_by_rec.get(st_rec.id, ("NEUTRAL", 0.5, "neutral", "none"))
        has_negative_cue = any(
            neg in st_low
            for neg in ("do not recogni", "did not knowingly", "not ", "never ", "unauthori", "without ", "dispute")
        )
        is_denial_claim = has_negative_cue and (
            pol_st == "DENIAL"
            or "do not recognise" in st_low
            or "do not recognize" in st_low
            or "did not knowingly" in st_low
        )
        if is_denial_claim and auth_success_recs:
            # Prefer external/anomalous login log (after baseline) matching mentioned location or non-baseline login
            ordered_logs = sorted(
                auth_success_recs,
                key=lambda lr: (
                    0 if "login" in (lr.source_filename or "").lower() else 1,
                    1 if lr.record_index == 0 and "login" in (lr.source_filename or "").lower() else 0,
                    lr.record_index,
                ),
            )
            matched_log = next(
                (lr for lr in ordered_logs if st_locs & set(_get_entity_values(lr, "LOCATION"))),
                None,
            )
            if not matched_log and ("password" in st_low or "login" in st_low):
                matched_log = next(
                    (lr for lr in ordered_logs if "login" in (lr.content or "").lower() or "authentication" in (lr.content or "").lower()),
                    None,
                )
            if matched_log:
                ips_str = ", ".join(_get_entity_values(matched_log, "IP_ADDRESS"))
                locs_str = ", ".join(_get_entity_values(matched_log, "LOCATION")) or "logged endpoint"
                claim_kind = "location non-recognition" if st_locs else "credential non-disclosure"
                add_finding(
                    "CONFLICTING_STATEMENTS",
                    f"Statement {claim_kind} ({st_rec.page_or_row}) vs logged access ({ips_str})",
                    (
                        f"'{st_rec.source_filename}' ({st_rec.page_or_row}) states {claim_kind} "
                        f"({reason_st}), whereas '{matched_log.source_filename}' ({matched_log.page_or_row}) records successful "
                        f"activity from {ips_str} ({locs_str}) at {matched_log.timestamp_raw}. Requires verification to distinguish compromised credentials from benign remote access."
                    ),
                    "HIGH",
                    "MODERATE_UNCERTAINTY (employee statement vs primary server log)",
                    st_rec,
                    matched_log,
                    f"Statement denial analysis ({st_backend}) vs authenticated IP/location log",
                    f"STMT_AUTH_CONFLICT:{st_rec.id}:{matched_log.id}",
                )

    # Compare narrative time approximation vs dated chat/log escalation of the same observation
    chat_alert_recs = [
        r for r in records
        if "chat" in (r.source_filename or "").lower()
        and r.timestamp_normalized is not None
        and any(w in (r.content or "").lower() for w in ("accessed my mailbox", "unauthorised", "unauthorized", "suspicious"))
    ]
    for st_rec in statement_recs:
        if not st_rec.timestamp_normalized:
            continue
        if not any(w in (st_rec.content or "").lower() for w in ("unusual activity", "mailbox", "noticed")):
            continue
        for ch_rec in chat_alert_recs:
            st_utc = _as_utc(st_rec.timestamp_normalized)
            ch_utc = _as_utc(ch_rec.timestamp_normalized)
            if not (st_utc and ch_utc):
                continue
            diff_mins = abs((st_utc - ch_utc).total_seconds()) / 60.0
            if 2.0 <= diff_mins <= 30.0:
                add_finding(
                    "TIMESTAMP_MISMATCH",
                    f"Minor reporting time variance ({diff_mins:.0f} mins): statement vs chat escalation",
                    (
                        f"'{ch_rec.source_filename}' ({ch_rec.page_or_row}) records concern at '{ch_rec.timestamp_raw}', "
                        f"whereas '{st_rec.source_filename}' ({st_rec.page_or_row}) states unusual mailbox activity at "
                        f"approximately '{st_rec.timestamp_raw}' ({diff_mins:.0f}-minute difference). "
                        "Consistent with approximate human recall versus system chat timestamps."
                    ),
                    "LOW",
                    "LOW_UNCERTAINTY (recall approximation vs recorded chat time)",
                    st_rec,
                    ch_rec,
                    "Normalized UTC timestamp delta between narrative statement and chat log",
                    f"STMT_CHAT_TIME:{min(st_rec.id, ch_rec.id)}:{max(st_rec.id, ch_rec.id)}",
                )

    # 3d. Incident report vs primary machine telemetry completeness & omissions
    report_recs = [r for r in records if "incident" in (r.source_filename or "").lower() or "report" in (r.source_filename or "").lower()]
    if report_recs:
        report_filename = report_recs[0].source_filename
        report_full = " ".join((r.content or "").lower() for r in report_recs)
        report_anchor = next((r for r in report_recs if "summary" in (r.content or "").lower() or "it records" in (r.content or "").lower()), report_recs[0])

        # Identify primary technical log events omitted from the IT incident summary
        primary_csv_recs = [
            r for r in records
            if ev_map.get(r.evidence_id) and ev_map[r.evidence_id].file_format == "CSV" and r.timestamp_raw
        ]
        for csv_rec in primary_csv_recs:
            hm_match = re.search(r"\b(\d{2}:\d{2})\b", csv_rec.timestamp_raw or "")
            if not hm_match:
                continue
            hm = hm_match.group(1)
            if hm not in report_full:
                add_finding(
                    "METADATA_DISCREPANCY",
                    f"Incident report omits primary log event at {hm} ({csv_rec.source_filename})",
                    (
                        f"'{csv_rec.source_filename}' ({csv_rec.page_or_row}) documents event '{csv_rec.content[:140]}' at {csv_rec.timestamp_raw}, "
                        f"which is not listed in '{report_filename}'. Narrative IT summaries frequently omit baseline or follow-on network events and should be reconciled with raw logs."
                    ),
                    "MEDIUM",
                    "LOW_UNCERTAINTY (deterministic timestamp/activity coverage comparison)",
                    report_anchor,
                    csv_rec,
                    "Incident report timeline bullet coverage vs primary CSV log timestamps",
                    f"REPORT_OMITS_LOG:{csv_rec.id}",
                )

    # 3e. Granular network actions without corresponding application audit logs
    login_ts_set = {
        (r.timestamp_normalized.strftime("%Y-%m-%d %H:%M") if r.timestamp_normalized else "")
        for r in records
        if "login" in (r.source_filename or "").lower() and r.timestamp_normalized
    }
    for net_rec in records:
        if "network" in (net_rec.source_filename or "").lower() and net_rec.timestamp_normalized:
            net_min = net_rec.timestamp_normalized.strftime("%Y-%m-%d %H:%M")
            low_n = (net_rec.content or "").lower()
            if net_min not in login_ts_set and any(act in low_n for act in ("mailbox search", "session activity")):
                add_finding(
                    "MISSING_INFORMATION",
                    f"Mail-server detail log missing for {net_rec.source_filename} ({net_rec.page_or_row})",
                    (
                        f"'{net_rec.source_filename}' ({net_rec.page_or_row}) records '{net_rec.content}' at {net_rec.timestamp_raw}, "
                        "but no fine-grained mailbox search query, accessed folder, or session audit log entry appears in authentication logs or uploaded server exports."
                    ),
                    "MEDIUM",
                    "HIGH_UNCERTAINTY (missing granular server-side audit log)",
                    net_rec,
                    None,
                    "Network telemetry vs application/authentication audit log cross-check",
                    f"NET_AUDIT_MISSING:{net_rec.id}",
                )

    # 4. MISSING_INFORMATION (group undated event claims concisely per file instead of duplicating per line)
    undated_by_file: Dict[str, List[EvidenceRecord]] = {}
    for evt in timeline_events:
        if evt.timestamp_status == "MISSING_TIMESTAMP":
            rec = rec_map.get(evt.record_id)
            if rec:
                undated_by_file.setdefault(rec.evidence_id, []).append(rec)

    for ev_id, recs_missing in undated_by_file.items():
        rep = recs_missing[0]
        locs = ", ".join(r.page_or_row for r in recs_missing[:6])
        add_finding(
            "MISSING_INFORMATION",
            f"Undated event claim(s) in {rep.source_filename} ({locs})",
            (
                f"{len(recs_missing)} event statement(s) in '{rep.source_filename}' ({locs}) lack an explicit timestamp "
                f"(e.g., \"{rep.content[:140]}\"). Exact chronological ordering requires corroborating system or communication logs."
            ),
            "LOW",
            "HIGH_UNCERTAINTY (missing temporal metadata)",
            rep,
            None,
            "ChronoTrace undated-claim completeness summary",
            f"MISSING_TS_FILE:{ev_id}",
        )

    # Compare explicit claims only when both records identify the same transaction.
    # OCR often separates a transaction reference and its fields into lines.
    from app.services.claim_comparison import compare_claims
    for a, b, kind, severity, detail in compare_claims(records):
        add_finding(kind, f"{kind.replace('_', ' ').title()} ({a.source_filename}, {b.source_filename})",
                    detail, severity, "REVIEW_REQUIRED (explicit claims; verify source context)",
                    a, b, "Transaction scoped claim comparison",
                    f"CLAIM:{kind}:{min(a.id, b.id)}:{max(a.id, b.id)}")
    return findings
