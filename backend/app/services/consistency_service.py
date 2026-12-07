"""Engine 3: EvidenceX - Explainable cross-source consistency and discrepancy analysis."""

import re
from typing import Any, Dict, List, Optional, Tuple

from app.models.entities import ConsistencyFinding, EvidenceFile, EvidenceRecord, TimelineEvent
from app.utils.security import generate_id


AMOUNT_NUM_RE = re.compile(r"(?:₹|INR|Rs\.?|USD|\$)\s?([\d,]+(?:\.\d{1,2})?)", re.IGNORECASE)
AFFIRM_WORDS = ("authorized", "approved", "confirmed", "valid", "verified", "initiated by user")
DENIAL_WORDS = ("unauthorized", "not authorized", "never requested", "did not initiate", "denied", "disputed", "unknown")


def _extract_numeric_amounts(record: EvidenceRecord) -> List[Tuple[str, float]]:
    amounts: List[Tuple[str, float]] = []
    seen = set()

    # Check structured CSV fields first
    for k, v in (record.structured_json or {}).items():
        if any(tok in k.lower() for tok in ("amount", "value", "inr", "total")):
            raw = str(v).strip()
            cleaned = re.sub(r"[^\d.]", "", raw)
            if cleaned:
                try:
                    val = float(cleaned)
                    if val not in seen:
                        seen.add(val)
                        amounts.append((raw, val))
                except ValueError:
                    pass

    # Check text patterns
    for m in AMOUNT_NUM_RE.finditer(record.content):
        num_str = m.group(1).replace(",", "")
        try:
            val = float(num_str)
            if val not in seen:
                seen.add(val)
                amounts.append((m.group(0).strip(), val))
        except ValueError:
            pass

    return amounts


def _get_entity_values(record: EvidenceRecord, entity_type: str) -> List[str]:
    return [
        e["normalized_value"]
        for e in (record.entities_json or [])
        if e.get("entity_type") == entity_type
    ]


def analyze_consistency(
    investigation_id: str,
    evidence_files: List[EvidenceFile],
    records: List[EvidenceRecord],
    timeline_events: List[TimelineEvent],
) -> List[ConsistencyFinding]:
    """Compare records across sources and generate explainable findings requiring human review."""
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

    # Index records by Transaction ID and Account ID
    by_txn: Dict[str, List[EvidenceRecord]] = {}
    by_acc: Dict[str, List[EvidenceRecord]] = {}
    for rec in records:
        for txn in _get_entity_values(rec, "TRANSACTION_ID"):
            by_txn.setdefault(txn, []).append(rec)
        for acc in _get_entity_values(rec, "ACCOUNT_ID"):
            by_acc.setdefault(acc, []).append(rec)

    # 1. TRANSACTION_MISMATCH, TIMESTAMP_MISMATCH, CONFLICTING_STATEMENTS across shared TXNs
    for txn_id, group in by_txn.items():
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                ra, rb = group[i], group[j]
                if ra.evidence_id == rb.evidence_id:
                    continue

                # Check amount discrepancies
                amts_a = _extract_numeric_amounts(ra)
                amts_b = _extract_numeric_amounts(rb)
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
                            "MODERATE_UNCERTAINTY (structured numeric comparison)",
                            ra,
                            rb,
                            "Exact Transaction ID match + numeric currency comparison",
                            f"TXN_AMT:{txn_id}:{pair}",
                        )

                # Check timestamp discrepancies
                if ra.timestamp_normalized and rb.timestamp_normalized:
                    diff_mins = abs((ra.timestamp_normalized - rb.timestamp_normalized).total_seconds()) / 60.0
                    if diff_mins >= 45:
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
                            "MODERATE_UNCERTAINTY (UTC-normalized delta)",
                            ra,
                            rb,
                            "Shared Transaction ID + UTC-normalized timestamp comparison",
                            f"TXN_TS:{txn_id}:{pair}",
                        )

                # Check conflicting authorization/status statements
                la, lb = ra.content.lower(), rb.content.lower()
                a_aff = any(w in la for w in AFFIRM_WORDS)
                a_den = any(w in la for w in DENIAL_WORDS)
                b_aff = any(w in lb for w in AFFIRM_WORDS)
                b_den = any(w in lb for w in DENIAL_WORDS)
                if (a_aff and b_den) or (b_aff and a_den):
                    pair = tuple(sorted([ra.id, rb.id]))
                    add_finding(
                        "CONFLICTING_STATEMENTS",
                        f"Conflicting authorization status reported for {txn_id}",
                        (
                            f"'{ra.source_filename}' and '{rb.source_filename}' contain contrasting assertions regarding authorization or "
                            f"legitimacy of {txn_id}. Investigator review of original communications and authentication logs is recommended."
                        ),
                        "HIGH",
                        "HIGH_UNCERTAINTY (lexical cue contrast)",
                        ra,
                        rb,
                        "Shared Transaction ID + authorization cue comparison",
                        f"TXN_STMT:{txn_id}:{pair}",
                    )

    # 2. ENTITY_MISMATCH across shared Account IDs (conflicting person/IP associations)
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
                # Check if auth logs show a different IP for the same sender/user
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

    # 4. MISSING_INFORMATION (missing timestamps from ChronoTrace or uncorroborated records)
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
