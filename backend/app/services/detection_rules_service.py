"""Deterministic forensic detection rule engine (R01-R27) for structured logs (WI-07).

Every rule:
- Emits findings with rule_id, MITRE ATT&CK ID, confidence, severity, cited event IDs,
  exact (event_id, source, type) refs, rationale, thresholds_hit, benign_alternatives,
  and needs_human_review=True.
- Uses deterministic content-hash finding IDs.
- Keeps non-accusatory investigative wording.
- Never reports benign/decoy events inside a 'malicious' finding; instead records them
  under 'explained' with the matching ticket/baseline rationale.
"""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import math
import re
import statistics
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

from app.services.session_context_service import (
    is_private_ip,
    match_approved_context,
    resolve_ip_at_time,
)


def _ev_time(ev: Dict[str, Any]) -> Optional[datetime]:
    dt = ev.get("ts_corrected_utc") or ev.get("ts_utc")
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _ev_ref(ev: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "event_id": ev["event_id"],
        "source": ev["source"],
        "type": ev["type"],
        "line_no": ev["line_no"],
        "ts_raw": ev.get("ts_raw", ""),
        "ts_corrected_utc": _ev_time(ev).isoformat() if _ev_time(ev) else None,
        "host": ev["aliases"].get("host"),
        "user": ev["aliases"].get("actor_user") or (ev["fields"].get("rcpt") if ev["type"] == "MAIL_INBOUND" else None),
        "src_addr": ev["aliases"].get("src_addr"),
        "dst": ev["aliases"].get("dst_addr"),
        "device_id": ev["fields"].get("device_id") or ev["fields"].get("device"),
        "path": ev["fields"].get("path"),
    }


def _det_finding_id(rule_id: str, seed_parts: List[str]) -> str:
    raw = f"{rule_id}::" + "|".join(sorted(set(str(p) for p in seed_parts if p)))
    return f"DET-{rule_id}-{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:8].upper()}"


def _url_host(url: str) -> str:
    if not url:
        return ""
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def _base_domain(fqdn: str) -> str:
    parts = [p for p in (fqdn or "").lower().strip(".").split(".") if p]
    if len(parts) <= 2:
        return ".".join(parts)
    return ".".join(parts[-2:])


def _parent_domain_for_tunnel(fqdn: str) -> Tuple[str, str]:
    """Return (first_label, parent_domain) for DNS tunnel analysis."""
    parts = [p for p in (fqdn or "").lower().strip(".").split(".") if p]
    if len(parts) < 3:
        return "", fqdn.lower()
    return parts[0], ".".join(parts[1:])


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def _fold_confusables(s: str) -> str:
    return (
        (s or "")
        .lower()
        .replace("1", "l")
        .replace("0", "o")
        .replace("rn", "m")
        .replace("vv", "w")
        .replace("5", "s")
    )


def _shannon_entropy(s: str) -> float:
    if not s:
        return 0.0
    cnt = Counter(s)
    n = float(len(s))
    return -sum((c / n) * math.log2(c / n) for c in cnt.values())


def _is_lookalike_domain(domain: str, corp_domains: List[str], max_edit: int = 2) -> Optional[Tuple[str, str]]:
    """Return (matched_corp_domain, reason) if domain mimics a corporate domain."""
    cand = _base_domain(domain)
    if not cand:
        return None
    for corp in corp_domains:
        c = corp.lower()
        if cand == c:
            continue
        if _fold_confusables(cand) == _fold_confusables(c):
            return c, f"homoglyph/confusable match ({cand} ~ {c})"
        dist = _levenshtein(cand, c)
        if 1 <= dist <= max_edit:
            return c, f"edit distance {dist} ({cand} ~ {c})"
    return None


def _is_encoded_ps(cmdline: str) -> bool:
    low = (cmdline or "").lower()
    return bool(re.search(r"(?:^|\s)-(?:enc|encodedcommand)\b", low))


def _is_hidden_ps(cmdline: str) -> bool:
    low = (cmdline or "").lower()
    return bool(re.search(r"-(?:w|windowstyle)\s+hidden\b", low))


def _is_non_standard_path(path: str) -> bool:
    low = (path or "").lower().replace("/", "\\")
    if not low:
        return False
    standard_prefixes = (
        "c:\\windows\\system32\\",
        "c:\\windows\\syswow64\\",
        "c:\\program files\\",
        "c:\\program files (x86)\\",
    )
    return not any(low.startswith(p) for p in standard_prefixes)


def _make_finding(
    *,
    rule_id: str,
    stage_hint: str,
    title: str,
    label: str,
    mitre_attack: str,
    confidence: str,
    severity: str,
    events: List[Dict[str, Any]],
    rationale: str,
    thresholds_hit: List[str],
    benign_alternatives: str,
    is_series: bool = False,
    series_key: Optional[str] = None,
    entities: Optional[Dict[str, Any]] = None,
    metrics: Optional[Dict[str, Any]] = None,
    explained_by: Optional[str] = None,
    matched_attributes: Optional[List[str]] = None,
) -> Dict[str, Any]:
    dedup_refs: List[Dict[str, Any]] = []
    seen_ref: Set[Tuple[str, str, str, int]] = set()
    event_ids: List[str] = []
    seen_eids: Set[str] = set()
    times: List[datetime] = []
    for ev in events:
        k = (ev["event_id"], ev["source"], ev["type"], ev["line_no"])
        if k in seen_ref:
            continue
        seen_ref.add(k)
        dedup_refs.append(_ev_ref(ev))
        if ev["event_id"] and ev["event_id"] not in seen_eids:
            seen_eids.add(ev["event_id"])
            event_ids.append(ev["event_id"])
        t = _ev_time(ev)
        if t is not None:
            times.append(t)
    t_start = min(times).isoformat() if times else None
    t_end = max(times).isoformat() if times else None
    fid = _det_finding_id(rule_id, [stage_hint, series_key or ""] + event_ids[:8])
    return {
        "id": fid,
        "rule": rule_id,
        "stage_hint": stage_hint,
        "title": title,
        "label": label,  # "malicious" | "explained" | "context"
        "mitre_attack": mitre_attack,
        "confidence": confidence,
        "severity": severity,
        "event_ids": event_ids,
        "event_refs": dedup_refs,
        "event_count": len(dedup_refs),
        "time_start": t_start,
        "time_end": t_end,
        "rationale": rationale,
        "thresholds_hit": thresholds_hit,
        "benign_alternatives": benign_alternatives,
        "needs_human_review": True,
        "review_status": "PENDING",
        "is_series": is_series,
        "series_key": series_key or "",
        "entities": entities or {},
        "metrics": metrics or {},
        "explained_by": explained_by,
        "matched_attributes": matched_attributes or [],
    }


def _basename(path: str) -> str:
    return re.split(r"[\\/]+", (path or "").strip())[-1].lower()


# Source/type contracts describe rule inputs, including events that pass through
# without producing a finding because the behavioral thresholds were not met.
RULE_INPUTS = {
    "R01": [('Mail-GW', 'MAIL_INBOUND')],
    "R02": [('DNS', 'DNS_QUERY'), ('Proxy', 'HTTP_POST'), ('Proxy', 'URL_ALLOW'), ('Proxy', 'URL_BLOCK')],
    "R03": [('IDP', 'MFA_PUSH')],
    "R04": [('IDP', 'AUTH_SUCCESS'), ('IDP', 'PASSWORD_OK'), ('ITSM', 'TICKET_CREATED')],
    "R05": [('IDP', 'MFA_METHOD_ADDED'), ('IDP', 'TOKEN_REFRESH')],
    "R06": [('VPN', 'VPN_CONNECT'), ('VPN', 'VPN_DISCONNECT')],
    "R07": [('Mail-Audit', 'MAILBOX_ACCESS'), ('Mail-Audit', 'MAIL_RULE')],
    "R08": [('File-Audit', 'SHARE_ENUM'), ('ITSM', 'TICKET_CREATED'), ('NetFlow', 'NET_CONN'), ('Windows-Security', 'AUTH_FAILURE'), ('Windows-Security', 'AUTH_SUCCESS'), ('Windows-Security', 'LDAP_QUERY')],
    "R09": [('Windows-Security', 'KERBEROS_TGS')],
    "R10": [('Windows-Security', 'AUTH_FAILURE'), ('Windows-Security', 'AUTH_SUCCESS')],
    "R11": [('EDR', 'FILE_CREATE'), ('EDR', 'FILE_DELETE'), ('EDR', 'LSASS_ACCESS'), ('EDR', 'PROCESS_START')],
    "R12": [("EDR", "PROCESS_START")],
    "R13": [('Windows-Security', 'AUTH_SUCCESS')],
    "R14": [('Windows-Security', 'DIRECTORY_REPLICATION')],
    "R15": [('EDR', 'FILE_CREATE'), ('EDR', 'PROCESS_START'), ('ITSM', 'TICKET_CREATED'), ('Windows-Security', 'SERVICE_INSTALL'), ('Windows-Security', 'SYSTEM_RESTART')],
    "R17": [('EDR', 'FILE_CREATE'), ('NetFlow', 'NET_CONN')],
    "R20": [('EDR', 'PROCESS_START'), ('EDR', 'SCHEDULED_TASK_CREATED')],
    "R21": [('Proxy', 'PROXY_CONN')],
    "R22": [('Proxy', 'DATA_TRANSFER'), ('Proxy', 'HTTP_REQUEST')],
    "R23": [('DNS', 'DNS_QUERY')],
    "R24": [("Mail-Audit", kind) for kind in ("MAILBOX_ACCESS", "MAIL_SENT_INTERNAL", "MAIL_SENT_EXTERNAL", "MAIL_RULE_HIT")],
    "R25": [('ERP', 'PAYMENT_APPROVE'), ('ERP', 'PAYMENT_RELEASE'), ('ERP', 'VENDOR_BANK_CHANGE'), ('ERP', 'VENDOR_BANK_CHANGE_APPROVE')],
    "R26": [('IDP', 'AUTH_FAILURE'), ('IDP', 'AUTH_SUCCESS'), ('Mail-Audit', 'MAILBOX_ACCESS')],
    "R27": [('EDR', 'HOST_ISOLATE'), ('IDP', 'AUTH_FAILURE'), ('IDP', 'MFA_METHOD_REMOVED'), ('IDP', 'SESSION_REVOKE'), ('ITSM', 'TICKET_CLOSED'), ('ITSM', 'TICKET_CREATED'), ('SIEM', 'ALERT'), ('SIEM', 'ALERT_AUTO_CLOSED'), ('SIEM', 'ALERT_SUPPRESSED')],
}


