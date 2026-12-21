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
    by_rule: Dict[str, List[Dict[str, Any]]] = {}
    for f in detection_findings:
        if f["label"] in {"malicious", "context"}:
            by_rule.setdefault(f["rule"], []).append(f)

    correlations: List[Dict[str, Any]] = []

    titles_by_event = {}
    for finding in detection_findings:
        for eid in finding["event_ids"]:
            titles_by_event.setdefault(eid, []).append(finding["title"])

    def add_corr(
        title: str,
        sources: List[str],
        join_keys: List[str],
        event_refs: List[Dict[str, Any]],
        kernel_scale: float,
        key_k: float,
        ent_m: float,
        phase: str,
        benign_alt: str,
    ) -> None:
        uniq_sources = sorted({r["source"] for r in event_refs if r.get("source")})
        times = [datetime.fromisoformat(r["ts_corrected_utc"]) if r.get("ts_corrected_utc") else None
                 for r in event_refs]
        delta_seconds = ((max(times) - min(times)).total_seconds()
                         if len(times) > 1 and all(times) else None)
        if len(uniq_sources) < 2:
            return
        # Repeated join values must span independent sources.
        shared = {}
        for key in ("user", "host", "src_addr"):
            sources_by_value = {}
            for ref in event_refs:
                value = ref.get(key)
                if value and value not in {"-", "unknown", "SYSTEM"}:
                    sources_by_value.setdefault(value, set()).add(ref["source"])
            if any(len(seen) > 1 for seen in sources_by_value.values()):
                shared[key] = True
        if not shared:
            key_k, ent_m = min(key_k, 0.45), min(ent_m, 0.35)
        t_score = _temporal_kernel(delta_seconds, kernel_scale) if delta_seconds is not None else None
        score, bd = _score_structured_link(key_k, ent_m, t_score)
        bd["observed_span_seconds"] = delta_seconds
        bd["candidate_keys"] = join_keys
        bd["join_keys"] = sorted(shared)
        bd["independent_sources"] = uniq_sources
        bd["phase"] = phase
        bd["correlation_strength"] = "STRONG_CORROBORATION" if score >= 0.72 else "MODERATE_CORROBORATION"
        if not shared:
            title = "Unverified sequence: " + title
            bd["correlation_strength"] = "WEAK_SINGLE_SIGNAL"
        eids = sorted({r["event_id"] for r in event_refs if r.get("event_id")})
        cid = _det_id("CORR", f"{title}|{'|'.join(eids[:6])}")
        correlations.append(
            {
                "id": cid,
                "title": title,
                "sources": uniq_sources,
                "join_keys": sorted(shared),
                "phase": phase,
                "event_ids": eids,
                "event_refs": event_refs[:12],
                "score": score,
                "score_breakdown": bd,
                "explanation": (
                    ("Shared fields: " + ", ".join(sorted(shared)) + ". " if shared else
                     "Candidate sequence only. No common user, host or source address verified. ")
                    + "Review: " + " / ".join(dict.fromkeys(
                        name for eid in eids for name in titles_by_event.get(eid, [])))
                ),
                "benign_alternatives": benign_alt,
                "uncertainty": ("HIGH_UNCERTAINTY" if not shared else
                                "LOW_UNCERTAINTY" if score >= 0.78 else "MODERATE_UNCERTAINTY"),
                "needs_human_review": True,
            }
        )

    # 1. Mail-GW phishing delivery <-> DNS lookup <-> Proxy URL_ALLOW <-> Proxy HTTP_POST
    r01_mal = [f for f in by_rule.get("R01", []) if f["label"] == "malicious"]
    r02_mal = [f for f in by_rule.get("R02", []) if f["label"] == "malicious"]
    if r01_mal and r02_mal:
        refs = r01_mal[0]["event_refs"][:3] + r02_mal[0]["event_refs"][:4]
        srcs = sorted({r["source"] for r in refs})
        add_corr(
            title="Phishing delivery linked to DNS lookup, click-through & HTTP POST",
            sources=srcs,
            join_keys=["domain", "user", "url_host"],
            event_refs=refs,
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
        add_corr(
            title="IDP MFA fatigue indicators linked to external VPN session",
            sources=["IDP", "VPN"],
            join_keys=["user", "src_addr"],
            event_refs=refs,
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
            title="Flagged IDP session linked to Exchange hiding rule & IMAP access",
            sources=["IDP", "Mail-Audit"],
            join_keys=["user", "src_addr"],
            event_refs=refs,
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
            title="Review VPN lease alongside internal discovery events",
            sources=srcs,
            join_keys=["internal_ip_via_lease", "user", "external_ip"],
            event_refs=refs,
            kernel_scale=3600.0,
            key_k=0.96,
            ent_m=0.94,
            phase="Discovery / Credential Access",
            benign_alt="Not covered by a verified change (source IP & account do not match scanner).",
        )

    # 5. Kerberoast (Windows-Security) <-> service account RDP (Windows-Security) <-> EDR LSASS/PS
    r10_mal = [f for f in by_rule.get("R10", []) if f["label"] == "malicious"]
    r11_mal = [f for f in by_rule.get("R11", []) if f["label"] == "malicious"]
    if r10_mal and r11_mal:
        refs = r10_mal[0]["event_refs"] + r11_mal[0]["event_refs"]
        add_corr(
            title="Anomalous service account RDP logon linked to EDR discovery, hidden PS & LSASS dump",
            sources=["Windows-Security", "EDR"],
            join_keys=["user", "host", "internal_ip_via_lease"],
            event_refs=refs,
            kernel_scale=3600.0,
            key_k=0.94,
            ent_m=0.92,
            phase="Lateral Movement / Execution",
            benign_alt="Late-ingested EDR batch arrived after event time; confirm event ordering with host logs.",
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
        refs = r17_s13[0]["event_refs"][:3] + r17_s14[0]["event_refs"][:3] + r22_mal[0]["event_refs"][:3]
        srcs = sorted({r["source"] for r in refs})
        exact = st_b > 0 and st_b == ex_b
        add_corr(
            title=f"Staging archives, internal SMB transfer & exfiltration review of {ex_b:,} uploaded bytes",
            sources=srcs,
            join_keys=["bytes_equality", "dst_addr", "archive_names"],
            event_refs=refs,
            kernel_scale=28800.0,
            key_k=0.99 if exact else 0.85,
            ent_m=0.90,
            phase="Exfiltration",
            benign_alt="Proxy upload payloads were not decrypted; confirm destination ownership.",
        )

    # 8. BEC mail & mailbox rule (Mail-Audit) <-> ERP vendor bank change & payment release (ERP)
    r24_mal = [f for f in by_rule.get("R24", []) if f["label"] == "malicious"]
    r25_mal = [f for f in by_rule.get("R25", []) if f["label"] == "malicious"]
    if r24_mal and r25_mal and (summary_metrics.get("fraud") or {}).get("ref"):
        refs = r24_mal[0]["event_refs"] + r25_mal[0]["event_refs"]
        fraud = summary_metrics.get("fraud", {})
        add_corr(
            title=f"BEC mail & hidden vendor reply linked to ERP bank change & {fraud.get('currency','')} {fraud.get('amount','')} payment",
            sources=["Mail-Audit", "ERP"],
            join_keys=["user", "src_addr", "msgid", "vendor_acct_last4"],
            event_refs=refs,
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
    leases=(),
) -> List[Dict[str, Any]]:
    """Build ECVE Level 3 incident chain & secondary hypotheses (WI-10)."""
    mal_findings = sorted(
        [f for f in detection_findings if f["label"] == "malicious"],
        key=lambda f: f.get("time_start") or "",
    )
    if not mal_findings:
        return []

    import networkx as nx
    graph = nx.Graph()
    for index, finding in enumerate(mal_findings):
        graph.add_node(index)
        graph.add_edges_from((index, ("event", eid)) for eid in finding["event_ids"])
        for ref in finding.get("event_refs", []):
            for field, kind in (("user", "users"), ("host", "hosts"), ("device_id", "devices"),
                                ("src_addr", "ips"), ("dst", "ips")):
                value = ref.get(field)
                if not value or value in ("SYSTEM", "UNKNOWN", "-"):
                    continue
                if kind == "ips" and any(l["assigned_ip"] == value for l in leases):
                    for lease in leases:
                        t = ref.get("ts_corrected_utc")
                        if (value == lease["assigned_ip"] and t and lease["start"].isoformat() <= t
                                and (not lease["end"] or t <= lease["end"].isoformat())):
                            graph.add_edge(index, ("users", lease["user"]))
                            graph.add_edge(index, ("ips", lease["external_ip"]))
                    continue
                graph.add_edge(index, (kind, value))
        for kind in ("users", "hosts", "domains", "devices", "ips", "artifacts", "msgids"):
            for value in (finding.get("entities") or {}).get(kind, []):
                if kind == "ips" and any(l["assigned_ip"] == value for l in leases):
                    continue
                if value and value not in {"-", "UNKNOWN"}:
                    graph.add_edge(index, (kind, value))
    # Link a requested service principal to a later login on the named server.
    # A credential dump can support a subsequent pivot only via that same session.
    sessions = {}
    for idx, f in enumerate(mal_findings):
        ent = f["entities"]
        if f["rule"] == "R09":
            for spn in ent.get("spns", []):
                server = spn.partition("/")[2].split(".")[0].split(":")[0]
                if server:
                    sessions[server.casefold()] = idx
        if f["rule"] == "R10":
            for host in ent.get("hosts", []):
                prior = sessions.get(host.casefold())
                if prior is not None:
                    graph.add_edge(prior, idx, relation="possible_service_credential_reuse")
        if f["rule"] in {"R13", "R14"}:
            for prior, earlier in enumerate(mal_findings[:idx]):
                if earlier["rule"] == "R11" and nx.has_path(graph, prior, idx):
                    graph.add_edge(prior, idx, relation="possible_privileged_credential_reuse")

    for link in correlations:
        if not link.get("join_keys"):
            continue
        nodes = [("event", eid) for eid in link["event_ids"] if ("event", eid) in graph]
        graph.add_edges_from(zip(nodes, nodes[1:]))
    clusters = [sorted(i for i in group if isinstance(i, int)) for group in nx.connected_components(graph)]
    clusters.sort(key=lambda group: (*_component_support([mal_findings[i] for i in group]), len(group)), reverse=True)

    return [_component([mal_findings[i] for i in group], correlations, rank, summary_metrics)
            for rank, group in enumerate(clusters)]


_TACTICS = {
    "R01": "Initial Access", "R02": "Initial Access", "R03": "Credential Access",
    "R04": "Initial Access", "R05": "Persistence", "R06": "Initial Access",
    "R07": "Collection", "R08": "Discovery", "R09": "Credential Access",
    "R10": "Lateral Movement", "R11": "Credential Access", "R12": "Execution",
    "R13": "Lateral Movement", "R14": "Credential Access", "R15": "Lateral Movement",
    "R16": "Defense Evasion", "R17": "Collection", "R18": "Defense Evasion",
    "R19": "Defense Evasion", "R20": "Persistence", "R21": "Command and Control",
    "R22": "Exfiltration", "R23": "Command and Control", "R24": "Collection",
    "R25": "Impact", "R26": "Credential Access",
}
_AUDIT_TACTICS = {
    "External sign-in link delivered and opened": "Initial Access",
    "Broad application consent followed by mailbox access": "Persistence",
    "Mailbox access after application consent": "Collection",
    "Mail forwarding or concealment rule": "Collection",
    "Bulk directory enumeration through a VPN lease": "Discovery",
    "Remote host logon followed by credential process activity": "Lateral Movement",
    "Privileged NTLM network logon from a server to a domain controller": "Lateral Movement",
    "Credential process dump telemetry": "Credential Access",
    "Credential-named file read by an account with a flagged VPN session": "Credential Access",
    "Logon-triggered or event-triggered persistence": "Persistence",
    "Large archives written after compression": "Collection",
    "Bulk share copies linked to an archive-staging account": "Collection",
    "Backup job disabled by a user": "Impact",
}


def _tactic(finding):
    return finding.get("tactic") or _TACTICS.get(finding["rule"]) or _AUDIT_TACTICS.get(finding["stage_hint"])


def _component_support(findings):
    return (
        len({tactic for finding in findings if (tactic := _tactic(finding))}),
        len({ref["source"] for finding in findings for ref in finding["event_refs"] if ref.get("source")}),
    )


def _component(mal_findings, correlations, rank, summary_metrics):
    from app.services.session_context_service import is_private_ip
    all_stages = list(dict.fromkeys(f["stage_hint"] for f in mal_findings if f.get("stage_hint")))
    tactics = list(dict.fromkeys(tactic for f in mal_findings if (tactic := _tactic(f))))
    all_event_ids = sorted({eid for f in mal_findings for eid in f["event_ids"]})
    sources = sorted({ref["source"] for f in mal_findings for ref in f["event_refs"] if ref.get("source")})
    support = min(len(sources), len(tactics))
    all_users, all_hosts, all_ips, all_domains = set(), set(), set(), set()
    compromised, targeted = set(), set()
    for finding in mal_findings:
        if finding["severity"] not in {"HIGH", "MEDIUM", "CRITICAL"}:
            continue
        entities = finding.get("entities") or {}
        refs = finding["event_refs"]
        users = {u for u in entities.get("users", []) if u}
        if finding["rule"] in {"R01", "R02", "R26"} or finding["stage_hint"] == "External sign-in link delivered and opened":
            targeted.update(users)
            compromised.update(ref["user"] for ref in refs if ref.get("user") and ref["type"] == "AUTH_SUCCESS")
        elif finding["stage_hint"] == "Authentication failures across many accounts":
            targeted.update(users)
            compromised.update(ref["user"] for ref in refs if ref.get("user") and ref["type"] == "AUTH_SUCCESS")
        else:
            compromised.update(users)
        all_users.update(users)
        all_hosts.update(h for h in entities.get("hosts", []) if h)
        all_domains.update(d for d in entities.get("domains", []) if d)
        seen_sources = {ref.get("src_addr") for ref in refs}
        seen_destinations = {ref.get("dst") for ref in refs}
        actor_ips = set(entities.get("actor_ips", entities.get("ips", []))) & seen_sources
        destination_ips = set(entities.get("destination_ips", entities.get("ips", []))) & seen_destinations
        all_ips.update(ip for ip in actor_ips | destination_ips if ip and not is_private_ip(ip))

    t_starts = [f["time_start"] for f in mal_findings if f.get("time_start")]
    t_ends = [f["time_end"] for f in mal_findings if f.get("time_end")]
    span_start = min(t_starts) if t_starts else ""
    span_end = max(t_ends) if t_ends else ""

    primary_chain = {
        "id": _det_id("HYP", f"{rank}|{all_event_ids[0]}|{span_start}|{span_end}|{len(all_stages)}"),
        "title": f"Review possible linked activity across {len(all_stages)} observed stages",
        "hypothesis_type": "SECONDARY_HYPOTHESIS" if rank else "PRIMARY_INCIDENT_CHAIN",
        "confidence": "HIGH" if support >= 3 else "MEDIUM" if support >= 2 else "LOW",
        "time_start": span_start,
        "time_end": span_end,
        "stages_covered": all_stages,
        "tactics_covered": tactics,
        "sources": sources,
        "stage_count": len(all_stages),
        "entities": {
            "accounts": sorted(all_users),
            "compromised_accounts": sorted(compromised),
            "targeted_accounts": sorted(targeted - compromised),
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
        "explanation": (
            f"Review {len(mal_findings)} rule hits from {span_start} to {span_end}. "
            f"Observed tactics: {', '.join(tactics)}. "
            f"Associated indicators: {', '.join(sorted(all_users | all_hosts | all_ips | all_domains))}. "
            "These signals may represent independent activities. Common control is unverified."
        ),
        "alternative_explanations": [{"finding_id": f["id"], "text": f["benign_alternatives"]}
                                     for f in mal_findings if f.get("benign_alternatives")],
        "unverified_assumptions": ["Actor identity and authorization require independent evidence."],
        "recommended_actions": list(dict.fromkeys(f["recommended_action"] for f in mal_findings
                                                  if f["severity"] == "HIGH" and f.get("recommended_action")))[:5],
        "guilt_probability_assigned": False,
        "needs_human_review": True,
    }
    return primary_chain
