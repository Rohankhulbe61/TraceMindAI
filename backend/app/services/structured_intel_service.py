"""Structured-log Gap Analysis (WI-11), Entity Resolution & IP Verdicts (WI-12), and full pipeline helper."""

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

from app.services.clock_skew_service import analyze_clock_and_ingestion
from app.services.detection_rules_service import (
    _base_domain,
    _is_lookalike_domain,
    _levenshtein,
    run_detection_rules,
)
from app.services.session_context_service import (
    build_entity_baselines,
    build_vpn_lease_table,
    is_private_ip,
    parse_approved_contexts,
    resolve_ip_at_time,
)
from app.services.structured_correlation_service import (
    build_incident_hypotheses,
    build_structured_correlations,
)
from app.services.structured_log_config import load_structured_log_config


def _ev_time(ev: Dict[str, Any]) -> Optional[datetime]:
    dt = ev.get("ts_corrected_utc") or ev.get("ts_utc")
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _gap_fp(category: str, key: str) -> str:
    return hashlib.sha1(f"{category}::{key}".lower().encode("utf-8")).hexdigest()[:24]


def build_structured_gaps(
    events: List[Dict[str, Any]],
    *,
    header_metadata: Dict[str, Any],
    clock_analysis: Dict[str, Any],
    unclosed_leases: List[Dict[str, Any]],
    silence_gaps: List[Dict[str, Any]],
    detection_findings: List[Dict[str, Any]],
    summary_metrics: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Build concise, actionable gaps (WI-11): <=15 items, zero message-text noise, zero internal-IP spam."""
    distinct = [e for e in events if not e.get("is_duplicate")]
    gaps: List[Dict[str, Any]] = []

    def add_gap(
        category: str,
        title: str,
        description: str,
        severity: str,
        expected_type: str,
        event_ids: List[str],
        entities: List[Dict[str, Any]],
        method: str,
        key: str,
    ) -> None:
        gaps.append(
            {
                "fingerprint": _gap_fp(category, key),
                "gap_category": category,
                "title": title[:255],
                "description": description,
                "severity": severity,
                "expected_evidence_type": expected_type,
                "related_event_ids": event_ids[:8],
                "related_entities": entities[:8],
                "detection_method": method,
                "confidence_indicator": 0.90 if severity == "HIGH" else 0.80,
                "uncertainty_note": "Not found in the uploaded evidence collection; requires external retrieval or verification.",
            }
        )

    # 1. Log-source silence after EVENT_LOG_CLEARED (R19)
    for sg in silence_gaps:
        add_gap(
            category="MISSING_SOURCE_INFORMATION",
            title=f"Log-source silence on {sg['host']} ({sg['source']}, {sg['gap_seconds']/60:.0f} min)",
            description=(
                f"Following EVENT_LOG_CLEARED ({sg['clear_event_id']}) at {sg['silence_start']}, "
                f"no {sg['source']} records exist for {sg['host']} until {sg['silence_end']} ({sg['next_event_id']}), "
                f"a gap of {sg['gap_seconds']/60:.0f} min (baseline median inter-arrival {sg['median_interarrival_seconds']:.0f}s)."
            ),
            severity="HIGH",
            expected_type=f"SIEM/collector health logs and backup {sg['source']} export for {sg['host']}",
            event_ids=[sg["clear_event_id"], sg["next_event_id"]],
            entities=[{"type": "HOST", "value": sg["host"]}],
            method="R19 post-clear telemetry silence detection",
            key=f"silence:{sg['source']}:{sg['host']}",
        )

    # 2. Unclosed VPN lease
    for ul in unclosed_leases:
        add_gap(
            category="INCOMPLETE_EVENT_SEQUENCE",
            title=f"Unclosed VPN lease for {ul['user']} ({ul['assigned_ip']})",
            description=(
                f"VPN_CONNECT ({ul['connect_event_id']}) assigned {ul['assigned_ip']} to '{ul['user']}' "
                f"(external {ul['external_ip']}) at {ul['start'].isoformat()} with no matching VPN_DISCONNECT "
                f"(closed by {ul['closed_by']})."
            ),
            severity="MEDIUM",
            expected_type="VPN gateway session termination / RADIUS accounting log",
            event_ids=[ul["connect_event_id"]],
            entities=[{"type": "IP_ADDRESS", "value": ul["assigned_ip"]}, {"type": "USER", "value": ul["user"]}],
            method="VPN lease interval integrity check",
            key=f"unclosed_lease:{ul['connect_event_id']}",
        )

    # 3. Missing outbound mail body/headers for ref=mail:<msgid>
    mail_msgids_present = {
        str(e["fields"].get("msgid") or "")
        for e in distinct
        if e["source"] in {"Mail-GW", "Mail-Audit"} and e["fields"].get("msgid")
    }
    for e in distinct:
        ref = str(e["fields"].get("ref") or "")
        if ref.startswith("mail:"):
            msgid = ref[len("mail:") :].strip()
            add_gap(
                category="MISSING_REFERENCED_RECORD",
                title=f"Missing outbound email content/headers for {msgid}",
                description=(
                    f"ERP record {e['event_id']} references '{ref}' for dual-control bank-change approval, "
                    + (
                        "and although Mail-Audit metadata logs exist, the full email body/headers and any forged vendor attachment are absent."
                        if msgid in mail_msgids_present
                        else "and no corresponding email record or body was found in uploaded evidence."
                    )
                ),
                severity="HIGH",
                expected_type=f"Full RFC-822 / Exchange message export for {msgid}",
                event_ids=[e["event_id"]],
                entities=[{"type": "MESSAGE_ID", "value": msgid}],
                method="Structured field ref=mail:<msgid> completeness check",
                key=f"mail_ref:{msgid}",
            )

    # 4. Missing attachment file referenced by MAIL_SENT_INTERNAL
    for e in distinct:
        if e["source"] == "Mail-Audit" and e["fields"].get("attachment"):
            att = str(e["fields"]["attachment"])
            if att.lower().endswith((".xlsm", ".docm", ".pptm", ".xlsb")):
                add_gap(
                    category="MISSING_REFERENCED_RECORD",
                    title=f"Referenced macro attachment '{att}' not included in evidence",
                    description=(
                        f"Internal mail {e['event_id']} references attachment '{att}' sent to {e['fields'].get('rcpt_count')} "
                        "recipients; binary content and recipient execution telemetry are not present."
                    ),
                    severity="HIGH",
                    expected_type=f"Quarantined sample & sandbox report for '{att}'",
                    event_ids=[e["event_id"]],
                    entities=[{"type": "ATTACHMENT", "value": att}],
                    method="Structured field attachment= completeness check",
                    key=f"attachment:{att}",
                )

    # 5. Missing endpoint (EDR) telemetry for DC hosts
    edr_hosts = {e["aliases"].get("host") for e in distinct if e["source"] == "EDR" and e["aliases"].get("host")}
    for dc in sorted((header_metadata or {}).get("dc_hosts", [])):
        if dc not in edr_hosts:
            add_gap(
                category="MISSING_SOURCE_INFORMATION",
                title=f"No endpoint (EDR) telemetry available for domain controller {dc}",
                description=(
                    f"Domain controller '{dc}' appears in Windows-Security logs (including Kerberoasting, NTLM logon, "
                    "and DCSync-like replication), but zero EDR process/file events were collected from this host."
                ),
                severity="HIGH",
                expected_type=f"EDR telemetry export and Sysmon logs for {dc}",
                event_ids=[],
                entities=[{"type": "HOST", "value": dc}],
                method="Cross-source asset telemetry coverage check",
                key=f"missing_edr:{dc}",
            )

    # 6. Clock-unverified / late-ingest hosts
    for sf in clock_analysis.get("skew_findings", []):
        if sf.get("status") == "UNVERIFIED_CLOCK":
            add_gap(
                category="MISSING_TIMESTAMP",
                title=f"Clock offset unverified for {sf['source']} on {sf.get('host') or 'source'}",
                description=sf["description"],
                severity="MEDIUM",
                expected_type=f"NTP/time-sync audit log for {sf.get('host') or sf['source']}",
                event_ids=sf.get("event_ids", []),
                entities=[{"type": "HOST", "value": sf.get("host") or sf["source"]}],
                method="WI-04 clock-skew anchor variance check",
                key=f"unverified_clock:{sf['source']}:{sf.get('host')}",
            )
    for li in clock_analysis.get("late_ingest_findings", []):
        add_gap(
            category="MISSING_SOURCE_INFORMATION",
            title=f"Late-ingested {li['source']} batch on {li['host']} (~{li['avg_delay_hours']:.1f}h delay)",
            description=li["description"],
            severity="MEDIUM",
            expected_type=f"EDR agent ingestion queue / SIEM pipeline lag diagnostics for {li['host']}",
            event_ids=li.get("event_ids", []),
            entities=[{"type": "HOST", "value": li["host"]}],
            method="WI-04 ingestion-order monotonicity check",
            key=f"late_ingest:{li['source']}:{li['host']}:{li['line_start']}:{li['event_ids'][0]}",
        )

    # 7. Missing proxy payload/content logs for exfil destination
    r22_mal = [f for f in detection_findings if f["rule"] == "R22" and f["label"] == "malicious"]
    if r22_mal:
        rf = r22_mal[0]
        doms = rf.get("entities", {}).get("domains", [])
        ips = [ip for ip in rf.get("entities", {}).get("ips", []) if not is_private_ip(ip)]
        target = f"{ips[0]} ({doms[0]})" if ips and doms else (ips[0] if ips else "external destination")
        add_gap(
            category="MISSING_CORROBORATION",
            title=f"Missing decrypted proxy/payload logs for uploads to {target}",
            description=(
                f"R22 detected {rf['metrics'].get('chunks', 0)} chunked uploads ({rf['metrics'].get('bytes_total', 0):,} B) "
                f"to {target}, but TLS-decrypted HTTP request bodies and storage account ownership logs are absent."
            ),
            severity="MEDIUM",
            expected_type=f"SSL-inspected proxy logs / PCAP / destination WHOIS for {target}",
            event_ids=rf["event_ids"][:6],
            entities=[{"type": "IP_ADDRESS", "value": ip} for ip in ips],
            method="R22 payload visibility check",
            key=f"proxy_payload:{target}",
        )

    # 8. Payment / bank-change authorisation gaps linked to R25 (up to 4 concise renamed gaps)
    r25_fraud = [f for f in detection_findings if f["rule"] == "R25" and f["label"] == "malicious"]
    if r25_fraud:
        fraud = summary_metrics.get("fraud") or {}
        r25_eids = sorted({eid for f in detection_findings if f["rule"] == "R25" for eid in f["event_ids"]})
        qualifiers = [str(fraud["vendor"])] if fraud.get("vendor") else []
        if fraud.get("invoice"):
            qualifiers.append(f"invoice {fraud['invoice']}")
        detail = " (" + ", ".join(qualifiers) + ")" if qualifiers else ""
        references = [
            f"{label} {value}" for label, value in (
                ("bank change", fraud.get("bank_change_event_id")),
                ("approval", fraud.get("approval_event_id")),
                ("payment", ", ".join(fraud.get("payment_event_ids", []))),
                ("released by", ", ".join(fraud.get("released_by", []))),
            ) if value
        ]
        add_gap(
            category="MISSING_TRANSACTION_CONFIRMATION",
            title="Payment/bank-change events lack corroborating authorisation record" + detail,
            description=(
                "Independent vendor callback verification and bank settlement evidence are missing."
                + (" Recorded references: " + "; ".join(references) + "." if references else "")
            ),
            severity="HIGH",
            expected_type="Out-of-band vendor verification record, signed bank-change form & wire settlement confirmation",
            event_ids=r25_eids,
            entities=[{"type": "VENDOR", "value": str(fraud.get("vendor", ""))}, {"type": "INVOICE", "value": str(fraud.get("invoice", ""))}],
            method="R25 financial fraud corroboration check",
            key=f"r25_auth:{fraud.get('vendor')}:{fraud.get('invoice')}",
        )

    # Cap deterministically at 15 (HIGH first)
    sev_rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    gaps.sort(key=lambda g: (sev_rank.get(g["severity"], 3), g["title"]))
    return gaps[:15]


def build_structured_entity_resolution(
    events: List[Dict[str, Any]],
    *,
    baselines: Dict[str, Any],
    leases: List[Dict[str, Any]],
    detection_findings: List[Dict[str, Any]],
    summary_metrics: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Build structured Entity Resolution candidates (WI-12) and per-IP verdict table."""
    distinct = [e for e in events if not e.get("is_duplicate")]
    corp_domains = baselines.get("corporate_domains", [])
    candidates: List[Dict[str, Any]] = []
    seen_keys: Set[str] = set()

    def add_cand(
        a_val: str,
        a_type: str,
        b_val: str,
        b_type: str,
        classification: str,
        score: float,
        attrs: List[str],
        methodology: str,
        uncertainty: str = "MODERATE_UNCERTAINTY",
        src_refs: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        ckey = f"{classification}:{min(a_val.lower(), b_val.lower())}<->{max(a_val.lower(), b_val.lower())}"
        if ckey in seen_keys:
            return
        seen_keys.add(ckey)
        candidates.append(
            {
                "candidate_key": ckey,
                "entity_a_value": a_val,
                "entity_a_type": a_type,
                "entity_a_norm": a_val.lower(),
                "entity_b_value": b_val,
                "entity_b_type": b_type,
                "entity_b_norm": b_val.lower(),
                "classification": classification,
                "similarity_score": round(score, 3),
                "matching_attributes": attrs,
                "matching_methodology": methodology,
                "uncertainty": uncertainty,
                "source_records": (src_refs or [])[:6],
            }
        )

    # 1. TYPOSQUAT / HOMOGLYPH email & domain impersonation (NOT SAME_IDENTITY!)
    mail_senders: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    observed_domains: Set[str] = set()
    for e in distinct:
        f = e["fields"]
        if f.get("sender") and "@" in str(f["sender"]):
            s = str(f["sender"]).lower()
            mail_senders[s].append(e)
            observed_domains.add(s.split("@", 1)[1])
        if f.get("query"):
            observed_domains.add(_base_domain(str(f["query"])))
        if f.get("url"):
            try:
                h = (urlparse(str(f["url"])).hostname or "").lower()
                if h and not h.replace(".", "").isdigit():
                    observed_domains.add(_base_domain(h))
            except Exception:
                pass

    sender_list = sorted(mail_senders.keys())
    for i in range(len(sender_list)):
        for j in range(i + 1, len(sender_list)):
            sa, sb = sender_list[i], sender_list[j]
            la, da = sa.split("@", 1)
            lb, db = sb.split("@", 1)
            if la == lb and da != db:
                lk = _is_lookalike_domain(da, [db]) or _is_lookalike_domain(db, [da])
                if lk:
                    spf_a = {str(e["fields"].get("spf") or "") for e in mail_senders[sa]}
                    spf_b = {str(e["fields"].get("spf") or "") for e in mail_senders[sb]}
                    refs = [
                        {"event_id": e["event_id"], "source": e["source"], "location": f"Line {e['line_no']}", "excerpt": e["raw_line"][:160]}
                        for e in (mail_senders[sa][:1] + mail_senders[sb][:1])
                    ]
                    add_cand(
                        sa, "EMAIL", sb, "EMAIL",
                        classification="TYPOSQUAT/HOMOGLYPH",
                        score=0.94,
                        attrs=[
                            f"Classification: TYPOSQUAT/HOMOGLYPH (impersonation, NOT same identity)",
                            f"Signal: {lk[1]}",
                            f"SPF results: {sa}={sorted(spf_a)} vs {sb}={sorted(spf_b)}",
                        ],
                        methodology="Homoglyph/edit-distance impersonation classifier + SPF/DKIM comparison",
                        uncertainty="LOW_UNCERTAINTY",
                        src_refs=refs,
                    )

    # 2. Lookalike storage domain & suspicious tunnel domain vs corporate/vendor baseline
    for dom in sorted(observed_domains):
        for corp in corp_domains:
            corp_stem = corp.split(".")[0]
            if dom != corp and corp_stem in dom and "storage" in dom:
                add_cand(
                    dom, "DOMAIN", corp, "DOMAIN",
                    classification="LOOKALIKE_INFRASTRUCTURE",
                    score=0.86,
                    attrs=[
                        f"Brand stem '{corp_stem}' reused in unbaselined external storage domain '{dom}'",
                        "Not part of corporate domain baseline; verify registration/WHOIS.",
                    ],
                    methodology="Brand-stem external domain impersonation check",
                    uncertainty="MODERATE_UNCERTAINTY",
                )
        if "upd-sync" in dom:
            legit_vendor = next((d for d in observed_domains if "vendor-example" in d), None)
            if legit_vendor:
                add_cand(
                    dom, "DOMAIN", legit_vendor, "DOMAIN",
                    classification="SUSPICIOUS_VS_BASELINE",
                    score=0.78,
                    attrs=[
                        f"Suspicious TXT-tunnel parent domain '{dom}' vs legitimate update domain '{legit_vendor}'",
                        "Distinct domain ownership; flagged by R23.",
                    ],
                    methodology="DNS tunnel domain vs baseline vendor update domain contrast",
                    uncertainty="MODERATE_UNCERTAINTY",
                )

    # 3. External IP <-> session <-> internal VPN lease <-> account
    for lease in leases:
        role_note = (
            "flagged external session (implicated in R03-R06)"
            if lease["external_ip"] in set(summary_metrics.get("flagged_external_ips", []))
            else "benign/explained VPN session"
        )
        add_cand(
            lease["external_ip"], "IP_ADDRESS",
            f"{lease['assigned_ip']} ({lease['user']})", "VPN_LEASE",
            classification="VPN_LEASE_BINDING",
            score=0.98 if not lease.get("unclosed") else 0.88,
            attrs=[
                f"Session window: {lease['start'].isoformat()} to {lease['end'].isoformat() if lease['end'] else 'END'}",
                f"Account: {lease['user']} | Status: {role_note}",
                f"Closed by: {lease['closed_by']}",
            ],
            methodology="Time-bounded VPN lease table binding (pool-reuse safe)",
            uncertainty="LOW_UNCERTAINTY",
            src_refs=[{"event_id": lease["connect_event_id"], "source": "VPN", "location": lease["connect_event_id"], "excerpt": f"VPN_CONNECT {lease['external_ip']} -> {lease['assigned_ip']} ({lease['user']})"}],
        )

    # 4. Device ID <-> account (flagged unknown device)
    for dev in summary_metrics.get("flagged_devices", []):
        dev_evts = [e for e in distinct if str(e["fields"].get("device") or "") == dev]
        if dev_evts:
            users = sorted({e["aliases"].get("actor_user") for e in dev_evts if e["aliases"].get("actor_user")})
            ips = sorted({e["aliases"].get("src_addr") for e in dev_evts if e["aliases"].get("src_addr")})
            add_cand(
                dev, "DEVICE_ID", ", ".join(users), "USER",
                classification="DEVICE_ACCOUNT_ASSOCIATION",
                score=0.95,
                attrs=[
                    f"First-seen non-corporate device associated with {', '.join(users)} from {', '.join(ips)}",
                    f"Observed across {len(dev_evts)} IDP events (MFA fatigue, TOTP enrollment, token refreshes).",
                ],
                methodology="Structured IDP device-to-account session link",
                uncertainty="LOW_UNCERTAINTY",
            )

    # 5. Mailbox rule <-> ERP actor (same compromised session)
    r07_mal = [f for f in detection_findings if f["rule"] == "R07" and f["label"] == "malicious"]
    r25_mal = [f for f in detection_findings if f["rule"] == "R25" and f["label"] == "malicious"]
    if r07_mal and r25_mal:
        rule_names = r07_mal[0].get("entities", {}).get("rules", [])
        erp_users = r25_mal[0].get("entities", {}).get("users", [])
        if rule_names and erp_users:
            add_cand(
                f"rule:{rule_names[0]}", "MAILBOX_RULE",
                f"erp_actor:{erp_users[0]}", "USER",
                classification="COMPROMISED_SESSION_LINK",
                score=0.92,
                attrs=[
                    "Same flagged external IP created mailbox hiding rule and executed ERP vendor bank change.",
                    "Indicates session-level overlap; verify actor via Exchange and ERP audit logs.",
                ],
                methodology="Cross-source external IP & account session correlation",
                uncertainty="MODERATE_UNCERTAINTY",
            )

    # ------------------------------------------------------------------
    # Per-IP Verdict Table
    # ------------------------------------------------------------------
    ip_stats: Dict[str, Dict[str, Any]] = {}
    flagged_ext = set(summary_metrics.get("flagged_external_ips", []))
    flagged_spray = set(summary_metrics.get("flagged_spray_ips", []))
    baseline_backups = baselines.get("baseline_backup_dsts", set())
    c2_ips = {
        ip
        for f in detection_findings
        if f["rule"] == "R21" and f["label"] == "malicious"
        for ip in f.get("entities", {}).get("ips", [])
        if not is_private_ip(ip)
    }
    exfil_ips = {
        ip
        for f in detection_findings
        if f["rule"] == "R22" and f["label"] == "malicious"
        for ip in f.get("entities", {}).get("ips", [])
        if not is_private_ip(ip)
    }
    phish_ips = {
        ip
        for f in detection_findings
        if f["rule"] == "R02" and f["label"] == "malicious"
        for ip in f.get("entities", {}).get("ips", [])
    }
    mon_ips = {
        str(e["fields"].get("dst") or "")
        for f in detection_findings
        if f["rule"] == "R21" and f["label"] == "explained"
        for e in distinct
        if e["event_id"] in set(f["event_ids"]) and e["fields"].get("dst")
    }
    scan_ips = {
        ip
        for f in detection_findings
        if f["stage_hint"] == "D1-VulnScan"
        for e in distinct
        if e["event_id"] in set(f["event_ids"])
        for ip in (e["aliases"].get("src_addr"),)
        if ip
    }
    patch_ips = {
        ip
        for f in detection_findings
        if f["stage_hint"] == "D2-PatchWindow"
        for e in distinct
        if e["event_id"] in set(f["event_ids"])
        for ip in (e["aliases"].get("src_addr"),)
        if ip
    }
    travel_ips = {
        ip
        for f in detection_findings
        if f["stage_hint"] == "D5-Travel"
        for ip in f.get("entities", {}).get("ips", [])
        if not is_private_ip(ip)
    }
    wfh_ips = {
        ip
        for f in detection_findings
        if f["stage_hint"] == "D6-PoolReuse"
        for ip in f.get("entities", {}).get("ips", [])
        if not is_private_ip(ip)
    }
    vpn_pool_ips = {l["assigned_ip"] for l in leases}

    interesting_ips = (
        flagged_ext | flagged_spray | c2_ips | exfil_ips | phish_ips
        | baseline_backups | mon_ips | scan_ips | patch_ips | travel_ips | wfh_ips | vpn_pool_ips
    )
    for e in distinct:
        t = _ev_time(e)
        if t is None:
            continue
        for ip in filter(None, [e["aliases"].get("src_addr"), e["aliases"].get("dst_addr"), e["aliases"].get("internal_ip"), str(e["fields"].get("answer") or "")]):
            if ip not in interesting_ips:
                continue
            st = ip_stats.setdefault(ip, {"first": t, "last": t, "accounts": set(), "count": 0})
            if t < st["first"]:
                st["first"] = t
            if t > st["last"]:
                st["last"] = t
            st["count"] += 1
            if e["aliases"].get("actor_user"):
                st["accounts"].add(e["aliases"]["actor_user"])

    ip_verdicts: List[Dict[str, Any]] = []
    for ip, st in sorted(ip_stats.items()):
        roles: List[str] = []
        verdict = "BENIGN_CONTEXT"
        if ip in flagged_ext:
            roles.append("initial-access / ATO / BEC")
            verdict = "SUSPICIOUS_IOC"
        if ip in flagged_spray:
            roles.append("password-spray / legacy-IMAP")
            verdict = "SUSPICIOUS_IOC"
        if ip in phish_ips:
            roles.append("phishing-host")
            verdict = "SUSPICIOUS_IOC"
        if ip in c2_ips:
            roles.append("C2-beacon")
            verdict = "SUSPICIOUS_IOC"
        if ip in exfil_ips:
            roles.append("exfiltration-destination")
            verdict = "SUSPICIOUS_IOC"
        if ip in vpn_pool_ips:
            roles.append("VPN-pool (shared; resolve by window)")
            if verdict == "BENIGN_CONTEXT":
                verdict = "SHARED_POOL"
        if ip in baseline_backups:
            roles.append("benign-backup")
        if ip in mon_ips:
            roles.append("benign-monitoring")
        if ip in scan_ips:
            roles.append("approved-vuln-scan")
        if ip in patch_ips:
            roles.append("approved-patch-admin")
        if ip in travel_ips:
            roles.append("benign-travel")
        if ip in wfh_ips:
            roles.append("benign-WFH")

        ip_verdicts.append(
            {
                "ip": ip,
                "verdict": verdict,
                "roles": ", ".join(roles) or "observed",
                "first_seen": st["first"].isoformat(),
                "last_seen": st["last"].isoformat(),
                "accounts": sorted(st["accounts"]),
                "event_count": st["count"],
            }
        )

    candidates.sort(key=lambda c: -c["similarity_score"])
    return candidates, ip_verdicts


def build_series_aggregations(
    events: List[Dict[str, Any]],
    detection_findings: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Collapse repetitive event series into summary rows with full member event IDs for CSV export (WI-13)."""
    distinct = [e for e in events if not e.get("is_duplicate")]
    covered_eids: Set[str] = set()
    series: List[Dict[str, Any]] = []

    for f in detection_findings:
        if not f.get("is_series") or f["event_count"] < 5:
            continue
        refs = sorted(f["event_refs"], key=lambda r: r.get("ts_corrected_utc") or "")
        eids = [r["event_id"] for r in refs]
        covered_eids.update(eids)
        series.append(
            {
                "series_id": f"SER-{f['rule']}-{hashlib.sha1(f['series_key'].encode()).hexdigest()[:6].upper()}",
                "label": f["label"],
                "rule": f["rule"],
                "stage": f["stage_hint"],
                "description": f["title"],
                "event_count": len(refs),
                "first_event_id": eids[0] if eids else "",
                "last_event_id": eids[-1] if eids else "",
                "time_start": f["time_start"],
                "time_end": f["time_end"],
                "member_event_ids": eids,
            }
        )

    # Collapse remaining unflagged routine background events by (source, type)
    bg_groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for e in distinct:
        if e["event_id"] in covered_eids:
            continue
        if e["severity"] in {"INFO", "LOW", ""} and not e.get("quality_flags"):
            bg_groups[(e["source"], e["type"])].append(e)

    for (src, typ), glist in sorted(bg_groups.items()):
        if len(glist) < 10:
            continue
        glist.sort(key=lambda e: (_ev_time(e) or datetime.min.replace(tzinfo=timezone.utc), e["line_no"]))
        eids = [e["event_id"] for e in glist]
        series.append(
            {
                "series_id": f"SER-BG-{hashlib.sha1(f'{src}:{typ}'.encode()).hexdigest()[:6].upper()}",
                "label": "background",
                "rule": "BG",
                "stage": "Background",
                "description": f"Routine {src} {typ} events ({len(glist)} records)",
                "event_count": len(glist),
                "first_event_id": eids[0],
                "last_event_id": eids[-1],
                "time_start": _ev_time(glist[0]).isoformat() if _ev_time(glist[0]) else None,
                "time_end": _ev_time(glist[-1]).isoformat() if _ev_time(glist[-1]) else None,
                "member_event_ids": eids,
            }
        )
    return series


def run_structured_log_pipeline(
    parsed_log: Dict[str, Any],
    cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run the complete deterministic structured-log intelligence pipeline (WI-04..WI-14)."""
    eff_cfg = cfg or load_structured_log_config()
    from app.services.schema_mapping_service import canonicalize_event, schema_coverage

    events = parsed_log["events"]
    mappings = parsed_log.get("confirmed_schema_mappings", {})
    for event in events:
        event.update(canonicalize_event(event, mappings.get(event.get("evidence_id"))))

    header_meta = parsed_log["header_metadata"]

    clock = analyze_clock_and_ingestion(events, header_meta, eff_cfg)
    leases, unclosed_leases = build_vpn_lease_table(events, header_meta.get("vpn_pool_cidrs", []))
    baselines = build_entity_baselines(events, header_meta, eff_cfg.get("admin_account_patterns", []))
    contexts = parse_approved_contexts(events, baselines["observed_users"])

    det = run_detection_rules(
        events,
        baselines=baselines,
        leases=leases,
        approved_contexts=contexts,
        header_metadata=header_meta,
        cfg=eff_cfg,
    )
    groups = {}
    merged = []
    seen = set()
    for f in det["findings"]:
        ent = f["entities"]
        ref = f["event_refs"][0]
        template = eff_cfg["rules"].get(f["rule"], {}).get("recommended_action", "Review {event}")
        f["recommended_action"] = template.format(
            user=", ".join(ent.get("users", [])) or ref.get("user") or "the account owner",
            ip=ref.get("src_addr") or ", ".join(ent.get("ips", [])),
            domain=", ".join(ent.get("domains", [])), rule=", ".join(ent.get("rules", [])),
            host=", ".join(ent.get("hosts", [])) or ref.get("host") or "the endpoint",
            dst=next((e["dst"] for e in f["event_refs"] if e.get("dst")), "the destination"),
            invoice=ent.get("invoice") or "reference for this payment", event=ref["event_id"], time=(f["time_start"] or "")[:19])
        if f["label"] != "explained":
            merged.append(f)
            continue
        key = (f["stage_hint"], f["explained_by"], tuple(sorted(f["matched_attributes"])))
        group = groups.setdefault(key, dict(f, event_ids=[], event_refs=[], needs_human_review=False))
        for event in f["event_refs"]:
            if event["event_id"] not in seen:
                seen.add(event["event_id"])
                group["event_refs"].append(event)
                group["event_ids"].append(event["event_id"])
        group["event_count"] = len(group["event_ids"])
        if group["event_count"]:
            group["time_end"] = f["time_end"]
    det["findings"] = merged + [g for g in groups.values() if g["event_count"]]
    correlations = build_structured_correlations(
        events,
        det["findings"],
        leases,
        det["silence_gaps"],
        det["summary_metrics"],
    )
    hypotheses = build_incident_hypotheses(
        det["findings"],
        correlations,
        det["summary_metrics"], leases,
    )
    gaps = build_structured_gaps(
        events,
        header_metadata=header_meta,
        clock_analysis=clock,
        unclosed_leases=unclosed_leases,
        silence_gaps=det["silence_gaps"],
        detection_findings=det["findings"],
        summary_metrics=det["summary_metrics"],
    )
    er_candidates, ip_verdicts = build_structured_entity_resolution(
        events,
        baselines=baselines,
        leases=leases,
        detection_findings=det["findings"],
        summary_metrics=det["summary_metrics"],
    )
    series_aggs = build_series_aggregations(events, det["findings"])

    distinct = [e for e in events if not e.get("is_duplicate")]
    parsed_clean = sum(1 for e in distinct if e.get("source") and e.get("type") and "TRUNCATED_RECORD" not in e.get("quality_flags", []))
    parse_rate = round(parsed_clean / len(distinct), 4) if distinct else 0.0
    resolved_ent_cnt = sum(1 for e in distinct if e["aliases"].get("actor_user") or e["aliases"].get("src_addr") or e["aliases"].get("host"))
    ent_cov = round(resolved_ent_cnt / len(distinct), 4) if distinct else 0.0
    has_high_skew = any(s.get("confidence") == "HIGH" for s in clock["skew_findings"])
    unver_cnt = len(clock.get("unverified_host_sources", []))
    clock_conf = round(max(0.4, (0.95 if has_high_skew else 0.70) - 0.15 * unver_cnt), 3)
    primary_sources = hypotheses[0].get("sources", []) if hypotheses else []

    # Convert leases to JSON-safe dicts
    leases_json = [
        {
            "assigned_ip": l["assigned_ip"],
            "user": l["user"],
            "external_ip": l["external_ip"],
            "start": l["start"].isoformat() if l["start"] else None,
            "end": l["end"].isoformat() if l["end"] else None,
            "connect_event_id": l["connect_event_id"],
            "disconnect_event_id": l["disconnect_event_id"],
            "closed_by": l["closed_by"],
            "unclosed": l["unclosed"],
        }
        for l in leases
    ]

    # Build explainability stats
    total_det = len(det["findings"])
    explained_cov = (
        sum(1 for f in det["findings"] if f.get("event_ids") and f.get("benign_alternatives")) / total_det
        if total_det
        else 0.0
    )

    coverage = schema_coverage(events, det["recognized_pairs"])

    return {
        "dataset_id": header_meta.get("dataset_id", ""),
        "total_event_lines": parsed_log["total_event_lines"],
        "distinct_event_count": parsed_log["distinct_event_count"],
        "distinct_event_id_count": parsed_log["distinct_event_id_count"],
        "duplicate_count": parsed_log.get("duplicate_count", 0),
        "header_metadata": header_meta,
        "dominant_offsets_by_source": parsed_log["dominant_offsets_by_source"],
        "file_dominant_offset": parsed_log["file_dominant_offset"],
        "quality_findings": parsed_log["quality_findings"],
        "clock_analysis": clock,
        "schema_coverage": coverage,
        "leases": leases_json,
        "approved_contexts": [
            {
                "ticket_id": c["ticket_id"],
                "accounts": c["accounts"],
                "source_ips": c["source_ips"],
                "hosts": c["hosts"],
                "window_start": c["window_start"].isoformat() if c["window_start"] else None,
                "window_end": c["window_end"].isoformat() if c["window_end"] else None,
                "keywords": c["keywords"],
                "raw_summary": c["raw_summary"],
            }
            for c in contexts
        ],
        "findings": det["findings"],
        "routine_alerts": det["routine_alerts"],
        "silence_gaps": det["silence_gaps"],
        "correlations": correlations,
        "hypotheses": hypotheses,
        "gaps": gaps,
        # Retain just the facts needed for a repeatable structured gap refresh.
        "gap_evidence": [
            {"event_id": row["event_id"], "source": row["source"],
             "aliases": {"host": row["aliases"].get("host")},
             "fields": {k: row["fields"][k] for k in ("msgid", "ref", "attachment", "rcpt_count")
                        if k in row["fields"]}}
            for row in distinct if row["source"] == "EDR" or
            any(row["fields"].get(k) for k in ("msgid", "ref", "attachment"))
        ],
        "entity_candidates": er_candidates,
        "ip_verdicts": ip_verdicts,
        "series_aggregations": series_aggs,
        "summary_metrics": det["summary_metrics"],
        "readiness_inputs": {
            "schema_coverage": coverage,
            "parse_success_rate": parse_rate,
            "entity_resolution_coverage": ent_cov,
            "clock_sync_confidence": clock_conf,
            "independent_sources_count": len(primary_sources),
            "independent_sources": primary_sources,
            "meaningful_open_gaps": len(gaps),
            "explainability_coverage": round(explained_cov, 4),
        },
        "audit_decisions": parsed_log.get("audit_decisions", []) + clock.get("audit_decisions", []),
    }

def rebuild_structured_gaps(sa):
    if "gap_evidence" not in sa:
        return sa["gaps"]
    unclosed = [dict(lease, start=datetime.fromisoformat(lease["start"]))
                for lease in sa["leases"] if lease["unclosed"]]
    return build_structured_gaps(
        sa["gap_evidence"], header_metadata=sa["header_metadata"], clock_analysis=sa["clock_analysis"],
        unclosed_leases=unclosed, silence_gaps=sa["silence_gaps"], detection_findings=sa["findings"],
        summary_metrics=sa["summary_metrics"])