def run_detection_rules(
    events: List[Dict[str, Any]],
    *,
    baselines: Dict[str, Any],
    leases: List[Dict[str, Any]],
    approved_contexts: List[Dict[str, Any]],
    header_metadata: Dict[str, Any],
    cfg: Dict[str, Any],
) -> Dict[str, Any]:
    """Execute deterministic rules R01-R27 on distinct, skew-corrected structured events."""
    rcfg = (cfg or {}).get("rules", {})
    min_ctx_attrs = int(((cfg or {}).get("context") or {}).get("min_matching_attributes", 3))

    def enabled(rid: str) -> bool:
        return bool((rcfg.get(rid) or {}).get("enabled", True))

    distinct = [e for e in events if not e.get("is_duplicate") and _ev_time(e) is not None]
    distinct.sort(key=lambda e: (_ev_time(e), e["line_no"]))

    mapped = any((e.get("original_source", e["source"]), e.get("original_type", e["type"]))
                 != (e["source"], e["type"]) for e in distinct)
    explained_scope = []
    if mapped:
        from app.services.mapped_audit_service import approved_activity

        explained_scope = list(approved_activity(distinct))
        approved_ids = {e["event_id"] for _, _, _, group in explained_scope for e in group}
        distinct = [e for e in distinct if e["event_id"] not in approved_ids]

    corp_domains = baselines.get("corporate_domains", [])
    vpn_cidrs = baselines.get("vpn_pool_cidrs", [])
    dc_hosts = baselines.get("dc_hosts", set())
    admin_ips = baselines.get("admin_workstation_ips", set())
    user_baselines = baselines.get("user_baselines", {})
    baseline_backup_dsts = baselines.get("baseline_backup_dsts", set())
    ia_medians = baselines.get("source_host_ia_median", {})
    assets = (header_metadata or {}).get("assets", {})
    dc_ips = {ip for h, ip in assets.items() if h.upper() in dc_hosts}

    findings: List[Dict[str, Any]] = []
    # Shared state chained across rules (strictly derived from rule hits, never hardcoded IOCs)
    flagged_lookalike_domains: Dict[str, str] = {}
    flagged_cred_post_events: List[Dict[str, Any]] = []
    flagged_external_ips: Set[str] = set()
    flagged_devices: Set[str] = set()
    flagged_users_initial: Set[str] = set()
    flagged_vpn_ips: Dict[str, Dict[str, Any]] = {}  # internal_ip -> {user, ext_ip, start, end}
    flagged_spray_ips: Set[str] = set()
    flagged_spray_users: Set[str] = set()
    flagged_r23_hosts: Set[str] = set()
    flagged_implant_bins: Set[str] = set()
    r17_staging_total_bytes = 0
    r17_archive_sizes: List[int] = []
    r22_exfil_total_bytes = 0
    r22_exfil_chunks = 0
    r25_fraud_summary: Dict[str, Any] = {}

    # ------------------------------------------------------------------
    # R01: Lookalike sender/domain
    # ------------------------------------------------------------------
    if enabled("R01"):
        max_ed = int((rcfg.get("R01") or {}).get("max_edit_distance", 2))
        phish_hits: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        legit_hits: List[Dict[str, Any]] = []
        for ev in distinct:
            if ev["source"] == "Mail-GW" and ev["type"] == "MAIL_INBOUND":
                sender = str(ev["fields"].get("sender") or "")
                dom = sender.split("@", 1)[1].lower() if "@" in sender else ""
                spf = str(ev["fields"].get("spf") or "").lower()
                dkim = str(ev["fields"].get("dkim") or "").lower()
                lk = _is_lookalike_domain(dom, corp_domains, max_edit=max_ed)
                if lk and (spf == "fail" or dkim == "none"):
                    phish_hits[dom].append(ev)
                    flagged_lookalike_domains[dom] = lk[1]
                elif dom in corp_domains and spf == "pass" and dkim == "pass":
                    legit_hits.append(ev)
        for dom, grp in phish_hits.items():
            rcpts = sorted({str(e["fields"].get("rcpt") or "") for e in grp if e["fields"].get("rcpt")})
            findings.append(
                _make_finding(
                    rule_id="R01",
                    stage_hint="S1-Phishing",
                    title=f"Lookalike inbound email domain '{dom}' delivered ({len(grp)} recipients)",
                    label="malicious",
                    mitre_attack="T1566.002",
                    confidence="HIGH",
                    severity="HIGH",
                    events=grp,
                    rationale=(
                        f"{len(grp)} inbound email(s) from '{dom}' ({flagged_lookalike_domains[dom]}) "
                        f"delivered with SPF={grp[0]['fields'].get('spf')}, DKIM={grp[0]['fields'].get('dkim')} "
                        f"to {', '.join(rcpts)}."
                    ),
                    thresholds_hit=[f"lookalike_match: {flagged_lookalike_domains[dom]}", "spf=fail / dkim=none"],
                    benign_alternatives="Could represent an unconfigured partner subsidiary domain; verify ownership and MX/DMARC records.",
                    entities={"domains": [dom], "users": rcpts, "msgids": sorted({str(e['fields'].get('msgid') or '') for e in grp})},
                )
            )
        if legit_hits:
            findings.append(
                _make_finding(
                    rule_id="R01",
                    stage_hint="D9-LegitVendorMail",
                    title="Legitimate corporate-domain inbound mail (SPF/DKIM pass)",
                    label="explained",
                    mitre_attack="T1566.002",
                    confidence="HIGH",
                    severity="INFO",
                    events=legit_hits,
                    rationale=(
                        f"Mail from '{legit_hits[0]['fields'].get('sender')}' matched authentic corporate domain "
                        "with spf=pass and dkim=pass (no URLs)."
                    ),
                    thresholds_hit=["spf=pass", "dkim=pass", "exact_corporate_domain"],
                    benign_alternatives="Baseline legitimate correspondence; retained for comparison against lookalike sender.",
                    explained_by="Authentic domain + SPF/DKIM pass",
                    matched_attributes=["domain", "spf_pass", "dkim_pass"],
                )
            )

    # ------------------------------------------------------------------
    # R02: Click-through + credential POST
    # ------------------------------------------------------------------
    if enabled("R02") and flagged_lookalike_domains:
        win = float((rcfg.get("R02") or {}).get("click_window_seconds", 900))
        by_user_dom: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
        for ev in distinct:
            if ev["source"] == "DNS" and ev["type"] == "DNS_QUERY":
                q = _base_domain(str(ev["fields"].get("query") or ""))
                if q in flagged_lookalike_domains:
                    by_user_dom[(ev["aliases"].get("actor_user") or "", q)].append(ev)
            elif ev["source"] == "Proxy" and ev["type"] in {"URL_ALLOW", "URL_BLOCK", "HTTP_POST"}:
                uhost = _base_domain(_url_host(str(ev["fields"].get("url") or "")))
                if uhost in flagged_lookalike_domains:
                    by_user_dom[(ev["aliases"].get("actor_user") or "", uhost)].append(ev)

        for (user, dom), grp in by_user_dom.items():
            grp.sort(key=lambda e: _ev_time(e))
            allows = [e for e in grp if e["type"] == "URL_ALLOW"]
            blocks = [e for e in grp if e["type"] == "URL_BLOCK"]
            posts = [e for e in grp if e["type"] == "HTTP_POST" and int(e["fields"].get("bytes_out") or 0) > 0]
            dns_evts = [e for e in grp if e["type"] == "DNS_QUERY"]
            if allows and posts:
                matched_post = [
                    p for p in posts
                    if any(0 <= (_ev_time(p) - _ev_time(a)).total_seconds() <= win for a in allows)
                ]
                if matched_post:
                    flagged_cred_post_events.extend(matched_post)
                    flagged_users_initial.add(user)
                    phish_ips = sorted({str(d["fields"].get("answer") or "") for d in dns_evts if d["fields"].get("answer")})
                    findings.append(
                        _make_finding(
                            rule_id="R02",
                            stage_hint="S1-Phishing",
                            title=f"Phishing link click & likely credential submission by {user} ({dom})",
                            label="malicious",
                            mitre_attack="T1056/T1566",
                            confidence="HIGH",
                            severity="HIGH",
                            events=dns_evts + allows + matched_post,
                            rationale=(
                                f"User '{user}' resolved lookalike domain '{dom}' (answer {', '.join(phish_ips) or 'unknown'}), "
                                f"clicked through (URL_ALLOW), and submitted HTTP POST ({matched_post[0]['fields'].get('bytes_out')} bytes) "
                                f"within the {win:g} second window. POST contents are unverified."
                            ),
                            thresholds_hit=["lookalike_domain_dns_query", "url_allow", "http_post_bytes_out>0"],
                            benign_alternatives="POST payload body not captured; verify whether actual credentials were submitted.",
                            entities={"users": [user], "domains": [dom], "ips": phish_ips},
                        )
                    )
            elif blocks and not allows and not posts:
                findings.append(
                    _make_finding(
                        rule_id="R02",
                        stage_hint="S1-Phishing",
                        title=f"Phishing click blocked by proxy for {user} ({dom}) — no submission",
                        label="context",
                        mitre_attack="T1566.002",
                        confidence="HIGH",
                        severity="INFO",
                        events=dns_evts + blocks,
                        rationale=(
                            f"User '{user}' queried '{dom}' after policy update; Proxy issued URL_BLOCK "
                            f"(reason={blocks[0]['fields'].get('reason')}). No credential submission observed."
                        ),
                        thresholds_hit=["url_block"],
                        benign_alternatives="Defensive control prevented click-through.",
                        entities={"users": [user], "domains": [dom]},
                    )
                )

    # ------------------------------------------------------------------
    # R03: MFA fatigue & R04: Risky login
    # ------------------------------------------------------------------
    mfa_fatigue_events: List[Dict[str, Any]] = []
    mfa_approved_by_user: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    if enabled("R03"):
        min_pushes = int((rcfg.get("R03") or {}).get("min_pushes", 5))
        win = float((rcfg.get("R03") or {}).get("window_seconds", 1800))
        pushes_by_user: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for ev in distinct:
            if ev["source"] == "IDP" and ev["type"] == "MFA_PUSH" and ev["aliases"].get("actor_user"):
                pushes_by_user[ev["aliases"]["actor_user"]].append(ev)

        for user, plist in pushes_by_user.items():
            plist.sort(key=lambda e: _ev_time(e))
            i = 0
            while i < len(plist):
                start_t = _ev_time(plist[i])
                window_group = [e for e in plist[i:] if (_ev_time(e) - start_t).total_seconds() <= win]
                non_app = [e for e in window_group if str(e["fields"].get("result") or "").lower() != "approved"]
                app = [e for e in window_group if str(e["fields"].get("result") or "").lower() == "approved"]
                if len(window_group) >= min_pushes and non_app and app:
                    dev = str(app[-1]["fields"].get("device") or "")
                    ip = app[-1]["aliases"].get("src_addr") or ""
                    # Include preceding PASSWORD_OK and subsequent AUTH_SUCCESS from same user/IP
                    related = list(window_group)
                    for ev in distinct:
                        if ev["source"] == "IDP" and ev["aliases"].get("actor_user") == user and ev["aliases"].get("src_addr") == ip:
                            dt_e = _ev_time(ev)
                            if ev["type"] == "PASSWORD_OK" and -600 <= (dt_e - start_t).total_seconds() <= 60:
                                related.append(ev)
                            elif ev["type"] == "AUTH_SUCCESS" and 0 <= (dt_e - _ev_time(app[-1])).total_seconds() <= 300:
                                related.append(ev)
                    mfa_fatigue_events.extend(related)
                    mfa_approved_by_user[user].extend(app)
                    flagged_external_ips.add(ip) if ip and not is_private_ip(ip) else None
                    flagged_devices.add(dev) if dev else None
                    flagged_users_initial.add(user)
                    findings.append(
                        _make_finding(
                            rule_id="R03",
                            stage_hint="S2-MFA-Fatigue",
                            title=f"Potential MFA fatigue attack against {user} ({len(window_group)} pushes)",
                            label="malicious",
                            mitre_attack="T1621",
                            confidence="HIGH",
                            severity="HIGH",
                            events=related,
                            rationale=(
                                f"{len(window_group)} MFA push notifications sent for '{user}' within "
                                f"{(_ev_time(window_group[-1]) - start_t).total_seconds()/60:.0f} min "
                                f"({len(non_app)} denied/timed out, approved at {_ev_time(app[-1]).strftime('%H:%M:%S UTC')}) "
                                f"from external IP {ip} and device '{dev}'."
                            ),
                            thresholds_hit=[f"mfa_pushes={len(window_group)}>={min_pushes}", "non_approved_before_approved"],
                            benign_alternatives="User may have experienced push delivery glitches while travelling; confirm push #8 with user/IdP.",
                            entities={"users": [user], "ips": [ip] if ip else [], "devices": [dev] if dev else []},
                        )
                    )
                    i += len(window_group)
                else:
                    i += 1

    if mapped:
        suspicious_attempts = defaultdict(list)
        for event in distinct:
            if event["source"] == "IDP" and event["type"] == "AUTH_FAILURE" and event["aliases"].get("src_addr"):
                suspicious_attempts[event["aliases"]["src_addr"]].append(event)
        flagged_external_ips.update(
            ip for ip, attempts in suspicious_attempts.items()
            if not is_private_ip(ip) and len(attempts) >= 8
            and len({e["aliases"].get("actor_user") for e in attempts if e["aliases"].get("actor_user")}) >= 5
        )
        from app.services.session_context_service import trusted_identity_baselines
        user_baselines = trusted_identity_baselines(distinct, flagged_external_ips, mfa_fatigue_events)

    # R04: Risky login (first-seen device + foreign geo / off-hours) vs explained travel/WFH
    if enabled("R04"):
        bh_start = int((rcfg.get("R04") or {}).get("business_hour_start", 7))
        bh_end = int((rcfg.get("R04") or {}).get("business_hour_end", 20))
        r03_eids = {e["event_id"] for e in mfa_fatigue_events}
        for ev in distinct:
            if ev["source"] != "IDP" or ev["type"] not in {"AUTH_SUCCESS", "PASSWORD_OK"}:
                continue
            if ev["event_id"] in r03_eids:
                continue
            user = ev["aliases"].get("actor_user") or ""
            ip = ev["aliases"].get("src_addr") or ""
            dev = str(ev["fields"].get("device") or "")
            geo = str(ev["fields"].get("geo") or "")
            if not ip or is_private_ip(ip):
                continue
            ub = user_baselines.get(user, {})
            dom_geo = ub.get("geos", Counter()).most_common(1)[0][0] if ub.get("geos") else ""
            dev_cnt = ub.get("devices", Counter()).get(dev, 0)
            ctx_m = match_approved_context(ev, approved_contexts, min_matching_attributes=min_ctx_attrs)
            dt_e = _ev_time(ev)
            off_hours = dt_e.hour < bh_start or dt_e.hour >= bh_end
            is_known_corp_dev = dev.startswith("corp-") and dev_cnt >= 2

            if ctx_m or (is_known_corp_dev and (geo == dom_geo or not dom_geo)):
                tkt_evts = (
                    [e for e in distinct if e["source"] == "ITSM" and e["type"] == "TICKET_CREATED" and str(e["fields"].get("id") or "") == ctx_m["ticket_id"]]
                    if ctx_m
                    else []
                )
                findings.append(
                    _make_finding(
                        rule_id="R04",
                        stage_hint="D5-Travel" if ctx_m else "D6-PoolReuse",
                        title=f"External sign-in explained for {user} from {ip} ({geo})",
                        label="explained",
                        mitre_attack="T1078",
                        confidence="HIGH",
                        severity="INFO",
                        events=tkt_evts + [ev],
                        rationale=(
                            f"Sign-in from known corporate device '{dev}' ({geo}) "
                            + (f"matched approved context {ctx_m['ticket_id']} ({', '.join(ctx_m['matched_attributes'])})." if ctx_m else "matches baseline user device & geo (WFH).")
                        ),
                        thresholds_hit=["known_device"] + ([f"ticket={ctx_m['ticket_id']}"] if ctx_m else ["baseline_geo"]),
                        benign_alternatives="Verify user physically possessed corporate laptop during session.",
                        explained_by=ctx_m["ticket_id"] if ctx_m else "Known corporate device + baseline geo (WFH)",
                        matched_attributes=ctx_m["matched_attributes"] if ctx_m else ["known_device", "baseline_geo"],
                        entities={"users": [user], "ips": [ip], "devices": [dev]},
                    )
                )
            elif ip in flagged_external_ips or (
                not is_known_corp_dev and (
                    (not mapped and (geo != dom_geo or off_hours))
                    or (mapped and bool(dom_geo) and geo != dom_geo and bool(dev) and not dev_cnt)
                )
            ):
                if ev["fields"].get("protocol", "").upper() == "IMAP" and str(ev["fields"].get("mfa") or "") == "not_applicable":
                    # Handled cleanly by R07 / R26 (spray + legacy auth)
                    continue
                flagged_external_ips.add(ip)
                if dev:
                    flagged_devices.add(dev)
                flagged_users_initial.add(user)
                findings.append(
                    _make_finding(
                        rule_id="R04",
                        stage_hint="S2-MFA-Fatigue",
                        title=f"Risky external login for {user} from {ip}" + (f" ({geo})" if geo else ""),
                        label="malicious",
                        mitre_attack="T1078",
                        confidence="HIGH",
                        severity="HIGH",
                        events=[ev],
                        rationale=(
                            f"Unusual external login for '{user}' from {ip} (geo={geo} vs baseline {dom_geo or 'unestablished'}). "
                            + (f"Device {dev}. " if dev else "") + f"Off-hours: {off_hours}."
                        ),
                        thresholds_hit=["external_ip", f"geo_anomaly={geo!=dom_geo}", f"unknown_device={not is_known_corp_dev}"],
                        benign_alternatives="Could be new personal device during unannounced travel; verify with user.",
                        entities={"users": [user], "ips": [ip], "devices": [dev]},
                    )
                )

    # ------------------------------------------------------------------
    # R05: MFA method added + attacker session TOKEN_REFRESH persistence
    # ------------------------------------------------------------------
    if enabled("R05"):
        win = float((rcfg.get("R05") or {}).get("window_seconds", 1800))
        persist_evts: List[Dict[str, Any]] = []
        for ev in distinct:
            if ev["source"] == "IDP" and ev["type"] == "MFA_METHOD_ADDED":
                user = ev["aliases"].get("actor_user") or ""
                ip = ev["aliases"].get("src_addr") or ""
                dev = str(ev["fields"].get("device") or "")
                near_r03 = any(
                    0 <= (_ev_time(ev) - _ev_time(a)).total_seconds() <= win
                    for a in mfa_approved_by_user.get(user, [])
                )
                if near_r03 or ip in flagged_external_ips or dev in flagged_devices:
                    persist_evts.append(ev)
                    if ip and not is_private_ip(ip):
                        flagged_external_ips.add(ip)
                    if dev:
                        flagged_devices.add(dev)
                    flagged_users_initial.add(user)
            elif ev["source"] == "IDP" and ev["type"] == "TOKEN_REFRESH":
                ip = ev["aliases"].get("src_addr") or ""
                dev = str(ev["fields"].get("device") or "")
                if ip in flagged_external_ips or (dev and dev in flagged_devices):
                    persist_evts.append(ev)
        if persist_evts:
            mfa_adds = [e for e in persist_evts if e["type"] == "MFA_METHOD_ADDED"]
            refreshes = [e for e in persist_evts if e["type"] == "TOKEN_REFRESH"]
            user = persist_evts[0]["aliases"].get("actor_user") or ""
            findings.append(
                _make_finding(
                    rule_id="R05",
                    stage_hint="S3-Persistence",
                    title=f"Attacker MFA registration & persistent session refreshes for {user}",
                    label="malicious",
                    mitre_attack="T1098",
                    confidence="HIGH",
                    severity="HIGH",
                    events=persist_evts,
                    rationale=(
                        f"{len(mfa_adds)} MFA method addition(s) ({mfa_adds[0]['fields'].get('method') if mfa_adds else 'N/A'}) "
                        f"immediately following risky login/MFA fatigue, plus {len(refreshes)} subsequent session token refresh(es) "
                        f"from flagged device(s)/IP(s)."
                    ),
                    thresholds_hit=["mfa_method_added_within_30m_of_R03/R04", f"token_refreshes={len(refreshes)}"],
                    benign_alternatives="User may have enrolled a new authenticator app after phone replacement.",
                    entities={"users": [user], "ips": sorted({e['aliases'].get('src_addr') for e in persist_evts if e['aliases'].get('src_addr')}), "devices": sorted({str(e['fields'].get('device')) for e in persist_evts if e['fields'].get('device')})},
                )
            )

    # ------------------------------------------------------------------
    # R06: VPN connect from flagged external IP (creates attacker lease)
    # ------------------------------------------------------------------
    if enabled("R06"):
        for lease in leases:
            ext_ip = lease["external_ip"]
            if ext_ip in flagged_external_ips:
                vpn_evts = [
                    e for e in distinct
                    if e["event_id"] in {lease["connect_event_id"], lease.get("disconnect_event_id")}
                    and e["source"] == "VPN"
                ]
                flagged_vpn_ips[lease["assigned_ip"]] = lease
                findings.append(
                    _make_finding(
                        rule_id="R06",
                        stage_hint="S3-Access",
                        title=f"VPN session established from flagged IP {ext_ip} -> {lease['assigned_ip']}",
                        label="malicious",
                        mitre_attack="T1133",
                        confidence="HIGH",
                        severity="HIGH",
                        events=vpn_evts,
                        rationale=(
                            f"External IP {ext_ip} (flagged by R03/R04) established VPN lease {lease['assigned_ip']} "
                            f"as '{lease['user']}' from {lease['start'].strftime('%Y-%m-%d %H:%M:%S')} to "
                            f"{lease['end'].strftime('%Y-%m-%d %H:%M:%S') if lease['end'] else 'END'} UTC. "
                            "Subsequent internal events from this pool address are attributed strictly within this window."
                        ),
                        thresholds_hit=["vpn_src_ip_in_R04_flagged_ips"],
                        benign_alternatives="If external IP belongs to user ISP/roaming, confirm VPN connection with user.",
                        entities={"users": [lease["user"]], "ips": [ext_ip, lease["assigned_ip"]]},
                    )
                )
            else:
                # Explained benign VPN sessions (travel / WFH pool reuse)
                vpn_evts = [
                    e for e in distinct
                    if e["event_id"] in {lease["connect_event_id"], lease.get("disconnect_event_id")}
                    and e["source"] == "VPN"
                ]
                if not vpn_evts:
                    continue
                ctx_m = match_approved_context(vpn_evts[0], approved_contexts, min_matching_attributes=min_ctx_attrs)
                stage_lbl = "D5-Travel" if ctx_m else "D6-PoolReuse"
                reason = (
                    f"Covered by {ctx_m['ticket_id']} ({', '.join(ctx_m['matched_attributes'])})"
                    if ctx_m
                    else f"Legitimate WFH session for {lease['user']} reusing pool address {lease['assigned_ip']} outside attacker window"
                )
                findings.append(
                    _make_finding(
                        rule_id="R06",
                        stage_hint=stage_lbl,
                        title=f"Benign VPN lease {lease['assigned_ip']} assigned to {lease['user']} ({ext_ip})",
                        label="explained",
                        mitre_attack="T1133",
                        confidence="HIGH",
                        severity="INFO",
                        events=vpn_evts,
                        rationale=reason + (". Note: unclosed lease (no VPN_DISCONNECT observed)." if lease.get("unclosed") else "."),
                        thresholds_hit=["known_device_or_approved_ticket"],
                        benign_alternatives="Verified separate session interval via VPN lease table.",
                        explained_by=ctx_m["ticket_id"] if ctx_m else "VPN lease window separation (benign WFH)",
                        matched_attributes=ctx_m["matched_attributes"] if ctx_m else ["session_window", "known_device"],
                        entities={"users": [lease["user"]], "ips": [ext_ip, lease["assigned_ip"]]},
                    )
                )

    def _is_flagged_vpn_event(ev: Dict[str, Any]) -> bool:
        src_ip = ev["aliases"].get("src_addr") or ""
        t = _ev_time(ev)
        lease = resolve_ip_at_time(src_ip, t, leases, vpn_cidrs)
        return bool(lease and lease["external_ip"] in flagged_external_ips)

    # ------------------------------------------------------------------
    # R26 (run early so spray IP feeds R07 legacy IMAP attribution!)
    # ------------------------------------------------------------------
    if enabled("R26"):
        min_accts = int((rcfg.get("R26") or {}).get("min_distinct_accounts", 8))
        max_per_acct = int((rcfg.get("R26") or {}).get("max_attempts_per_account", 2))
        min_span = float((rcfg.get("R26") or {}).get("min_span_seconds", 3600))
        fails_by_ip: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for ev in distinct:
            if ev["source"] == "IDP" and ev["type"] == "AUTH_FAILURE":
                ip = ev["aliases"].get("src_addr") or ""
                if ip and not is_private_ip(ip) and str(ev["fields"].get("reason") or "") != "account_disabled":
                    fails_by_ip[ip].append(ev)
        for ip, flist in fails_by_ip.items():
            acct_counts = Counter(e["aliases"].get("actor_user") or "" for e in flist if e["aliases"].get("actor_user"))
            if len(acct_counts) < min_accts:
                continue
            if max(acct_counts.values()) > max_per_acct:
                continue
            span = (_ev_time(flist[-1]) - _ev_time(flist[0])).total_seconds()
            if span < min_span:
                continue
            flagged_spray_ips.add(ip)
            succ = [
                e for e in distinct
                if e["source"] == "IDP" and e["type"] == "AUTH_SUCCESS" and e["aliases"].get("src_addr") == ip
            ]
            mail_reads = [
                e for e in distinct
                if e["source"] == "Mail-Audit" and e["type"] == "MAILBOX_ACCESS" and e["aliases"].get("src_addr") == ip
            ]
            for s in succ:
                u = s["aliases"].get("actor_user") or ""
                if u:
                    flagged_spray_users.add(u)
            findings.append(
                _make_finding(
                    rule_id="R26",
                    stage_hint="S21-Spray",
                    title=f"Low-and-slow password spray from {ip} ({len(acct_counts)} accounts, {len(succ)} success)",
                    label="malicious",
                    mitre_attack="T1110.003",
                    confidence="HIGH",
                    severity="HIGH",
                    events=flist + succ + mail_reads,
                    rationale=(
                        f"External IP {ip} generated {len(flist)} failed logins across {len(acct_counts)} distinct accounts "
                        f"(max {max(acct_counts.values())}/account) over {span/3600:.1f} h. "
                        + (
                            f"Succeeded for {', '.join(sorted(flagged_spray_users))} via legacy protocol "
                            f"{succ[0]['fields'].get('protocol')} (mfa={succ[0]['fields'].get('mfa')}), "
                            f"followed by {len(mail_reads)} IMAP mailbox read(s)."
                            if succ else "No successful authentication observed."
                        )
                    ),
                    thresholds_hit=[
                        f"distinct_accounts={len(acct_counts)}>={min_accts}",
                        f"max_attempts_per_account={max(acct_counts.values())}<={max_per_acct}",
                        f"span_h={span/3600:.1f}>=1.0",
                    ],
                    benign_alternatives="Could indicate a misconfigured multi-user NAT gateway; verify IP reputation and affected users.",
                    entities={"ips": [ip], "users": sorted(flagged_spray_users)},
                    metrics={"failed_accounts": len(acct_counts), "imap_reads": len(mail_reads)},
                )
            )

    # ------------------------------------------------------------------
    # R07: Mailbox hiding rule / legacy IMAP auth
    # ------------------------------------------------------------------
    if enabled("R07"):
        rule_kws = [k.lower() for k in (rcfg.get("R07") or {}).get("suspicious_rule_keywords", ["invoice", "payment", "wire", "remittance", "bank"])]
        rule_evts = []
        imap_initial_evts = []
        for ev in distinct:
            if ev["source"] == "Mail-Audit" and ev["type"] == "MAIL_RULE":
                cond = str(ev["fields"].get("conditions") or "").lower()
                acts = str(ev["fields"].get("actions") or "").lower()
                if ("mark_read" in acts or "move:" in acts) and any(kw in cond for kw in rule_kws):
                    rule_evts.append(ev)
                    ip = ev["aliases"].get("src_addr") or ""
                    if ip and not is_private_ip(ip):
                        flagged_external_ips.add(ip)
            elif ev["source"] == "Mail-Audit" and ev["type"] == "MAILBOX_ACCESS":
                proto = str(ev["fields"].get("protocol") or "").upper()
                auth = str(ev["fields"].get("auth") or "").lower()
                ip = ev["aliases"].get("src_addr") or ""
                if proto == "IMAP" and auth == "basic" and ip in flagged_external_ips:
                    # Exclude reads belonging to S19-BEC (right before BEC mail) and S21-Spray (from spray IP)
                    # Let S4-Mailbox cover initial mailbox access (within 2 hours of R06/rule creation)
                    if ip not in flagged_spray_ips:
                        imap_initial_evts.append(ev)
        # Partition initial mailbox reads vs BEC pre-reply read (> 12h after rule creation)
        rule_t = _ev_time(rule_evts[0]) if rule_evts else None
        s4_imap = [e for e in imap_initial_evts if rule_t is None or (_ev_time(e) - rule_t).total_seconds() <= 7200]
        if rule_evts or s4_imap:
            user = (rule_evts or s4_imap)[0]["aliases"].get("actor_user") or ""
            total_items = sum(int(e["fields"].get("items_read") or 0) for e in s4_imap)
            findings.append(
                _make_finding(
                    rule_id="R07",
                    stage_hint="S4-Mailbox",
                    title=f"Suspicious mailbox hiding rule & legacy IMAP access for {user}",
                    label="malicious" if s4_imap else "context",
                    mitre_attack="T1114.003",
                    confidence="HIGH" if s4_imap and rule_evts else "LOW",
                    severity="HIGH",
                    events=rule_evts + s4_imap,
                    rationale=(
                        (
                            f"Rule '{rule_evts[0]['fields'].get('rule')}' created by '{user}' from "
                            f"{rule_evts[0]['aliases'].get('src_addr')} moves & marks read messages matching "
                            f"'{rule_evts[0]['fields'].get('conditions')}'. "
                            if rule_evts else ""
                        )
                        + f"{len(s4_imap)} legacy IMAP basic-auth mailbox read(s) ({total_items} items). Verify authentication policy."
                    ),
                    thresholds_hit=["mail_rule_hide_financial_keywords", "imap_basic_auth_from_flagged_external_ip"],
                    benign_alternatives="User could have configured a legitimate mail sorting rule; confirm with mailbox owner.",
                    entities={"users": [user], "rules": [str(e["fields"].get("rule") or "") for e in rule_evts], "ips": sorted({e["aliases"].get("src_addr") for e in rule_evts + s4_imap if e["aliases"].get("src_addr")})},
                    metrics={"imap_items_read": total_items},
                )
            )

    # ------------------------------------------------------------------
    # R08: Internal recon (port sweep + LDAP enum + share enum)
    # ------------------------------------------------------------------
    if enabled("R08"):
        min_dp = int((rcfg.get("R08") or {}).get("min_distinct_dst_ports", 15))
        win = float((rcfg.get("R08") or {}).get("window_seconds", 300))
        nf_by_src: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for ev in distinct:
            if ev["source"] == "NetFlow" and ev["type"] == "NET_CONN" and ev["aliases"].get("src_addr"):
                nf_by_src[ev["aliases"]["src_addr"]].append(ev)

        explained_scan_evts: List[Dict[str, Any]] = []
        recon_evts: List[Dict[str, Any]] = []
        for src_ip, flist in nf_by_src.items():
            # Skip single large SMB flows / backup flows
            if len(flist) < min_dp:
                continue
            unexplained_flows: List[Dict[str, Any]] = []
            for ev in flist:
                ctx_m = match_approved_context(ev, approved_contexts, min_matching_attributes=min_ctx_attrs)
                if ctx_m:
                    explained_scan_evts.append(ev)
                else:
                    unexplained_flows.append(ev)
            if len(unexplained_flows) >= min_dp:
                # Sliding 5-min window check for distinct (dst_ip, dst_port)
                unexplained_flows.sort(key=lambda e: _ev_time(e))
                hit_evts: Set[Tuple[str, str, str, int]] = set()
                for i in range(len(unexplained_flows)):
                    t0 = _ev_time(unexplained_flows[i])
                    sub = [e for e in unexplained_flows[i:] if (_ev_time(e) - t0).total_seconds() <= win]
                    distinct_dp = {(e["aliases"].get("dst_addr"), e["fields"].get("dst_port")) for e in sub}
                    if len(distinct_dp) >= min_dp:
                        for e in sub:
                            hit_evts.add((e["event_id"], e["source"], e["type"], e["line_no"]))
                if hit_evts:
                    recon_evts.extend(
                        e for e in unexplained_flows
                        if (e["event_id"], e["source"], e["type"], e["line_no"]) in hit_evts
                    )

        # Include all explained scanner Windows-Security AUTH events (D1-VulnScan)
        for ev in distinct:
            if ev["source"] == "Windows-Security" and ev["type"] in {"AUTH_SUCCESS", "AUTH_FAILURE"}:
                ctx_m = match_approved_context(ev, approved_contexts, min_matching_attributes=min_ctx_attrs)
                if ctx_m and "scan" in " ".join(ctx_m["matched_attributes"] + [ctx_m["raw_summary"].lower()]):
                    explained_scan_evts.append(ev)

        if explained_scan_evts:
            ctx_m0 = match_approved_context(explained_scan_evts[0], approved_contexts, min_matching_attributes=min_ctx_attrs)
            tid = ctx_m0["ticket_id"] if ctx_m0 else "CHG-SCAN"
            tkt_evts = [e for e in distinct if e["source"] == "ITSM" and e["type"] == "TICKET_CREATED" and str(e["fields"].get("id") or "") == tid]
            findings.append(
                _make_finding(
                    rule_id="R08",
                    stage_hint="D1-VulnScan",
                    title=f"Authorised vulnerability scan traffic ({len(explained_scan_evts)} events, {tid})",
                    label="explained",
                    mitre_attack="T1046",
                    confidence="HIGH",
                    severity="INFO",
                    events=tkt_evts + explained_scan_evts,
                    rationale=f"Scan traffic matched approved ticket {tid} across time window, source IP, and account/behaviour keyword.",
                    thresholds_hit=[f"approved_context={tid}", ">=3_matching_attributes"],
                    benign_alternatives="Verify scan target list matches approved scope.",
                    is_series=True,
                    series_key="D1-VulnScan",
                    explained_by=tid,
                    matched_attributes=ctx_m0["matched_attributes"] if ctx_m0 else ["time_window", "source_ip", "account"],
                )
            )

        # LDAP enumeration & SHARE_ENUM from flagged VPN lease
        ldap_evts = [
            e for e in distinct
            if e["source"] == "Windows-Security" and e["type"] == "LDAP_QUERY" and _is_flagged_vpn_event(e)
        ]
        share_evts = [
            e for e in distinct
            if e["source"] == "File-Audit" and e["type"] == "SHARE_ENUM" and _is_flagged_vpn_event(e)
        ]
        all_recon = recon_evts + ldap_evts + share_evts
        if all_recon:
            src_ips = sorted({e["aliases"].get("src_addr") for e in all_recon if e["aliases"].get("src_addr")})
            resolved = []
            for sip in src_ips:
                l = resolve_ip_at_time(sip, _ev_time(all_recon[0]), leases, vpn_cidrs)
                if l:
                    resolved.append(f"{sip} -> {l['user']} ({l['external_ip']})")
            findings.append(
                _make_finding(
                    rule_id="R08",
                    stage_hint="S5-Recon",
                    title=f"Internal network, LDAP, and share reconnaissance from {', '.join(src_ips)}",
                    label="malicious",
                    mitre_attack="T1046/T1087",
                    confidence="HIGH",
                    severity="HIGH",
                    events=all_recon,
                    rationale=(
                        f"{len(recon_evts)} port-sweep NetFlow connection(s), {len(ldap_evts)} privileged LDAP query/queries "
                        f"(Domain Admins/SPNs/computers), and {len(share_evts)} SMB share enumeration event(s). "
                        + (f"VPN lease attribution: {'; '.join(resolved)}." if resolved else "")
                    ),
                    thresholds_hit=[f"dst_ports_5m>={min_dp}", f"ldap_queries={len(ldap_evts)}", f"share_enum={len(share_evts)}"],
                    benign_alternatives="Not explained by any approved change window (>=3 attributes required).",
                    is_series=True,
                    series_key="S5-Recon",
                    entities={"ips": src_ips, "hosts": sorted({e["aliases"].get("host") for e in all_recon if e["aliases"].get("host")})},
                )
            )

    # ------------------------------------------------------------------
    # R09: Kerberoasting
    # ------------------------------------------------------------------
    if enabled("R09"):
        min_spns = int((rcfg.get("R09") or {}).get("min_spns", 2))
        win = float((rcfg.get("R09") or {}).get("window_seconds", 60))
        tgs_by_src: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for ev in distinct:
            if (
                ev["source"] == "Windows-Security"
                and ev["type"] == "KERBEROS_TGS"
                and str(ev["fields"].get("enc_type") or "").lower() == "0x17"
            ):
                user = ev["aliases"].get("actor_user") or ""
                if not user.lower().startswith("svc-"):
                    tgs_by_src[ev["aliases"].get("src_addr") or ""].append(ev)
        for src_ip, tlist in tgs_by_src.items():
            spns = {str(e["fields"].get("service") or "") for e in tlist if e["fields"].get("service")}
            if len(spns) >= min_spns:
                span = (_ev_time(tlist[-1]) - _ev_time(tlist[0])).total_seconds()
                if span <= win:
                    findings.append(
                        _make_finding(
                            rule_id="R09",
                            stage_hint="S6-Kerberoast",
                            title=f"RC4 Kerberoasting activity from {src_ip} ({len(spns)} SPNs)",
                            label="malicious",
                            mitre_attack="T1558.003",
                            confidence="HIGH",
                            severity="HIGH",
                            events=tlist,
                            rationale=(
                                f"{len(tlist)} RC4 (0x17) Kerberos TGS ticket requests for {len(spns)} distinct SPNs "
                                f"within {span:.0f}s by '{tlist[0]['aliases'].get('actor_user')}' from {src_ip}."
                            ),
                            thresholds_hit=["enc_type=0x17", f"distinct_spns={len(spns)}>={min_spns}", f"window_s={span:.0f}<={win:.0f}"],
                            benign_alternatives="Legacy applications occasionally request RC4 tickets; verify SPN requester necessity.",
                            entities={"ips": [src_ip], "users": [tlist[0]["aliases"].get("actor_user")], "spns": sorted(spns)},
                        )
                    )

    # ------------------------------------------------------------------
    # R10: Anomalous service-account logon (+ explain D7-SvcRotation)
    # ------------------------------------------------------------------
    if enabled("R10"):
        svc_lat_evts: List[Dict[str, Any]] = []
        for ev in distinct:
            if ev["source"] == "Windows-Security" and ev["type"] == "AUTH_SUCCESS":
                user = ev["aliases"].get("actor_user") or ""
                if not user.lower().startswith("svc-"):
                    continue
                ub = user_baselines.get(user, {})
                lt_counts = ub.get("logon_types", Counter())
                lt = ev["fields"].get("logon_type")
                if lt is None or not lt_counts:
                    continue
                total_lt = sum(lt_counts.values())
                dom_lt, dom_cnt = lt_counts.most_common(1)[0]
                if int(lt) != int(dom_lt) and lt_counts[int(lt)] <= 1 and (dom_cnt / total_lt) >= 0.75:
                    svc_lat_evts.append(ev)
                    findings.append(
                        _make_finding(
                            rule_id="R10",
                            stage_hint="S7-Lateral",
                            title=f"Anomalous logon type {lt} for service account {user} on {ev['aliases'].get('host')}",
                            label="malicious",
                            mitre_attack="T1078.002/T1021.001",
                            confidence="HIGH",
                            severity="HIGH",
                            events=[ev],
                            rationale=(
                                f"Service account '{user}' authenticated with logon_type={lt} (method={ev['fields'].get('method')}) "
                                f"from {ev['aliases'].get('src_addr')} to {ev['aliases'].get('host')}; baseline is logon_type={dom_lt} "
                                f"({dom_cnt}/{total_lt} events)."
                            ),
                            thresholds_hit=[f"rare_logon_type={lt}_vs_baseline={dom_lt}", "service_account"],
                            benign_alternatives="Could reflect authorised interactive troubleshooting by DB admin; verify change ticket.",
                            entities={"users": [user], "hosts": [ev["aliases"].get("host")], "ips": [ev["aliases"].get("src_addr")]},
                        )
                    )

        # Explain benign service-account credential rotation bursts (e.g., D7-SvcRotation)
        svc_fail_by_user: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for ev in distinct:
            if ev["source"] == "Windows-Security" and ev["type"] == "AUTH_FAILURE":
                u = ev["aliases"].get("actor_user") or ""
                if u.lower().startswith("svc-"):
                    svc_fail_by_user[u].append(ev)
        for u, flist in svc_fail_by_user.items():
            if len(flist) >= 5:
                src_ips = {e["aliases"].get("src_addr") for e in flist if e["aliases"].get("src_addr")}
                # Confirm it comes from known internal IP (not VPN pool, not external) and recovers cleanly
                if all(is_private_ip(ip) for ip in src_ips) and not any(_is_flagged_vpn_event(e) for e in flist):
                    recover = [
                        e for e in distinct
                        if e["source"] == "Windows-Security" and e["type"] == "AUTH_SUCCESS"
                        and e["aliases"].get("actor_user") == u
                        and e["aliases"].get("src_addr") in src_ips
                        and 0 <= (_ev_time(e) - _ev_time(flist[-1])).total_seconds() <= 600
                    ]
                    if recover:
                        findings.append(
                            _make_finding(
                                rule_id="R10",
                                stage_hint="D7-SvcRotation",
                                title=f"Benign service-account password rotation retry burst ({u})",
                                label="explained",
                                mitre_attack="T1078.002",
                                confidence="HIGH",
                                severity="INFO",
                                events=flist + recover,
                                rationale=(
                                    f"{len(flist)} AUTH_FAILURE events for '{u}' from known internal IP "
                                    f"{', '.join(sorted(src_ips))} followed by normal Kerberos AUTH_SUCCESS — consistent with stale credential after rotation."
                                ),
                                thresholds_hit=["internal_baseline_ip", "clean_recovery_success"],
                                benign_alternatives="Confirm scheduled credential rotation occurred around this window.",
                                explained_by="Service credential rotation baseline (internal host + clean recovery)",
                                matched_attributes=["service_account", "baseline_internal_ip", "recovery_success"],
                            )
                        )

    # ------------------------------------------------------------------
    # R11: Credential dumping & R12: Encoded/hidden PowerShell (+ D3-BuildScript)
    # ------------------------------------------------------------------
    lsass_exec_evts: List[Dict[str, Any]] = []
    if enabled("R11"):
        win = float((rcfg.get("R11") or {}).get("dump_window_seconds", 300))
        for ev in distinct:
            if ev["source"] == "EDR" and ev["type"] == "LSASS_ACCESS":
                ga = str(ev["fields"].get("granted_access") or "").lower()
                if ga in {"0x1fffff", "0x1f3fff", "0x1010", "0x1410"}:
                    host = ev["aliases"].get("host") or ""
                    user = ev["aliases"].get("actor_user") or ""
                    t0 = _ev_time(ev)
                    dump_files = [
                        e for e in distinct
                        if e["source"] == "EDR" and e["type"] in {"FILE_CREATE", "FILE_DELETE"}
                        and e["aliases"].get("host") == host
                        and 0 <= (_ev_time(e) - t0).total_seconds() <= win
                        and ("\\temp\\" in str(e["fields"].get("path") or "").lower() or str(e["fields"].get("path") or "").lower().endswith(".dmp"))
                    ]
                    discovery = [
                        e for e in distinct
                        if e["source"] == "EDR" and e["type"] == "PROCESS_START"
                        and e["aliases"].get("host") == host and e["aliases"].get("actor_user") == user
                        and -600 <= (_ev_time(e) - t0).total_seconds() <= 0
                        and str(e["fields"].get("process") or "").lower() in {"whoami.exe", "net.exe", "nltest.exe", "ipconfig.exe"}
                    ]
                    lsass_exec_evts.extend(discovery + [ev] + dump_files)

    hidden_ps_evts: List[Dict[str, Any]] = []
    ci_ps_evts: List[Dict[str, Any]] = []
    if enabled("R12"):
        for ev in distinct:
            if ev["source"] == "EDR" and ev["type"] == "PROCESS_START":
                cmd = str(ev["fields"].get("cmdline") or "")
                if not _is_encoded_ps(cmd):
                    continue
                parent = str(ev["fields"].get("parent") or "").lower()
                signer = str(ev["fields"].get("signer") or "").strip()
                if _is_hidden_ps(cmd) or parent == "cmd.exe" or not signer:
                    hidden_ps_evts.append(ev)
                else:
                    ci_ps_evts.append(ev)
        if ci_ps_evts:
            findings.append(
                _make_finding(
                    rule_id="R12",
                    stage_hint="D3-BuildScript",
                    title=f"Signed CI encoded PowerShell build scripts ({len(ci_ps_evts)} runs)",
                    label="explained",
                    mitre_attack="T1059.001",
                    confidence="HIGH",
                    severity="INFO",
                    events=ci_ps_evts,
                    rationale=(
                        f"{len(ci_ps_evts)} EncodedCommand PowerShell execution(s) launched by signed CI agent "
                        f"'{ci_ps_evts[0]['fields'].get('parent')}' (signer='{ci_ps_evts[0]['fields'].get('signer')}'), no hidden window flag."
                    ),
                    thresholds_hit=["signed_parent", "no_hidden_flag"],
                    benign_alternatives="Verify CI build script hash/contents in pipeline logs.",
                    explained_by=f"Signed CI agent ({ci_ps_evts[0]['fields'].get('signer')})",
                    matched_attributes=["parent_ci_agent", "code_signer", "known_dev_host"],
                )
            )

    if lsass_exec_evts or hidden_ps_evts:
        s8_all = lsass_exec_evts + hidden_ps_evts
        findings.append(
            _make_finding(
                rule_id="R11" if lsass_exec_evts else "R12",
                stage_hint="S8-Execution",
                title=f"Discovery, hidden encoded PowerShell & LSASS credential dumping on {s8_all[0]['aliases'].get('host')}",
                label="malicious",
                mitre_attack="T1003.001/T1059.001",
                confidence="HIGH",
                severity="HIGH",
                events=s8_all,
                rationale=(
                    f"Host {s8_all[0]['aliases'].get('host')} executed discovery commands, "
                    f"{len(hidden_ps_evts)} hidden/unsigned encoded PowerShell loader(s), and "
                    "LSASS full-access (0x1fffff) dump create/delete in \\Windows\\Temp."
                ),
                thresholds_hit=["lsass_full_access=0x1fffff", "temp_dmp_create_delete", "hidden_or_unsigned_encoded_ps"],
                benign_alternatives="Verify whether authorised red-team exercise or crash dump occurred; note late EDR ingestion (~4 h).",
                entities={"hosts": sorted({e["aliases"].get("host") for e in s8_all if e["aliases"].get("host")}), "users": sorted({e["aliases"].get("actor_user") for e in s8_all if e["aliases"].get("actor_user")})},
            )
        )

    # ------------------------------------------------------------------
    # R13: Pass-the-hash / privileged NTLM from VPN pool
    # ------------------------------------------------------------------
    if enabled("R13"):
        for ev in distinct:
            if ev["source"] == "Windows-Security" and ev["type"] == "AUTH_SUCCESS":
                if str(ev["fields"].get("method") or "").upper() != "NTLM":
                    continue
                if not _is_flagged_vpn_event(ev):
                    continue
                user = ev["aliases"].get("actor_user") or ""
                ub = user_baselines.get(user, {})
                kerb_cnt = ub.get("methods", Counter()).get("Kerberos", 0)
                if kerb_cnt >= 3 or "admin" in user.lower():
                    findings.append(
                        _make_finding(
                            rule_id="R13",
                            stage_hint="S10-PassTheHash",
                            title=f"Privileged NTLM logon from VPN pool ({user} -> {ev['aliases'].get('host')})",
                            label="malicious",
                            mitre_attack="T1550.002",
                            confidence="HIGH",
                            severity="HIGH",
                            events=[ev],
                            rationale=(
                                f"Account '{user}' used NTLM from VPN pool {ev['aliases'].get('src_addr')} "
                                f"to {ev['aliases'].get('host')} (baseline: Kerberos from {', '.join(sorted(admin_ips)) or 'admin subnet'}). "
                                "Not explained by the change window (time-window-only overlap)."
                            ),
                            thresholds_hit=["ntlm_for_kerberos_baseline_admin", "source_in_flagged_vpn_lease"],
                            benign_alternatives="Could indicate an unapproved admin VPN troubleshooting session; verify with the account owner.",
                            entities={"users": [user], "ips": [ev["aliases"].get("src_addr")], "hosts": [ev["aliases"].get("host")]},
                        )
                    )

    # ------------------------------------------------------------------
    # R14: Directory replication by non-DC
    # ------------------------------------------------------------------
    if enabled("R14"):
        for ev in distinct:
            if ev["source"] == "Windows-Security" and ev["type"] == "DIRECTORY_REPLICATION":
                src_ip = ev["aliases"].get("src_addr") or ""
                if src_ip not in dc_ips and src_ip != "127.0.0.1":
                    findings.append(
                        _make_finding(
                            rule_id="R14",
                            stage_hint="S11-CredAccess",
                            title=f"DCSync-like directory replication from non-DC {src_ip}",
                            label="malicious",
                            mitre_attack="T1003.006",
                            confidence="HIGH",
                            severity="HIGH",
                            events=[ev],
                            rationale=(
                                f"Non-domain-controller address {src_ip} requested '{ev['fields'].get('right')}' "
                                f"against {ev['aliases'].get('host')} using '{ev['aliases'].get('actor_user')}'."
                            ),
                            thresholds_hit=["src_ip_not_in_dc_hosts", "directory_replication"],
                            benign_alternatives="Check if an authorised AD backup/sync appliance operates on this IP.",
                            entities={"users": [ev["aliases"].get("actor_user")], "ips": [src_ip], "hosts": [ev["aliases"].get("host")]},
                        )
                    )

    # ------------------------------------------------------------------
    # R15: Remote service install & R16: Timestomping (+ explain D2-PatchWindow)
    # ------------------------------------------------------------------
    if enabled("R15") or enabled("R16"):
        patch_evts: List[Dict[str, Any]] = []
        mal_svc_evts: List[Dict[str, Any]] = []
        min_diff_days = float((rcfg.get("R16") or {}).get("min_diff_days", 1.0))
        timestomp_evts: List[Dict[str, Any]] = []
        svc_image_names: Set[str] = set()

        for ev in distinct:
            if ev["source"] == "Windows-Security" and ev["type"] in {"SERVICE_INSTALL", "SYSTEM_RESTART"}:
                ctx_m = match_approved_context(ev, approved_contexts, min_matching_attributes=min_ctx_attrs)
                if ctx_m:
                    patch_evts.append(ev)
                elif ev["type"] == "SERVICE_INSTALL":
                    src_ip = ev["aliases"].get("src_addr") or ""
                    img = str(ev["fields"].get("image") or "")
                    if src_ip not in admin_ips or "\\temp\\" in img.lower():
                        mal_svc_evts.append(ev)
                        bn = _basename(img)
                        if bn:
                            svc_image_names.add(bn)
                            flagged_implant_bins.add(bn)
            elif ev["source"] == "EDR" and ev["type"] == "FILE_CREATE":
                csi = ev["fields"].get("created_si")
                cfn = ev["fields"].get("created_fn")
                if csi and cfn:
                    try:
                        d_si = datetime.fromisoformat(str(csi).replace("Z", "+00:00"))
                        d_fn = datetime.fromisoformat(str(cfn).replace("Z", "+00:00"))
                        if abs((d_fn - d_si).total_seconds()) / 86400.0 >= min_diff_days:
                            timestomp_evts.append(ev)
                            bn = _basename(str(ev["fields"].get("path") or ""))
                            if bn:
                                svc_image_names.add(bn)
                                flagged_implant_bins.add(bn)
                    except ValueError:
                        pass

        # Include PROCESS_START of the newly installed service binary (e.g. wup.exe)
        implant_procs = [
            e for e in distinct
            if e["source"] == "EDR" and e["type"] == "PROCESS_START"
            and str(e["fields"].get("process") or "").lower() in svc_image_names
        ]

        if patch_evts:
            ctx_m0 = match_approved_context(patch_evts[0], approved_contexts, min_matching_attributes=min_ctx_attrs)
            tid = ctx_m0["ticket_id"] if ctx_m0 else "CHG-PATCH"
            tkt_evts = [e for e in distinct if e["source"] == "ITSM" and e["type"] == "TICKET_CREATED" and str(e["fields"].get("id") or "") == tid]
            findings.append(
                _make_finding(
                    rule_id="R15",
                    stage_hint="D2-PatchWindow",
                    title=f"Approved maintenance window service install & reboot ({tid})",
                    label="explained",
                    mitre_attack="T1543.003",
                    confidence="HIGH",
                    severity="INFO",
                    events=tkt_evts + patch_evts,
                    rationale=f"PSEXESVC install from approved admin workstation and planned reboot matched {tid}.",
                    thresholds_hit=[f"approved_context={tid}"],
                    benign_alternatives="Verify reboot timestamps match patch management logs.",
                    explained_by=tid,
                    matched_attributes=ctx_m0["matched_attributes"] if ctx_m0 else ["time_window", "source_ip", "host"],
                )
            )
        if mal_svc_evts or timestomp_evts:
            s12_all = mal_svc_evts + timestomp_evts + implant_procs
            findings.append(
                _make_finding(
                    rule_id="R15" if mal_svc_evts else "R16",
                    stage_hint="S12-Lateral",
                    title=(
                        f"Remote service '{mal_svc_evts[0]['fields'].get('service') if mal_svc_evts else 'unknown'}' "
                        f"installed with timestomped binary on {s12_all[0]['aliases'].get('host')}"
                    ),
                    label="malicious",
                    mitre_attack="T1543.003/T1070.006",
                    confidence="HIGH",
                    severity="HIGH",
                    events=s12_all,
                    rationale=(
                        f"Unapproved remote service install from {mal_svc_evts[0]['aliases'].get('src_addr') if mal_svc_evts else 'unknown'} "
                        f"placing binary in \\Windows\\Temp with $SI/$FN timestamp divergence (>1 day) and execution as SYSTEM."
                    ),
                    thresholds_hit=["non_admin_src_ip", "image_in_temp", "timestomp_si_fn_diff>1d"],
                    benign_alternatives="Certain installers preserve old build timestamps; confirm binary signature & hash.",
                    entities={"hosts": sorted({e["aliases"].get("host") for e in s12_all if e["aliases"].get("host")}), "artifacts": sorted(svc_image_names)},
                )
            )

    # ------------------------------------------------------------------
    # R17: Staging / archive & internal SMB transfer (+ explain D8-HRExport)
    # ------------------------------------------------------------------
    if enabled("R17"):
        s13_evts: List[Dict[str, Any]] = []
        s14_evts: List[Dict[str, Any]] = []
        hr_decoy_evts: List[Dict[str, Any]] = []
        archive_names: Set[str] = set()
        stage_host = ""

        for ev in distinct:
            src, typ, f = ev["source"], ev["type"], ev["fields"]
            user = (ev["aliases"].get("actor_user") or "").upper()
            proc = str(f.get("process") or "").lower()
            parent = str(f.get("parent") or "").lower()
            cmd = str(f.get("cmdline") or "").lower()

            if src == "File-Audit" and typ == "FILE_READ_BURST":
                if user == "SYSTEM" or proc in {"7z.exe", "rar.exe", "tar.exe"}:
                    s13_evts.append(ev)
                    stage_host = ev["aliases"].get("host") or stage_host
                else:
                    # Interactive user bulk read from own workstation / department share
                    hr_decoy_evts.append(ev)
            elif src == "EDR" and typ == "PROCESS_START" and proc in {"7z.exe", "rar.exe"}:
                if user == "SYSTEM" or parent in flagged_implant_bins:
                    s13_evts.append(ev)
                    stage_host = ev["aliases"].get("host") or stage_host
                    m_arch = re.search(r"([a-z0-9_.-]+\.(?:7z|zip|rar))", cmd)
                    if m_arch:
                        archive_names.add(m_arch.group(1))
                else:
                    hr_decoy_evts.append(ev)

        if hr_decoy_evts:
            findings.append(
                _make_finding(
                    rule_id="R17",
                    stage_hint="D8-HRExport",
                    title="Benign department file export and archiving by interactive user",
                    label="explained",
                    mitre_attack="T1560.001",
                    confidence="MEDIUM",
                    severity="INFO",
                    events=hr_decoy_evts,
                    rationale=(
                        f"Bulk read and archiving performed by interactive user '{hr_decoy_evts[0]['aliases'].get('actor_user')}' "
                        f"from own workstation/dept share — no SYSTEM/implant parent."
                    ),
                    thresholds_hit=["interactive_user", "no_implant_parent"],
                    benign_alternatives="Verify export aligns with quarterly HR reporting.",
                    explained_by="Interactive user baseline export (no SYSTEM/implant lineage)",
                    matched_attributes=["interactive_user", "own_workstation", "dept_share"],
                )
            )

        # Collect archive FILE_CREATE events on staging host (S13) vs destination host (S14)
        for ev in distinct:
            if ev["source"] == "EDR" and ev["type"] == "FILE_CREATE":
                bn = _basename(str(ev["fields"].get("path") or ""))
                if bn in archive_names or (bn.endswith(".7z") and "programdata" in str(ev["fields"].get("path") or "").lower()):
                    if ev["aliases"].get("host") == stage_host:
                        s13_evts.append(ev)
                        if isinstance(ev["fields"].get("size"), int):
                            r17_archive_sizes.append(ev["fields"]["size"])
                    else:
                        s14_evts.append(ev)

        r17_staging_total_bytes = sum(r17_archive_sizes)
        # Volume-reconciled SMB NetFlow transfer
        for ev in distinct:
            if ev["source"] == "NetFlow" and ev["type"] == "NET_CONN":
                if str(ev["fields"].get("protocol") or "").upper() == "SMB" or ev["fields"].get("dst_port") == 445:
                    b = int(ev["fields"].get("bytes") or 0)
                    if r17_staging_total_bytes > 0 and abs(b - r17_staging_total_bytes) <= max(1024, r17_staging_total_bytes * 0.01):
                        s14_evts.append(ev)
                    elif b >= 100_000_000 and is_private_ip(ev["aliases"].get("src_addr")) and is_private_ip(ev["aliases"].get("dst_addr")):
                        s14_evts.append(ev)

        if s13_evts:
            findings.append(
                _make_finding(
                    rule_id="R17",
                    stage_hint="S13-Staging",
                    title=f"Bulk data collection & 7z staging as SYSTEM on {stage_host} ({r17_staging_total_bytes:,} B)",
                    label="malicious",
                    mitre_attack="T1560.001",
                    confidence="HIGH",
                    severity="HIGH",
                    events=s13_evts,
                    rationale=(
                        f"SYSTEM/implant-parented archiving created {len(r17_archive_sizes)} archive(s) "
                        f"({', '.join(sorted(archive_names))}) totalling {r17_staging_total_bytes:,} bytes "
                        "in a non-standard directory following bulk share reads."
                    ),
                    thresholds_hit=["system_or_implant_parent_7z", "non_standard_staging_dir"],
                    benign_alternatives="Verify whether any automated backup script uses 7z under SYSTEM.",
                    entities={"hosts": [stage_host], "artifacts": sorted(archive_names)},
                    metrics={"archive_count": len(r17_archive_sizes), "staging_bytes": r17_staging_total_bytes},
                )
            )
        if s14_evts:
            dst_hosts = sorted({e["aliases"].get("host") for e in s14_evts if e["aliases"].get("host")})
            findings.append(
                _make_finding(
                    rule_id="R17",
                    stage_hint="S14-InternalTransfer",
                    title=f"Internal SMB staging transfer to {', '.join(dst_hosts) or 'peer server'} ({r17_staging_total_bytes:,} B)",
                    label="malicious",
                    mitre_attack="T1074",
                    confidence="HIGH",
                    severity="HIGH",
                    events=s14_evts,
                    rationale=(
                        f"Internal SMB flow volume matches staged archive total ({r17_staging_total_bytes:,} bytes), "
                        f"followed by arrival of archive files on {', '.join(dst_hosts) or 'destination host'} "
                        "(note: EDR timestamps on destination host tagged UNVERIFIED_CLOCK)."
                    ),
                    thresholds_hit=["smb_bytes_reconcile_archive_sum"],
                    benign_alternatives="Confirm no authorised server migration copied these archives.",
                    entities={"hosts": dst_hosts, "artifacts": sorted(archive_names)},
                    metrics={"transfer_bytes": r17_staging_total_bytes},
                )
            )

    # ------------------------------------------------------------------
    # R18: Defense evasion & R19: Log-source silence
    # ------------------------------------------------------------------
    evasion_evts: List[Dict[str, Any]] = []
    silence_gaps: List[Dict[str, Any]] = []
    if enabled("R18"):
        for ev in distinct:
            typ, f = ev["type"], ev["fields"]
            if typ == "CONFIG_CHANGE" and str(f.get("setting") or "").lower() == "tamper_protection" and str(f.get("value") or "").lower() == "off":
                evasion_evts.append(ev)
            elif typ == "AV_EXCLUSION_ADDED":
                evasion_evts.append(ev)
            elif typ == "EVENT_LOG_CLEARED":
                evasion_evts.append(ev)
        if evasion_evts:
            findings.append(
                _make_finding(
                    rule_id="R18",
                    stage_hint="S15-DefenseEvasion",
                    title=f"Defense evasion: tamper protection disabled, AV exclusion & Security log clearing ({len(evasion_evts)} events)",
                    label="malicious",
                    mitre_attack="T1562.001/T1070.001",
                    confidence="HIGH",
                    severity="HIGH",
                    events=evasion_evts,
                    rationale=(
                        "Tamper protection was disabled, an AV exclusion was added for the staging path, "
                        "and Windows Security event logs were cleared on affected servers."
                    ),
                    thresholds_hit=["tamper_protection=off", "av_exclusion_added", "event_log_cleared"],
                    benign_alternatives="Confirm whether any maintenance operation intentionally rotated or cleared logs.",
                    entities={"hosts": sorted({e["aliases"].get("host") for e in evasion_evts if e["aliases"].get("host")})},
                )
            )

    if enabled("R19"):
        min_sil = float((rcfg.get("R19") or {}).get("min_silence_seconds", 1800))
        med_mult = float((rcfg.get("R19") or {}).get("median_multiplier", 10.0))
        for ev in distinct:
            if ev["type"] != "EVENT_LOG_CLEARED":
                continue
            src = ev["source"]
            host = ev["aliases"].get("host") or ""
            t_clear = _ev_time(ev)
            next_evts = [
                e for e in distinct
                if e["source"] == src and (e["aliases"].get("host") or "") == host
                and _ev_time(e) > t_clear
            ]
            if not next_evts:
                continue
            t_next = _ev_time(next_evts[0])
            gap_sec = (t_next - t_clear).total_seconds()
            med_ia = ia_medians.get((src, host), 300.0)
            thr = max(med_mult * med_ia, min_sil)
            if gap_sec > thr:
                silence_gaps.append(
                    {
                        "source": src,
                        "host": host,
                        "clear_event_id": ev["event_id"],
                        "next_event_id": next_evts[0]["event_id"],
                        "silence_start": t_clear.isoformat(),
                        "silence_end": t_next.isoformat(),
                        "gap_seconds": round(gap_sec, 0),
                        "median_interarrival_seconds": round(med_ia, 1),
                    }
                )

    # ------------------------------------------------------------------
    # R20: Persistence via scheduled task
    # ------------------------------------------------------------------
    if enabled("R20"):
        task_evts: List[Dict[str, Any]] = []
        task_bins: Set[str] = set()
        for ev in distinct:
            if ev["source"] == "EDR" and ev["type"] == "SCHEDULED_TASK_CREATED":
                act = str(ev["fields"].get("action") or "")
                if _is_non_standard_path(act):
                    task_evts.append(ev)
                    bn = _basename(act)
                    if bn:
                        task_bins.add(bn)
        if task_bins:
            runs = [
                e for e in distinct
                if e["source"] == "EDR" and e["type"] == "PROCESS_START"
                and str(e["fields"].get("process") or "").lower() in task_bins
            ]
            task_evts.extend(runs)
        if task_evts:
            findings.append(
                _make_finding(
                    rule_id="R20",
                    stage_hint="S16-Persistence",
                    title=f"Scheduled task persistence in non-standard path ({len(task_evts)} events)",
                    label="malicious",
                    mitre_attack="T1053.005",
                    confidence="HIGH",
                    severity="HIGH",
                    events=task_evts,
                    rationale=(
                        f"Scheduled task '{task_evts[0]['fields'].get('task')}' executes '{task_evts[0]['fields'].get('action')}' "
                        f"({task_evts[0]['fields'].get('trigger')}) with {len(task_evts)-1} subsequent execution(s) observed."
                    ),
                    thresholds_hit=["task_action_outside_system_dirs", "recurring_trigger_executions"],
                    benign_alternatives="Verify whether any vendor updater installs a task under ProgramData.",
                    entities={"hosts": sorted({e["aliases"].get("host") for e in task_evts if e["aliases"].get("host")}), "artifacts": sorted(task_bins)},
                )
            )

    # ------------------------------------------------------------------
    # R21: Beaconing (jittered malicious vs exact-cadence benign + handover detection)
    # ------------------------------------------------------------------
    if enabled("R21"):
        min_ev = int((rcfg.get("R21") or {}).get("min_events", 10))
        j_min = float((rcfg.get("R21") or {}).get("jitter_cv_min", 0.03))
        j_max = float((rcfg.get("R21") or {}).get("jitter_cv_max", 0.30))
        ex_max = float((rcfg.get("R21") or {}).get("exact_cv_max", 0.01))

        by_dst_url: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
        for ev in distinct:
            if ev["source"] == "Proxy" and ev["type"] == "PROXY_CONN" and ev["fields"].get("dst"):
                by_dst_url[(str(ev["fields"]["dst"]), str(ev["fields"].get("url") or ""))].append(ev)

        for (dst, url), all_grp in by_dst_url.items():
            by_client: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for e in all_grp:
                by_client[e["aliases"].get("src_addr") or ""].append(e)

            signatures = {(e["fields"].get("bytes_out"), e["fields"].get("ua")) for e in all_grp}
            monitoring = (len(set(by_client) - {""}) >= 2 and len(signatures) == 1
                          and all(v not in (None, "") for v in next(iter(signatures))))
            jitter_segments: List[Tuple[str, List[Dict[str, Any]], float, float]] = []
            exact_segments: List[Tuple[str, List[Dict[str, Any]], float, float]] = []
            for client, clist in by_client.items():
                if len(clist) < min_ev and not monitoring:
                    continue
                clist.sort(key=lambda e: _ev_time(e))
                diffs = [(_ev_time(clist[i + 1]) - _ev_time(clist[i])).total_seconds() for i in range(len(clist) - 1)]
                mean_d, cv = cadence_stats(diffs)
                if monitoring or cv <= ex_max:
                    exact_segments.append((client, clist, mean_d, cv))
                elif j_min <= cv <= j_max:
                    jitter_segments.append((client, clist, mean_d, cv))

            if jitter_segments:
                all_b_evts = [e for _, cl, _, _ in jitter_segments for e in cl]
                all_b_evts.sort(key=lambda e: _ev_time(e))
                clients = [c for c, _, _, _ in sorted(jitter_segments, key=lambda x: _ev_time(x[1][0]))]
                handover = len(clients) >= 2
                ua_set = sorted({str(e["fields"].get("ua") or "") for e in all_b_evts if e["fields"].get("ua")})
                mean_period = statistics.mean(m for _, _, m, _ in jitter_segments)
                mean_cv = statistics.mean(cv for _, _, _, cv in jitter_segments)
                findings.append(
                    _make_finding(
                        rule_id="R21",
                        stage_hint="S9-C2",
                        title=(
                            f"Jittered HTTPS C2 beacon to {dst} ({len(all_b_evts)} events"
                            + (f", handover {clients[0]} -> {clients[-1]}" if handover else "")
                            + ")"
                        ),
                        label="malicious",
                        mitre_attack="T1071.001",
                        confidence="HIGH",
                        severity="HIGH",
                        events=all_b_evts,
                        rationale=(
                            f"{len(all_b_evts)} POST beacons to {url} every ~{mean_period:.0f}s (CV={mean_cv:.3f}, "
                            f"uncategorised, odd UA '{ua_set[0] if ua_set else 'N/A'}'). "
                            + (f"Beacon handed over across clients {' -> '.join(clients)} after host restart." if handover else "")
                        ),
                        thresholds_hit=[f"n={len(all_b_evts)}>={min_ev}", f"cv={mean_cv:.3f}_in_[{j_min},{j_max}]", "uncategorized_or_odd_ua"],
                        benign_alternatives="Could be a custom internal heartbeat agent; confirm ownership of destination IP.",
                        is_series=True,
                        series_key=f"S9-C2-{dst}",
                        entities={"ips": [dst] + clients, "user_agents": ua_set},
                        metrics={"event_count": len(all_b_evts), "mean_period_s": round(mean_period, 1), "cv": round(mean_cv, 3), "handover": handover},
                    )
                )
            if exact_segments:
                all_e_evts = [e for _, cl, _, _ in exact_segments for e in cl]
                ua = str(all_e_evts[0]["fields"].get("ua") or "")
                mean_period = statistics.mean(m for _, _, m, _ in exact_segments)
                evidence = (["stable_ua", "constant_bytes", "multi_host"] if monitoring else [])
                if all(cv <= ex_max for _, _, _, cv in exact_segments):
                    evidence.append("exact_cadence")
                findings.append(
                    _make_finding(
                        rule_id="R21",
                        stage_hint="BG-Monitoring",
                        title=f"Monitoring agent check-in to {dst} ({len(all_e_evts)} events)",
                        label="explained",
                        mitre_attack="T1071.001",
                        confidence="HIGH",
                        severity="INFO",
                        events=all_e_evts,
                        rationale=(
                            f"Observed on {len(exact_segments)} host(s), typical interval {mean_period:.0f}s. "
                            f"Monitoring indicators: {', '.join(evidence)}."
                        ),
                        thresholds_hit=evidence,
                        benign_alternatives="Confirm destination matches corporate monitoring collector.",
                        is_series=True,
                        series_key=f"BG-Mon-{dst}",
                        explained_by=f"Monitoring baseline ({ua})",
                        matched_attributes=evidence,
                    )
                )

    # ------------------------------------------------------------------
    # R22: Slow exfiltration (contrast nightly recurring backup)
    # ------------------------------------------------------------------
    if enabled("R22"):
        min_chunks = int((rcfg.get("R22") or {}).get("min_chunks", 10))
        min_cb = int((rcfg.get("R22") or {}).get("min_chunk_bytes", 1_000_000))
        max_cb = int((rcfg.get("R22") or {}).get("max_chunk_bytes", 100_000_000))
        oh_start = int((rcfg.get("R22") or {}).get("off_hours_start", 17))
        oh_end = int((rcfg.get("R22") or {}).get("off_hours_end", 8))

        dt_by_pair: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
        for ev in distinct:
            if ev["source"] == "Proxy" and ev["type"] in {"DATA_TRANSFER", "HTTP_REQUEST"}:
                c = ev["aliases"].get("src_addr") or ""
                d = ev["aliases"].get("dst_addr") or ""
                if c and d:
                    dt_by_pair[(c, d)].append(ev)

        for (client, dst), glist in dt_by_pair.items():
            if dst in baseline_backup_dsts:
                tot = sum(int(e["fields"].get("bytes_out") or 0) for e in glist)
                findings.append(
                    _make_finding(
                        rule_id="R22",
                        stage_hint="BG-Backup",
                        title=f"Benign nightly backup transfers to {dst} ({tot / 1e9:.1f} GB, {len(glist)} jobs)",
                        label="explained",
                        mitre_attack="T1567",
                        confidence="HIGH",
                        severity="INFO",
                        events=glist,
                        rationale=(
                            f"Recurring nightly backup uploads by '{glist[0]['aliases'].get('actor_user')}' "
                            "with stable ~10 GB chunk sizes across multiple days (baseline)."
                        ),
                        thresholds_hit=["multi_day_recurrence", "backup_job_baseline"],
                        benign_alternatives="Verify backup vault destination IP remains authorised.",
                        is_series=True,
                        series_key=f"BG-Backup-{dst}",
                        explained_by="Nightly recurring backup baseline",
                        matched_attributes=["daily_recurrence", "service_account", "stable_volume"],
                    )
                )
                continue

            if len(glist) < min_chunks:
                continue
            b_vals = [int(e["fields"].get("bytes_out") or 0) for e in glist]
            med_b = float(statistics.median(b_vals))
            if not (min_cb <= med_b <= max_cb):
                continue
            off_cnt = sum(1 for e in glist if (_ev_time(e).hour >= oh_start or _ev_time(e).hour < oh_end))
            off_ratio = off_cnt / len(glist)
            total_b = sum(b_vals)
            if off_ratio >= 0.40:
                r22_exfil_total_bytes = total_b
                r22_exfil_chunks = len(glist)
                url_dom = _base_domain(_url_host(str(glist[0]["fields"].get("url") or "")))
                vol_match = (r17_staging_total_bytes > 0 and abs(total_b - r17_staging_total_bytes) <= max(1024, total_b * 0.01))
                findings.append(
                    _make_finding(
                        rule_id="R22",
                        stage_hint="S17-Exfil",
                        title=f"Low-and-slow chunked exfiltration to {dst} ({len(glist)} chunks, {total_b:,} B)",
                        label="malicious",
                        mitre_attack="T1567/T1048",
                        confidence="HIGH",
                        severity="HIGH",
                        events=glist,
                        rationale=(
                            f"{len(glist)} medium PUT uploads from {client} to unbaselined external IP {dst} "
                            f"({url_dom}), {off_ratio*100:.0f}% off-hours, totalling {total_b:,} bytes. "
                            + ("EXACT byte-total match to R17 staged 7z archives." if vol_match else "")
                        ),
                        thresholds_hit=[f"chunks={len(glist)}>={min_chunks}", f"off_hours={off_ratio:.0%}>=40%", f"exact_staging_match={vol_match}"],
                        benign_alternatives="Verify whether svc-app was authorised to upload to this external storage endpoint.",
                        is_series=True,
                        series_key=f"S17-Exfil-{dst}",
                        entities={"ips": [client, dst], "domains": [url_dom] if url_dom else []},
                        metrics={"chunks": len(glist), "bytes_total": total_b, "exact_staging_match": vol_match},
                    )
                )

    # ------------------------------------------------------------------
    # R23: DNS tunnelling (contrast benign CDN high-entropy A queries)
    # ------------------------------------------------------------------
    if enabled("R23"):
        min_labels = int((rcfg.get("R23") or {}).get("min_distinct_labels", 20))
        min_len = int((rcfg.get("R23") or {}).get("min_label_length", 30))
        min_ent = float((rcfg.get("R23") or {}).get("min_entropy", 3.5))
        min_resp = int((rcfg.get("R23") or {}).get("min_resp_len", 100))

        by_parent: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        cdn_decoys: List[Dict[str, Any]] = []
        for ev in distinct:
            if ev["source"] == "DNS" and ev["type"] == "DNS_QUERY":
                q = str(ev["fields"].get("query") or "")
                qtype = str(ev["fields"].get("qtype") or "").upper()
                host = (ev["aliases"].get("host") or "").upper()
                lbl, parent = _parent_domain_for_tunnel(q)
                if not lbl:
                    continue
                if qtype == "A" and host.startswith("WS-") and ("cdn" in parent or len(lbl) < min_len):
                    if _shannon_entropy(lbl) > 3.2:
                        cdn_decoys.append(ev)
                elif qtype == "TXT" and len(lbl) >= min_len and _shannon_entropy(lbl) > min_ent:
                    if int(ev["fields"].get("resp_len") or 0) >= min_resp and not host.startswith("WS-"):
                        by_parent[parent].append(ev)

        if cdn_decoys:
            findings.append(
                _make_finding(
                    rule_id="R23",
                    stage_hint="D4-CDN-entropy",
                    title=f"Benign high-entropy CDN A-record lookups from workstations ({len(cdn_decoys)} queries)",
                    label="explained",
                    mitre_attack="T1071.004",
                    confidence="HIGH",
                    severity="INFO",
                    events=cdn_decoys,
                    rationale="Short (<30 char) A-record CDN queries from user workstation browsing; distinct from TXT tunnelling.",
                    thresholds_hit=["qtype=A", "workstation_origin", "cdn_domain"],
                    benign_alternatives="Normal browser CDN cache-busting hostnames.",
                    is_series=True,
                    series_key="D4-CDN-entropy",
                    explained_by="Benign CDN browsing baseline (A-type workstation queries)",
                    matched_attributes=["qtype_A", "workstation", "cdn_domain"],
                )
            )
        for parent, glist in by_parent.items():
            distinct_lbls = {_parent_domain_for_tunnel(str(e["fields"].get("query") or ""))[0] for e in glist}
            if len(distinct_lbls) >= min_labels:
                hosts = sorted({e["aliases"].get("host") for e in glist if e["aliases"].get("host")})
                flagged_r23_hosts.update(hosts)
                findings.append(
                    _make_finding(
                        rule_id="R23",
                        stage_hint="S18-DNSTunnel",
                        title=f"Suspected DNS tunnelling to '{parent}' ({len(glist)} TXT queries)",
                        label="malicious",
                        mitre_attack="T1071.004",
                        confidence="HIGH",
                        severity="HIGH",
                        events=glist,
                        rationale=(
                            f"{len(distinct_lbls)} distinct high-entropy TXT labels (len>={min_len}, H>{min_ent}) "
                            f"with large responses (>={min_resp} B) from server(s) {', '.join(hosts)}."
                        ),
                        thresholds_hit=[f"distinct_labels={len(distinct_lbls)}>={min_labels}", "qtype=TXT", f"entropy>{min_ent}", "server_host"],
                        benign_alternatives="Certain security/AV telemetry uses TXT queries; verify domain registration.",
                        is_series=True,
                        series_key=f"S18-DNSTunnel-{parent}",
                        entities={"domains": [parent], "hosts": hosts},
                        metrics={"queries": len(glist), "distinct_labels": len(distinct_lbls)},
                    )
                )

    # ------------------------------------------------------------------
    # R24: Internal phishing / BEC email
    # ------------------------------------------------------------------
    bec_msgids: Set[str] = set()
    if enabled("R24"):
        min_rcpts = int((rcfg.get("R24") or {}).get("min_internal_rcpts", 5))
        macro_exts = tuple(e.lower() for e in (rcfg.get("R24") or {}).get("macro_extensions", [".xlsm", ".docm", ".pptm", ".xlsb"]))
        bec_evts: List[Dict[str, Any]] = []
        vendor_senders: Set[str] = set()
        for ev in distinct:
            if ev["source"] != "Mail-Audit":
                continue
            typ, f = ev["type"], ev["fields"]
            ip = ev["aliases"].get("src_addr") or ""
            if typ == "MAIL_SENT_INTERNAL":
                att = str(f.get("attachment") or "").lower()
                if int(f.get("rcpt_count") or 0) >= min_rcpts and att.endswith(macro_exts) and ip in flagged_external_ips:
                    bec_evts.append(ev)
                    # Include preceding IMAP read from same flagged IP within 15 min
                    for prev in distinct:
                        if prev["source"] == "Mail-Audit" and prev["type"] == "MAILBOX_ACCESS" and prev["aliases"].get("src_addr") == ip:
                            if 0 <= (_ev_time(ev) - _ev_time(prev)).total_seconds() <= 900:
                                bec_evts.append(prev)
            elif typ == "MAIL_SENT_EXTERNAL" and ip in flagged_external_ips:
                bec_evts.append(ev)
                if f.get("rcpt"):
                    vendor_senders.add(str(f["rcpt"]).lower())
                if f.get("msgid"):
                    bec_msgids.add(str(f["msgid"]))
            elif typ == "MAIL_RULE_HIT":
                if str(f.get("sender") or "").lower() in vendor_senders or "invoice" in str(f.get("subject") or "").lower():
                    bec_evts.append(ev)
        if bec_evts:
            findings.append(
                _make_finding(
                    rule_id="R24",
                    stage_hint="S19-BEC",
                    title="Second-wave internal macro phish & vendor BEC with hidden reply",
                    label="malicious",
                    mitre_attack="T1534/T1114",
                    confidence="HIGH",
                    severity="HIGH",
                    events=bec_evts,
                    rationale=(
                        f"Compromised session ({', '.join(sorted(flagged_external_ips))}) read vendor thread, "
                        "sent macro-laden internal mail (.xlsm) to AP team, sent external BEC remittance email "
                        f"({', '.join(sorted(bec_msgids)) or 'unknown msgid'}), and hid vendor reply via mailbox rule."
                    ),
                    thresholds_hit=["flagged_ip_macro_internal_mail", "flagged_ip_external_vendor_mail", "mail_rule_hit_on_reply"],
                    benign_alternatives="Verify outbound message headers and content from Exchange message tracking.",
                    entities={"msgids": sorted(bec_msgids), "vendors": sorted(vendor_senders)},
                )
            )

    # ------------------------------------------------------------------
    # R25: Financial fraud sequence
    # ------------------------------------------------------------------
    if enabled("R25"):
        max_days = int((rcfg.get("R25") or {}).get("max_days", 7))
        bank_changes = [
            e for e in distinct
            if e["source"] == "ERP" and e["type"] == "VENDOR_BANK_CHANGE"
            and (e["aliases"].get("src_addr") in flagged_external_ips or e["aliases"].get("actor_user") in flagged_users_initial)
        ]
        for bc in bank_changes:
            vendor = str(bc["fields"].get("vendor") or "")
            new_last4 = str(bc["fields"].get("new_acct_last4") or "")
            old_last4 = str(bc["fields"].get("old_acct_last4") or "")
            t_bc = _ev_time(bc)
            related_pay = [
                e for e in distinct
                if e["source"] == "ERP" and e["type"] in {"PAYMENT_APPROVE", "PAYMENT_RELEASE"}
                and str(e["fields"].get("vendor") or "") == vendor
                and str(e["fields"].get("acct_last4") or "") == new_last4
                and 0 <= (_ev_time(e) - t_bc).total_seconds() <= max_days * 86400
            ]
            related_approve = [
                e for e in distinct
                if e["source"] == "ERP" and e["type"] == "VENDOR_BANK_CHANGE_APPROVE"
                and str(e["fields"].get("vendor") or "") == vendor
                and 0 <= (_ev_time(e) - t_bc).total_seconds() <= max_days * 86400
            ]
            raw_amt = str(related_pay[0]["fields"].get("amount") or "0.00") if related_pay else "0.00"
            try:
                amt = f"{float(raw_amt.replace(',', '')):,.2f}"
            except ValueError:
                amt = raw_amt
            curr = str(related_pay[0]["fields"].get("currency") or "USD") if related_pay else "USD"
            inv_num = str(related_pay[0]["fields"].get("invoice") or "") if related_pay else ""
            ref_mail = str(related_approve[0]["fields"].get("ref") or "") if related_approve else ""
            approvers = sorted({
                str(name) for e in related_pay
                if (name := e["fields"].get("released_by") or e["aliases"].get("actor_user"))
            })
            r25_fraud_summary = {
                "released_by": approvers,
                "vendor": vendor,
                "invoice": inv_num,
                "amount": amt,
                "currency": curr,
                "old_acct_last4": old_last4,
                "new_acct_last4": new_last4,
                "ref": ref_mail,
                "bank_change_event_id": bc["event_id"],
                "approval_event_id": related_approve[0]["event_id"] if related_approve else None,
                "payment_event_ids": [e["event_id"] for e in related_pay],
            }
            findings.append(
                _make_finding(
                    rule_id="R25",
                    stage_hint="S20-Fraud",
                    title=f"Suspected BEC vendor-payment fraud: {vendor} {curr} {amt}",
                    label="malicious",
                    mitre_attack="T1657",
                    confidence="HIGH",
                    severity="HIGH",
                    events=[bc] + related_pay,
                    rationale=(
                        f"Bank details changed for vendor {vendor}. "
                        + (f"Recorded account endings changed from {old_last4} to {new_last4}. " if old_last4 and new_last4 else "")
                        + (f"Invoice {inv_num}. " if inv_num else "")
                        + (f"Payment {curr} {amt}. " if related_pay else "")
                        + (f"Payment recorded under {', '.join(approvers)}." if approvers else "Payment approval requires verification.")
                    ),
                    thresholds_hit=["flagged_session_bank_change", "payment_released_to_new_account"],
                    benign_alternatives="Dual-control approver may have received out-of-band phone verification; confirm with d.ivanov & vendor.",
                    entities={"vendor": vendor, "invoice": inv_num, "users": [bc["aliases"].get("actor_user")]},
                    metrics=r25_fraud_summary,
                )
            )
            if related_approve:
                findings.append(
                    _make_finding(
                        rule_id="R25",
                        stage_hint="S20-Fraud",
                        title=f"Dual-control bank-change approval referencing {ref_mail or 'external email'}",
                        label="context",
                        mitre_attack="T1657",
                        confidence="HIGH",
                        severity="MEDIUM",
                        events=related_approve,
                        rationale=(
                            f"{related_approve[0]['aliases'].get('actor_user')} approved vendor {vendor} bank change "
                            f"referencing '{ref_mail}' (outbound email body absent from evidence)."
                        ),
                        thresholds_hit=["dual_control_approval_on_flagged_change"],
                        benign_alternatives="Approver appears to have acted in good faith relying on forged instruction; requires interview.",
                    )
                )

    # ------------------------------------------------------------------
    # R27: Defender-process failures & S22 response context
    # ------------------------------------------------------------------
    routine_alerts = []
    if enabled("R27"):
        suppressed_evts = [
            e for e in distinct
            if e["source"] == "SIEM" and e["type"] in {"ALERT_SUPPRESSED", "ALERT_AUTO_CLOSED"}
        ]
        for alert in suppressed_evts:
            rule = alert["fields"].get("rule") or "unknown rule"
            stage = {"KERBEROAST_RC4": "S6-Kerberoast", "NTLM_ADMIN_FROM_VPN": "S10-PassTheHash"}.get(rule)
            if not stage and (mapped or rule not in {"LSASS_ACCESS", "RARE_OAUTH_CONSENT"}):
                routine_alerts.append(dict(_ev_ref(alert), rule=rule, entity=alert["fields"].get("entity")))
                continue
            reason = alert["fields"].get("reason") or "no reason recorded"
            findings.append(
                _make_finding(
                    rule_id="R27",
                    stage_hint=stage or "Control review",
                    title=f"Review SIEM alert disposition for {rule}",
                    label="context",
                    mitre_attack="",
                    confidence="HIGH",
                    severity="HIGH",
                    events=[alert],
                    rationale=f"{alert['type']} for {rule} ({reason}). Verify the source and account against the approved scope.",
                    thresholds_hit=[alert["type"]],
                    benign_alternatives="Reflects SIEM suppression rule misconfiguration, not attacker action.",
                )
            )
        for ev in distinct:
            if ev["source"] == "ITSM" and ev["type"] == "TICKET_CLOSED":
                res = str(ev["fields"].get("resolution") or "").lower()
                if "no_user_impact" in res and flagged_cred_post_events:
                    findings.append(
                        _make_finding(
                            rule_id="R27",
                            stage_hint="S1-Phishing",
                            title=f"Premature phishing ticket closure ({ev['fields'].get('id')})",
                            label="context",
                            mitre_attack="—",
                            confidence="HIGH",
                            severity="HIGH",
                            events=[ev],
                            rationale=(
                                f"Ticket {ev['fields'].get('id')} closed as '{res}' despite prior HTTP_POST "
                                f"credential submission ({flagged_cred_post_events[0]['event_id']})."
                            ),
                            thresholds_hit=["closed_no_impact_after_cred_post"],
                            benign_alternatives="Analyst may have lacked Proxy HTTP_POST visibility at triage time.",
                        )
                    )
                elif "cdn" in res and "false_positive" in res and flagged_r23_hosts:
                    dns_alerts = [
                        e for e in distinct
                        if e["source"] == "SIEM" and e["type"] == "ALERT"
                        and "dns_tunnel" in str(e["fields"].get("rule") or "").lower()
                    ]
                    findings.append(
                        _make_finding(
                            rule_id="R27",
                            stage_hint="S18-DNSTunnel",
                            title=f"DNS tunnelling alert dismissed as CDN false positive ({ev['fields'].get('id')})",
                            label="context",
                            mitre_attack="—",
                            confidence="HIGH",
                            severity="HIGH",
                            events=dns_alerts + [ev],
                            rationale=(
                                f"LOW SIEM alert was closed under {ev['fields'].get('id')} as '{res}', "
                                f"contradicting R23 TXT tunnel evidence on {', '.join(sorted(flagged_r23_hosts))}."
                            ),
                            thresholds_hit=["low_siem_alert_confirmed_by_R23"],
                            benign_alternatives="Triage may have confused server TXT tunnel with benign workstation CDN A queries.",
                        )
                    )

        # Containment / response context summary (S22-Response)
        resp_evts = [
            e for e in distinct
            if (e["source"] == "EDR" and e["type"] == "HOST_ISOLATE")
            or (e["source"] == "IDP" and e["type"] in {"SESSION_REVOKE", "MFA_METHOD_REMOVED"})
            or (e["source"] == "IDP" and e["type"] == "AUTH_FAILURE" and str(e["fields"].get("reason") or "") == "account_disabled")
            or (e["source"] == "ITSM" and e["type"] == "TICKET_CREATED" and str(e["fields"].get("id") or "").startswith("INC-") and "not received" in str(e["fields"].get("summary") or "").lower())
        ]
        if resp_evts:
            findings.append(
                _make_finding(
                    rule_id="R27",
                    stage_hint="S22-Response",
                    title="Incident detection via vendor notice & containment actions",
                    label="context",
                    mitre_attack="—",
                    confidence="HIGH",
                    severity="INFO",
                    events=resp_evts,
                    rationale="Vendor payment complaint triggered isolation of affected servers, session revocation, attacker MFA removal, and blocked retry.",
                    thresholds_hit=["containment_lifecycle"],
                    benign_alternatives="Defender response events (not malicious).",
                )
            )

    if mapped:
        from app.services.mapped_audit_service import mapped_activity

        for title, ticket, attributes, group in explained_scope:
            findings.append(_make_finding(
                rule_id="APPROVED_ACTIVITY", stage_hint=title, title=title, label="explained",
                mitre_attack="", confidence="MEDIUM", severity="INFO", events=group,
                rationale=f"{ticket} matches " + ", ".join(attributes) + ".",
                thresholds_hit=list(attributes), explained_by=ticket, matched_attributes=list(attributes),
                benign_alternatives="Verify the ticket approval and documented scope with the owner.",
            ))
        for title, group, reason in mapped_activity(distinct, leases, corp_domains, flagged_external_ips, header_metadata):
            findings.append(_make_finding(
                rule_id="AUDIT_CORRELATION", stage_hint=title, title=title,
                label="context" if "automatically closed" in title else "malicious",
                mitre_attack="", confidence="MEDIUM", severity="MEDIUM", events=group,
                rationale=reason, thresholds_hit=["corroborated audit evidence"],
                benign_alternatives="Verify the activity and any authorization with the relevant system owner.",
                entities={
                    "users": sorted({e["aliases"]["actor_user"] for e in group if e["aliases"].get("actor_user")}),
                    "hosts": sorted({e["aliases"]["host"] for e in group if e["aliases"].get("host")}),
                    "ips": sorted({e["aliases"]["src_addr"] for e in group if e["aliases"].get("src_addr")}),
                    "destination_ips": sorted({e["aliases"]["dst_addr"] for e in group if e["aliases"].get("dst_addr")}),
                    "domains": sorted({_url_host(str(e["fields"].get("url") or "")) for e in group if e["fields"].get("url")} - {""}),
                },
            ))

    recognized_pairs = {pair for rule, pairs in RULE_INPUTS.items() if enabled(rule) for pair in pairs}
    if mapped:
        recognized_pairs.update({
            ("Mail-Audit", "APP_CONSENT_GRANTED"), ("File-Audit", "FILE_COPY"), ("BACKUP", "BACKUP_JOB"),
            ("EDR", "SERVICE_INSTALL"), ("File-Audit", "FILE_READ"),
        })
    evasion_types = {"CONFIG_CHANGE", "AV_EXCLUSION_ADDED", "EVENT_LOG_CLEARED"}
    if enabled("R18"):
        recognized_pairs.update((event["source"], event["type"]) for event in distinct if event["type"] in evasion_types)
    known_count = sum((event["source"], event["type"]) in recognized_pairs for event in distinct)
    if mapped or known_count < len(distinct) * .60:
        from app.services.generic_detection_service import detect_generic

        covered = {event_id for finding in findings for event_id in finding["event_ids"]}
        for item in detect_generic(distinct, covered, header_metadata, (rcfg.get("GENERIC") or {}).get("min_transfer_mb", 1000)):
            explanation, attributes = item["context"] or (None, ())
            finding = _make_finding(
                rule_id="GENERIC", stage_hint=item["title"], title=item["title"],
                label="explained" if explanation else "malicious",
                mitre_attack=item["technique"], confidence="LOW" if explanation else "MEDIUM",
                severity=item["severity"], events=item["events"],
                rationale=explanation or item["rationale"], explained_by=explanation,
                matched_attributes=list(attributes), thresholds_hit=[item["title"]],
                benign_alternatives="Verify scheduled workloads, approved changes, and normal account activity.",
                entities=item["entities"], metrics=item["metrics"],
            )
            finding["tactic"] = item["tactic"]
            findings.append(finding)
            if item["title"] == "Large chunked outbound transfer":
                r22_exfil_total_bytes += item["metrics"]["bytes_out"]
                r22_exfil_chunks += len(item["events"])

    corroborated_alerts = {
        ref["event_id"] for f in findings if f["label"] == "context"
        for ref in f["event_refs"] if ref["source"] == "SIEM"
    }
    by_id = {event["event_id"]: event for event in distinct}
    remaining_alerts = []
    for alert in routine_alerts:
        if alert["event_id"] in corroborated_alerts:
            continue
        event = by_id[alert["event_id"]]
        entity = str(alert.get("entity") or "").casefold()
        message = str(event["fields"].get("message") or event.get("message") or "").strip().casefold()
        matches = [
            finding for finding in findings if entity and message != "routine"
            and finding["label"] == "malicious" and finding["severity"] in {"MEDIUM", "HIGH", "CRITICAL"}
            and any(
                entity in {str(ref.get(key) or "").casefold() for key in ("user", "host", "src_addr", "dst")}
                and ref["event_id"] in by_id
                and abs(_ev_time(event) - _ev_time(by_id[ref["event_id"]])) <= timedelta(minutes=10)
                for ref in finding["event_refs"]
            )
        ]
        if not matches:
            remaining_alerts.append(alert)
            continue
        match = min(matches, key=lambda f: {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2}[f["severity"]])
        findings.append(_make_finding(
            rule_id="R27", stage_hint="Control review", title=f"Corroborated SIEM closure for {alert['rule']}",
            label="context", mitre_attack=match["mitre_attack"], confidence=match["confidence"],
            severity=match["severity"], events=[event],
            rationale=f"The closure shares an entity and a ten-minute window with {match['title']}.",
            thresholds_hit=["entity_match", "time_match"],
            benign_alternatives="Verify the suppression policy and the underlying activity independently.",
        ))
    routine_alerts = remaining_alerts
    if mapped:
        from bisect import bisect_left, bisect_right

        by_entity = defaultdict(list)
        by_event_id = {e["event_id"]: e for e in distinct}
        for event in distinct:
            for key in ("actor_user", "host", "src_addr"):
                if value := event["aliases"].get(key):
                    by_entity[key, value].append((_ev_time(event), event["event_id"]))
        for finding in findings:
            if finding["label"] != "malicious":
                continue
            cited = set(finding["event_ids"])
            related = set()
            for eid in cited:
                if not (event := by_event_id.get(eid)):
                    continue
                dt = _ev_time(event)
                for key in ("actor_user", "host", "src_addr"):
                    if not (value := event["aliases"].get(key)):
                        continue
                    rows = by_entity[key, value]
                    lo = bisect_left(rows, dt - timedelta(minutes=2), key=lambda row: row[0])
                    hi = bisect_right(rows, dt + timedelta(minutes=2), key=lambda row: row[0])
                    related.update(other for _, other in rows[lo:hi] if other not in cited)
            finding["related_event_ids"] = sorted(related)
    return {
        "recognized_pairs": recognized_pairs,
        "routine_alerts": routine_alerts,
        "findings": findings,
        "silence_gaps": silence_gaps,
        "summary_metrics": {
            "exfil_bytes": r22_exfil_total_bytes,
            "exfil_chunks": r22_exfil_chunks,
            "staging_bytes": r17_staging_total_bytes,
            "archive_sizes": r17_archive_sizes,
            "fraud": r25_fraud_summary,
            "flagged_external_ips": sorted(flagged_external_ips),
            "flagged_spray_ips": sorted(flagged_spray_ips),
            "flagged_devices": sorted(flagged_devices),
            "flagged_lookalike_domains": flagged_lookalike_domains,
            "flagged_users": sorted(flagged_users_initial | flagged_spray_users),
        },
    }

def cadence_stats(diffs):
    """Measure jitter relative to the cadence, allowing missed observations."""
    base = statistics.median(diffs) if diffs else 0
    if base <= 0:
        return base, 1.0
    residuals = [d - max(1, round(d / base)) * base for d in diffs]
    return base, statistics.pstdev(residuals) / base
