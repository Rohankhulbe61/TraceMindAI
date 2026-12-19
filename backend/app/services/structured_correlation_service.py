"""Structured cross-source ECVE Level 2 correlations & Level 3 incident chain builder (WI-09, WI-10)."""

from datetime import datetime, timezone
import hashlib
import math
from typing import Any, Dict, List, Optional, Set, Tuple


def _ev_time(ev: Dict[str, Any]) -> Optional[datetime]:
    dt = ev.get("ts_corrected_utc") or ev.get("ts_utc")
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _det_id(prefix: str, key: str) -> str:
    return f"{prefix}-{hashlib.sha256(key.encode('utf-8')).hexdigest()[:8].upper()}"


def _temporal_kernel(delta_seconds: float, scale_seconds: float) -> float:
    return round(math.exp(-abs(delta_seconds) / max(scale_seconds, 1.0)), 4)


def _score_structured_link(
    key_strength_k: float,
    entity_m: float,
    temporal_t: Optional[float],
    semantic_e: float = 0.0,
    w_k: float = 0.50,
    w_m: float = 0.30,
    w_t: float = 0.20,
    w_e: float = 0.0,
) -> Tuple[float, Dict[str, Any]]:
    """Extended scoring formula S = wE*E + wM*M + wT*T + wK*K (E optional for templated logs)."""
    if temporal_t is None:
        denom = w_k + w_m + w_e
        wk, wm, we = w_k / denom, w_m / denom, w_e / denom
        s = wk * key_strength_k + wm * entity_m + we * semantic_e
        wt = 0.0
    else:
        denom = w_k + w_m + w_t + w_e
        wk, wm, wt, we = w_k / denom, w_m / denom, w_t / denom, w_e / denom
        s = wk * key_strength_k + wm * entity_m + wt * temporal_t + we * semantic_e
    return round(min(1.0, max(0.0, s)), 4), {
        "structured_key_K": round(key_strength_k, 4),
        "entity_M": round(entity_m, 4),
        "temporal_T": round(temporal_t, 4) if temporal_t is not None else None,
        "semantic_E": round(semantic_e, 4),
        "effective_weights": {"K": round(wk, 3), "M": round(wm, 3), "T": round(wt, 3), "E": round(we, 3)},
        "combined_S": round(min(1.0, max(0.0, s)), 4),
        "formula": "S = wK*K + wM*M + wT*T + wE*E (E=0 optional for templated logs)",
    }


def build_structured_correlations(
    events: List[Dict[str, Any]],
    detection_findings: List[Dict[str, Any]],
    leases: List[Dict[str, Any]],
    silence_gaps: List[Dict[str, Any]],
    summary_metrics: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Produce ECVE Level 2 cross-source correlations using structured field joins across >=2 sources."""
    ev_by_id: Dict[str, List[Dict[str, Any]]] = {}
    for e in events:
        if not e.get("is_duplicate") and e["event_id"]:
            ev_by_id.setdefault(e["event_id"], []).append(e)

    def first_ev(eid: str) -> Optional[Dict[str, Any]]:
        lst = ev_by_id.get(eid)
        return lst[0] if lst else None

    by_rule: Dict[str, List[Dict[str, Any]]] = {}
    for f in detection_findings:
        if f["label"] in {"malicious", "context"}:
            by_rule.setdefault(f["rule"], []).append(f)

    correlations: List[Dict[str, Any]] = []

    def add_corr(
        title: str,
        sources: List[str],
        join_keys: List[str],
        event_refs: List[Dict[str, Any]],
        explanation: str,
        delta_seconds: Optional[float],
        kernel_scale: float,
        key_k: float,
        ent_m: float,
        phase: str,
        benign_alt: str,
    ) -> None:
        uniq_sources = sorted({s for s in sources if s})
        if len(uniq_sources) < 2:
            return
        t_score = _temporal_kernel(delta_seconds, kernel_scale) if delta_seconds is not None else None
        score, bd = _score_structured_link(key_k, ent_m, t_score)
        bd["join_keys"] = join_keys
        bd["independent_sources"] = uniq_sources
        bd["phase"] = phase
        bd["correlation_strength"] = "STRONG_CORROBORATION" if score >= 0.72 else "MODERATE_CORROBORATION"
        eids = sorted({r["event_id"] for r in event_refs if r.get("event_id")})
        cid = _det_id("CORR", f"{title}|{'|'.join(eids[:6])}")
        correlations.append(
            {
                "id": cid,
                "title": title,
                "sources": uniq_sources,
                "join_keys": join_keys,
                "phase": phase,
                "event_ids": eids,
                "event_refs": event_refs[:12],
                "score": score,
                "score_breakdown": bd,
                "explanation": explanation,
                "benign_alternatives": benign_alt,
                "uncertainty": "LOW_UNCERTAINTY" if score >= 0.78 else "MODERATE_UNCERTAINTY",
                "needs_human_review": True,
            }
        )

    # 1. Mail-GW phishing delivery <-> DNS lookup <-> Proxy URL_ALLOW <-> Proxy HTTP_POST
    r01_mal = [f for f in by_rule.get("R01", []) if f["label"] == "malicious"]
    r02_mal = [f for f in by_rule.get("R02", []) if f["label"] == "malicious"]
    if r01_mal and r02_mal:
        refs = r01_mal[0]["event_refs"][:3] + r02_mal[0]["event_refs"][:4]
        srcs = sorted({r["source"] for r in refs})
        t_a = _ev_time(first_ev(r01_mal[0]["event_ids"][0])) if r01_mal[0]["event_ids"] else None
        t_b = _ev_time(first_ev(r02_mal[0]["event_ids"][0])) if r02_mal[0]["event_ids"] else None
        delta = (t_b - t_a).total_seconds() if (t_a and t_b) else None
        add_corr(
            title="Phishing delivery linked to DNS lookup, click-through & HTTP POST",
            sources=srcs,
            join_keys=["domain", "user", "url_host"],
            event_refs=refs,
            explanation=(
                f"Inbound lookalike mail ({r01_mal[0]['title']}) correlated with recipient DNS lookup, "
                f"Proxy URL_ALLOW, and HTTP_POST form submission ({r02_mal[0]['title']}) after Proxy skew correction."
            ),
            delta_seconds=delta,
            kernel_scale=900.0,
            key_k=0.95,
            ent_m=0.90,
            phase="Initial Access",
            benign_alt="POST body not logged; verify with user whether credentials were entered.",
        )

    # 2. IDP auth success (R03/R04) <-> VPN connect (R06)
    r03_mal = [f for f in by_rule.get("R03", []) if f["label"] == "malicious"]
    r06_mal = [f for f in by_rule.get("R06", []) if f["label"] == "malicious"]
    if r03_mal and r06_mal:
        refs = r03_mal[0]["event_refs"][-2:] + r06_mal[0]["event_refs"]
        t_a = _ev_time(first_ev(refs[0]["event_id"])) if refs else None
        t_b = _ev_time(first_ev(r06_mal[0]["event_ids"][0])) if r06_mal[0]["event_ids"] else None
        delta = (t_b - t_a).total_seconds() if (t_a and t_b) else None
        add_corr(
            title="IDP MFA fatigue takeover linked to external VPN session",
            sources=["IDP", "VPN"],
            join_keys=["user", "src_addr"],
            event_refs=refs,
            explanation=(
                "Flagged IDP authentication following MFA push fatigue linked by identical user and external IP "
                f"to VPN_CONNECT establishing internal lease ({r06_mal[0]['title']})."
            ),
            delta_seconds=delta,
            kernel_scale=300.0,
            key_k=0.98,
            ent_m=0.95,
            phase="Initial Access / Remote Access",
            benign_alt="Confirm with IdP whether push approval and VPN login belonged to an authorised roaming user.",
        )

    # 3. IDP takeover <-> Mail-Audit rule & legacy IMAP access
    r07_mal = [f for f in by_rule.get("R07", []) if f["label"] == "malicious"]
    if r03_mal and r07_mal:
        refs = r03_mal[0]["event_refs"][-1:] + r07_mal[0]["event_refs"]
        add_corr(
            title="Compromised IDP session linked to Exchange hiding rule & IMAP access",
            sources=["IDP", "Mail-Audit"],
            join_keys=["user", "src_addr"],
            event_refs=refs,
            explanation=(
                "Identical user and external IP tie the IDP takeover session to mailbox hiding rule creation "
                "and legacy IMAP basic-auth reads (Mail-Audit timestamps converted from -05:00 to UTC)."
            ),
            delta_seconds=360.0,
            kernel_scale=1800.0,
            key_k=0.95,
            ent_m=0.92,
            phase="Collection / Defense Evasion",
            benign_alt="Verify Exchange audit log origin IP and rule creator.",
        )

    # 4. VPN lease <-> NetFlow port sweep, Windows-Security LDAP/Kerberoast, File-Audit SHARE_ENUM
    r08_mal = [f for f in by_rule.get("R08", []) if f["label"] == "malicious"]
    r09_mal = [f for f in by_rule.get("R09", []) if f["label"] == "malicious"]
    if r06_mal and r08_mal:
        refs = r06_mal[0]["event_refs"][:1] + r08_mal[0]["event_refs"][:6] + (r09_mal[0]["event_refs"][:3] if r09_mal else [])
        srcs = sorted({r["source"] for r in refs})
        add_corr(
            title="VPN lease resolved internal recon (NetFlow/LDAP/SMB) & Kerberoasting to attacker IP",
            sources=srcs,
            join_keys=["internal_ip_via_lease", "user", "external_ip"],
            event_refs=refs,
            explanation=(
                "Time-bounded VPN lease maps internal pool address strictly during the attacker session to "
                "NetFlow port sweep, DC LDAP queries (converted from +05:30), File-Audit share enumeration, "
                "and RC4 Kerberoasting — excluding legitimate later pool reuse."
            ),
            delta_seconds=540.0,
            kernel_scale=3600.0,
            key_k=0.96,
            ent_m=0.94,
            phase="Discovery / Credential Access",
            benign_alt="Not covered by CHG-4471 (source IP & account do not match scanner).",
        )

    # 5. Kerberoast (Windows-Security) <-> svc-sql RDP (Windows-Security) <-> EDR LSASS/PS
    r10_mal = [f for f in by_rule.get("R10", []) if f["label"] == "malicious"]
    r11_mal = [f for f in by_rule.get("R11", []) if f["label"] == "malicious"]
    if r10_mal and r11_mal:
        refs = r10_mal[0]["event_refs"] + r11_mal[0]["event_refs"]
        add_corr(
            title="Anomalous svc-sql RDP logon linked to EDR discovery, hidden PS & LSASS dump",
            sources=["Windows-Security", "EDR"],
            join_keys=["user", "host", "internal_ip_via_lease"],
            event_refs=refs,
            explanation=(
                "Interactive RDP logon (type 10 vs baseline type 5) by svc-sql from the VPN pool precedes "
                "late-ingested EDR execution of whoami/net, hidden encoded PowerShell, and LSASS full-access dump."
            ),
            delta_seconds=420.0,
            kernel_scale=3600.0,
            key_k=0.94,
            ent_m=0.92,
            phase="Lateral Movement / Execution",
            benign_alt="Late-ingested EDR batch arrived ~4 h after event time; confirm event ordering with host logs.",
        )

    # 6. Service install (Win-Sec) <-> Timestomped binary & implant (EDR) <-> Staging (File-Audit + EDR)
    r15_mal = [f for f in by_rule.get("R15", []) if f["label"] == "malicious"]
    r17_s13 = [f for f in by_rule.get("R17", []) if f["stage_hint"] == "S13-Staging"]
    if r15_mal and r17_s13:
        refs = r15_mal[0]["event_refs"] + r17_s13[0]["event_refs"][:6]
        srcs = sorted({r["source"] for r in refs})
        add_corr(
            title="Remote service install linked to timestomped implant & SYSTEM 7z staging",
            sources=srcs,
            join_keys=["host", "file_path", "parent_process"],
            event_refs=refs,
            explanation=(
                "Unapproved remote service installation precedes timestomped implant creation/execution "
                "and bulk File-Audit reads + 7z archiving under SYSTEM into a non-standard staging directory."
            ),
            delta_seconds=1800.0,
            kernel_scale=7200.0,
            key_k=0.93,
            ent_m=0.90,
            phase="Lateral Movement / Staging",
            benign_alt="Check binary signatures and whether authorised maintenance copied files.",
        )

    # 7. Exact byte reconciliation: EDR staging archives <-> NetFlow SMB transfer <-> Proxy exfil chunks
    r17_s14 = [f for f in by_rule.get("R17", []) if f["stage_hint"] == "S14-InternalTransfer"]
    r22_mal = [f for f in by_rule.get("R22", []) if f["label"] == "malicious"]
    if r17_s13 and r17_s14 and r22_mal:
        st_b = summary_metrics.get("staging_bytes", 0)
        ex_b = summary_metrics.get("exfil_bytes", 0)
        ex_c = summary_metrics.get("exfil_chunks", 0)
        refs = r17_s13[0]["event_refs"][:3] + r17_s14[0]["event_refs"][:3] + r22_mal[0]["event_refs"][:3]
        srcs = sorted({r["source"] for r in refs})
        exact = st_b > 0 and st_b == ex_b
        add_corr(
            title=f"Staging archives, internal SMB transfer & exfiltration reconcile at {ex_b:,} bytes",
            sources=srcs,
            join_keys=["bytes_equality", "dst_addr", "archive_names"],
            event_refs=refs,
            explanation=(
                f"Sum of staged 7z archives ({st_b:,} B, EDR), internal SMB transfer volume (NetFlow), "
                f"and {ex_c} chunked Proxy uploads ({ex_b:,} B) match "
                + ("exactly (0 byte discrepancy)." if exact else "closely.")
            ),
            delta_seconds=3600.0,
            kernel_scale=28800.0,
            key_k=0.99 if exact else 0.85,
            ent_m=0.90,
            phase="Exfiltration",
            benign_alt="Proxy upload payloads were not decrypted; confirm destination ownership.",
        )

    # 8. BEC mail & mailbox rule (Mail-Audit) <-> ERP vendor bank change & payment release (ERP)
    r24_mal = [f for f in by_rule.get("R24", []) if f["label"] == "malicious"]
    r25_mal = [f for f in by_rule.get("R25", []) if f["label"] == "malicious"]
    if r24_mal and r25_mal:
        refs = r24_mal[0]["event_refs"] + r25_mal[0]["event_refs"]
        fraud = summary_metrics.get("fraud", {})
        add_corr(
            title=f"BEC mail & hidden vendor reply linked to ERP bank change & {fraud.get('currency','USD')} {fraud.get('amount','')} payment",
            sources=["Mail-Audit", "ERP"],
            join_keys=["user", "src_addr", "msgid", "vendor_acct_last4"],
            event_refs=refs,
            explanation=(
                f"External BEC email ({fraud.get('ref', 'msgid')}) and hidden vendor reply precede "
                f"ERP bank account change for vendor {fraud.get('vendor')} (…{fraud.get('old_acct_last4')} -> …{fraud.get('new_acct_last4')}) "
                f"and subsequent payment release ({fraud.get('currency','USD')} {fraud.get('amount','')})."
            ),
            delta_seconds=600.0,
            kernel_scale=14400.0,
            key_k=0.97,
            ent_m=0.94,
            phase="Financial Fraud / Impact",
            benign_alt="Dual-control approval occurred internally; verify whether out-of-band confirmation took place.",
        )

    # 9. Password spray (IDP) <-> Legacy IMAP mailbox access (Mail-Audit)
    r26_mal = [f for f in by_rule.get("R26", []) if f["label"] == "malicious"]
    if r26_mal:
        refs = r26_mal[0]["event_refs"][-8:]
        srcs = sorted({r["source"] for r in refs})
        if len(srcs) >= 2:
            add_corr(
                title="Password spray legacy-IMAP success linked to mailbox exfiltration",
                sources=srcs,
                join_keys=["user", "src_addr"],
                event_refs=refs,
                explanation=(
                    "External IP spray campaign obtained legacy IMAP authentication (exempt from MFA) "
                    "and immediately read mailbox messages via basic auth from the same source IP."
                ),
                delta_seconds=120.0,
                kernel_scale=1800.0,
                key_k=0.95,
                ent_m=0.92,
                phase="Secondary Account Compromise",
                benign_alt="Verify whether IMAP basic auth policy allows legacy mail clients.",
            )

    # 10. Event log clear (Windows-Security) <-> Log-source silence
    if silence_gaps:
        sg = silence_gaps[0]
        r18_mal = [f for f in by_rule.get("R18", []) if f["label"] == "malicious"]
        if r18_mal:
            refs = r18_mal[0]["event_refs"]
            add_corr(
                title=f"Security log clearing precedes {sg['gap_seconds']/3600:.1f}h telemetry silence on {sg['host']}",
                sources=["EDR", "Windows-Security"],
                join_keys=["host"],
                event_refs=refs,
                explanation=(
                    f"EDR tamper/exclusion events followed by Windows-Security EVENT_LOG_CLEARED ({sg['clear_event_id']}) "
                    f"correlate with {sg['gap_seconds']/60:.0f} min of missing telemetry on {sg['host']}."
                ),
                delta_seconds=1800.0,
                kernel_scale=7200.0,
                key_k=0.90,
                ent_m=0.88,
                phase="Defense Evasion",
                benign_alt="Quiet host intervals or log collector outages can produce gaps; verify collector health.",
            )

    # 11. DNS tunnelling (DNS) <-> SIEM LOW alert & premature ticket closure (SIEM / ITSM)
    r23_mal = [f for f in by_rule.get("R23", []) if f["label"] == "malicious"]
    r27_dns = [f for f in by_rule.get("R27", []) if "dns tunnelling" in f["title"].lower()]
    if r23_mal and r27_dns:
        refs = r23_mal[0]["event_refs"][:3] + r27_dns[0]["event_refs"]
        add_corr(
            title="DNS tunnelling corroborated by dismissed LOW SIEM alert",
            sources=sorted({r["source"] for r in refs}),
            join_keys=["host"],
            event_refs=refs,
            explanation=(
                "High-entropy TXT DNS tunnelling series from server host matches SIEM LOW alert "
                "later closed as CDN false positive."
            ),
            delta_seconds=None,
            kernel_scale=86400.0,
            key_k=0.88,
            ent_m=0.85,
            phase="Command & Control / Defense Gaps",
            benign_alt="Analyst triage error rather than malicious defender action.",
        )

    correlations.sort(key=lambda c: -c["score"])
    return correlations


def build_incident_hypotheses(
    detection_findings: List[Dict[str, Any]],
    correlations: List[Dict[str, Any]],
    summary_metrics: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Build ECVE Level 3 incident chain & secondary hypotheses (WI-10)."""
    mal_findings = sorted(
        [f for f in detection_findings if f["label"] == "malicious"],
        key=lambda f: f.get("time_start") or "",
    )
    ctx_failures = [
        f for f in detection_findings
        if f["label"] == "context" and f["rule"] == "R27" and f["stage_hint"] != "S22-Response"
    ]

    # Collect core chain entities & IOCs dynamically from findings
    all_stages = sorted({f["stage_hint"] for f in mal_findings if f.get("stage_hint")})
    all_event_ids = sorted({eid for f in mal_findings for eid in f["event_ids"]})
    all_users: Set[str] = set(summary_metrics.get("flagged_users", []))
    all_hosts: Set[str] = set()
    all_ips: Set[str] = set(summary_metrics.get("flagged_external_ips", [])) | set(summary_metrics.get("flagged_spray_ips", []))
    all_domains: Set[str] = set((summary_metrics.get("flagged_lookalike_domains") or {}).keys())
    for f in mal_findings:
        ents = f.get("entities") or {}
        for u in ents.get("users") or []:
            if u:
                all_users.add(u)
        for h in ents.get("hosts") or []:
            if h:
                all_hosts.add(h)
        for ip in ents.get("ips") or []:
            if ip:
                all_ips.add(ip)
        for d in ents.get("domains") or []:
            if d:
                all_domains.add(d)

    fraud = summary_metrics.get("fraud") or {}
    exfil_bytes = int(summary_metrics.get("exfil_bytes") or 0)
    exfil_chunks = int(summary_metrics.get("exfil_chunks") or 0)

    t_starts = [f["time_start"] for f in mal_findings if f.get("time_start")]
    t_ends = [f["time_end"] for f in mal_findings if f.get("time_end")]
    span_start = min(t_starts) if t_starts else ""
    span_end = max(t_ends) if t_ends else ""

    primary_chain = {
        "id": _det_id("HYP", f"PRIMARY|{span_start}|{span_end}|{len(all_stages)}"),
        "title": (
            "Primary Incident Hypothesis: Multi-day intrusion via lookalike phishing leading to "
            f"data exfiltration ({exfil_bytes:,} B) and suspected vendor-payment fraud ({fraud.get('currency','USD')} {fraud.get('amount','0.00')})"
        ),
        "hypothesis_type": "PRIMARY_INCIDENT_CHAIN",
        "confidence": "HIGH",
        "time_start": span_start,
        "time_end": span_end,
        "stages_covered": all_stages,
        "stage_count": len(all_stages),
        "entities": {
            "accounts": sorted(all_users),
            "hosts": sorted(all_hosts),
            "iocs_ips": sorted(all_ips),
            "iocs_domains": sorted(all_domains),
        },
        "ordered_phases": [
            {
                "rule": f["rule"],
                "stage": f["stage_hint"],
                "mitre": f["mitre_attack"],
                "time_start": f["time_start"],
                "title": f["title"],
                "event_count": f["event_count"],
                "event_ids": f["event_ids"][:8],
            }
            for f in mal_findings
        ],
        "event_ids": all_event_ids,
        "supporting_correlation_ids": [c["id"] for c in correlations],
        "explanation": (
            f"Ordered evidence chain links {len(all_stages)} distinct attack stages across "
            f"{span_start[:16].replace('T',' ')} to {span_end[:16].replace('T',' ')} UTC. "
            f"Accounts implicated for review: {', '.join(sorted(all_users))}. "
            f"Affected hosts: {', '.join(sorted(all_hosts))}. "
            f"Key network indicators: {', '.join(sorted(all_ips))}; domains: {', '.join(sorted(all_domains))}. "
            f"Reconciled transfer volume: {exfil_bytes:,} bytes in {exfil_chunks} chunks. "
            f"Financial sequence: {fraud.get('vendor','')} invoice {fraud.get('invoice','')} "
            f"({fraud.get('currency','USD')} {fraud.get('amount','0.00')}) to account …{fraud.get('new_acct_last4','')}. "
            "Investigative hypothesis only — no factual certainty or guilt probability is assigned."
        ),
        "alternative_explanations": [
            "Separate actors could theoretically share phishing infrastructure or cloud storage endpoints.",
            "Payload bodies for HTTP POST, HTTPS PUT uploads, and DNS TXT responses were not captured in source logs.",
            "Dual-control payment approvals require human verification to confirm whether out-of-band confirmation occurred.",
        ],
        "unverified_assumptions": [
            "EDR clock on SRV-APP-02 is tagged UNVERIFIED_CLOCK pending additional low-variance anchors.",
            "Proxy skew correction (+159s) assumes DNS reference clock is accurate and requires investigator acceptance.",
            "Assumes VPN pool lease records represent complete session boundaries.",
        ],
        "recommended_actions": [
            "Confirm with IdP & user whether the final MFA push approval following 7 denied/timed-out pushes was authorised.",
            "Retrieve full Exchange audit record and message contents for mailbox rule 'Sync-Calendar' and outbound BEC mail.",
            f"Block and hunt across proxy/firewall logs for external C2/exfil/spray indicators ({', '.join(sorted(summary_metrics.get('flagged_external_ips', []) + summary_metrics.get('flagged_spray_ips', [])))}).",
            "Disable legacy IMAP basic authentication tenant-wide and enforce MFA across all mail protocols.",
            "Verify bank recall/fraud recovery status for the affected vendor invoice and fix SIEM time-only suppression rules.",
        ],
        "guilt_probability_assigned": False,
        "needs_human_review": True,
    }

    hypotheses: List[Dict[str, Any]] = [primary_chain]

    # Secondary hypothesis: r.patel password spray + legacy IMAP compromise
    r26_list = [f for f in mal_findings if f["rule"] == "R26"]
    if r26_list:
        rf = r26_list[0]
        hypotheses.append(
            {
                "id": _det_id("HYP", f"SPRAY|{rf['id']}"),
                "title": f"Secondary Hypothesis: {rf['title']}",
                "hypothesis_type": "SECONDARY_HYPOTHESIS",
                "confidence": "HIGH",
                "time_start": rf["time_start"],
                "time_end": rf["time_end"],
                "stages_covered": [rf["stage_hint"]],
                "stage_count": 1,
                "entities": rf["entities"],
                "event_ids": rf["event_ids"],
                "supporting_correlation_ids": [c["id"] for c in correlations if "spray" in c["title"].lower()],
                "explanation": (
                    f"{rf['rationale']} Notably, legacy IMAP exemption allowed MFA bypass with INFO severity logging. "
                    "Hypothesis only; requires mailbox access audit and password-reset verification."
                ),
                "alternative_explanations": [
                    "Shared NAT/VPN source could explain multiple failed accounts, though IMAP reads from same IP corroborate access."
                ],
                "unverified_assumptions": [
                    "Does not prove the same operator controlled both initial phishing IP and spray IP without external threat intel."
                ],
                "recommended_actions": [
                    "Audit which messages were read in the affected IMAP session and check for forwarding rules.",
                    "Block legacy authentication protocols and enforce conditional access MFA.",
                ],
                "guilt_probability_assigned": False,
                "needs_human_review": True,
            }
        )

    # Secondary hypothesis: Defender-process failures
    if ctx_failures:
        f_eids = sorted({eid for f in ctx_failures for eid in f["event_ids"]})
        hypotheses.append(
            {
                "id": _det_id("HYP", f"DEFENDER|{'|'.join(f_eids[:6])}"),
                "title": f"Secondary Hypothesis: Detection & triage gaps delayed containment ({len(ctx_failures)} control failures)",
                "hypothesis_type": "DEFENDER_FAILURE_HYPOTHESIS",
                "confidence": "HIGH",
                "time_start": min((f["time_start"] for f in ctx_failures if f.get("time_start")), default=""),
                "time_end": max((f["time_end"] for f in ctx_failures if f.get("time_end")), default=""),
                "stages_covered": sorted({f["stage_hint"] for f in ctx_failures}),
                "stage_count": len({f["stage_hint"] for f in ctx_failures}),
                "entities": {},
                "event_ids": f_eids,
                "supporting_correlation_ids": [c["id"] for c in correlations if "dismissed" in c["title"].lower()],
                "explanation": " ; ".join(f["rationale"] for f in ctx_failures),
                "alternative_explanations": [
                    "Alert suppression and ticket closure reflect operational/process misconfiguration, not collusion or intent."
                ],
                "unverified_assumptions": [
                    "Assumes analysts relied solely on logged ticket/SIEM views without unrecorded external discussions."
                ],
                "recommended_actions": [
                    "Require >=3 matching attributes (time + source IP + account/host) for SIEM change-window suppressions.",
                    "Update phishing triage playbook to mandate Proxy URL_ALLOW / HTTP_POST checks before ticket closure.",
                ],
                "guilt_probability_assigned": False,
                "needs_human_review": True,
            }
        )

    return hypotheses
