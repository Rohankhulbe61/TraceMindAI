"""VPN lease table, entity/flow/source baselines, and ApprovedContext engine (WI-06, WI-08)."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import ipaddress
import re
import statistics
from typing import Any, Dict, List, Optional, Set, Tuple


def _ev_time(ev: Dict[str, Any]) -> Optional[datetime]:
    dt = ev.get("ts_corrected_utc") or ev.get("ts_utc")
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _ip_in_cidrs(ip_str: Optional[str], cidrs: List[str]) -> bool:
    if not ip_str or not cidrs:
        return False
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    for c in cidrs:
        try:
            if addr in ipaddress.ip_network(c, strict=False):
                return True
        except ValueError:
            continue
    return False


_INTERNAL_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
)


def is_private_ip(ip_str: Optional[str]) -> bool:
    """Return True strictly for RFC 1918 / loopback / link-local internal IPv4 addresses.

    Crucially excludes RFC 5737 documentation/TEST-NET ranges (192.0.2.0/24, 198.51.100.0/24,
    203.0.113.0/24), which Python's stdlib `ip_address.is_private` classifies as private.
    """
    if not ip_str:
        return False
    try:
        addr = ipaddress.ip_address(ip_str)
        return any(addr in net for net in _INTERNAL_NETS)
    except ValueError:
        return False


def _subnet_24(ip_str: Optional[str]) -> str:
    if not ip_str:
        return ""
    parts = ip_str.split(".")
    return ".".join(parts[:3]) + ".0/24" if len(parts) == 4 else ip_str


def build_vpn_lease_table(
    events: List[Dict[str, Any]],
    vpn_pool_cidrs: List[str],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Build time-bounded VPN leases [connect, disconnect) keyed by assigned_ip.

    Handles pool reuse cleanly: closes a lease on VPN_DISCONNECT, or on the next
    VPN_CONNECT for the same assigned_ip, or at end of data (flagged UNCLOSED_LEASE).
    """
    distinct = [e for e in events if not e.get("is_duplicate") and _ev_time(e) is not None]
    vpn_events = [
        e for e in distinct if e["source"] == "VPN" and e["type"] in {"VPN_CONNECT", "VPN_DISCONNECT"}
    ]
    vpn_events.sort(key=lambda e: (_ev_time(e), 0 if e["type"] == "VPN_DISCONNECT" else 1))

    disconnects = defaultdict(list)
    for event in vpn_events:
        if event["type"] == "VPN_DISCONNECT" and (session := event["fields"].get("session")):
            disconnects[str(session)].append(event)

    def attach_disconnect(lease, event):
        lease["disconnect_event_id"] = event["event_id"]
        lease["bytes_out"] = event["fields"].get("bytes_out", event["fields"].get("bytes"))
        lease["duration_s"] = event["fields"].get("duration_s")

    active_by_ip: Dict[str, Dict[str, Any]] = {}
    leases: List[Dict[str, Any]] = []
    unclosed_leases: List[Dict[str, Any]] = []

    all_times = [_ev_time(e) for e in distinct if _ev_time(e) is not None]
    end_of_data = max(all_times) if all_times else None

    for ev in vpn_events:
        t = _ev_time(ev)
        assigned_ip = ev["aliases"].get("internal_ip") or str(ev["fields"].get("assigned_ip") or "")
        session = str(ev["fields"].get("session") or "")
        if not assigned_ip:
            continue
        user = ev["aliases"].get("actor_user") or ""
        ext_ip = ev["aliases"].get("src_addr") or ""

        if ev["type"] == "VPN_CONNECT":
            if assigned_ip in active_by_ip:
                prev = active_by_ip.pop(assigned_ip)
                disconnect = next(
                    (e for e in disconnects.get(prev["session"], ()) if e["event_id"] == prev["disconnect_event_id"]), None
                )
                already_closed = disconnect is not None and _ev_time(disconnect) <= t
                prev["end"] = _ev_time(disconnect) if already_closed else t
                prev["closed_by"] = "VPN_DISCONNECT" if already_closed else "NEXT_VPN_CONNECT"
                prev["unclosed"] = not prev["disconnect_event_id"]
                leases.append(prev)
                if prev["unclosed"]:
                    unclosed_leases.append(prev)
            active_by_ip[assigned_ip] = {
                "assigned_ip": assigned_ip,
                "session": session,
                "user": user,
                "external_ip": ext_ip,
                "start": t,
                "end": None,
                "connect_event_id": ev["event_id"],
                "disconnect_event_id": None,
                "closed_by": None,
                "unclosed": False,
                "bytes_out": None,
                "duration_s": None,
            }
            same_session = [e for e in disconnects.get(session, ()) if _ev_time(e) >= t]
            if len(same_session) == 1:
                attach_disconnect(active_by_ip[assigned_ip], same_session[0])
        elif ev["type"] == "VPN_DISCONNECT":
            cur = active_by_ip.get(assigned_ip)
            if cur is not None and (not session or cur["session"] == session):
                cur["end"] = t
                cur["disconnect_event_id"] = ev["event_id"]
                cur["closed_by"] = "VPN_DISCONNECT"
                cur["bytes_out"] = ev["fields"].get("bytes_out")
                cur["duration_s"] = ev["fields"].get("duration_s")
                leases.append(active_by_ip.pop(assigned_ip))

    disconnect_by_id = {event["event_id"]: event for event in vpn_events if event["type"] == "VPN_DISCONNECT"}
    for cur in active_by_ip.values():
        if cur["disconnect_event_id"]:
            cur["end"] = _ev_time(disconnect_by_id[cur["disconnect_event_id"]])
            cur["closed_by"] = "VPN_DISCONNECT"
        else:
            cur["end"] = end_of_data
            cur["closed_by"] = "END_OF_DATA"
            cur["unclosed"] = True
            unclosed_leases.append(cur)
        leases.append(cur)

    leases.sort(key=lambda l: (l["start"], l["assigned_ip"]))
    return leases, unclosed_leases


def resolve_ip_at_time(
    ip_str: Optional[str],
    ts: Optional[datetime],
    leases: List[Dict[str, Any]],
    vpn_pool_cidrs: List[str],
) -> Optional[Dict[str, Any]]:
    """Resolve a VPN pool IP strictly within its active lease interval [start, end]."""
    if not ip_str or ts is None:
        return None
    if vpn_pool_cidrs and not _ip_in_cidrs(ip_str, vpn_pool_cidrs):
        return None
    t_utc = ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)
    for lease in leases:
        if lease["assigned_ip"] != ip_str:
            continue
        start = lease["start"]
        end = lease["end"]
        if start <= t_utc and (end is None or t_utc <= end):
            return lease
    return None


def build_entity_baselines(
    events: List[Dict[str, Any]],
    header_metadata: Dict[str, Any],
    admin_patterns=(),
) -> Dict[str, Any]:
    """Build robust per-user, per-service-account, per-flow, and per-source baselines."""
    distinct = [e for e in events if not e.get("is_duplicate")]

    user_devices: Dict[str, Counter] = defaultdict(Counter)
    user_geos: Dict[str, Counter] = defaultdict(Counter)
    user_subnets: Dict[str, Counter] = defaultdict(Counter)
    user_methods: Dict[str, Counter] = defaultdict(Counter)
    user_logon_types: Dict[str, Counter] = defaultdict(Counter)
    user_hosts: Dict[str, Counter] = defaultdict(Counter)
    user_hours: Dict[str, Counter] = defaultdict(Counter)
    user_workstations: Dict[str, Counter] = defaultdict(Counter)
    user_ips: Dict[str, Counter] = defaultdict(Counter)

    flow_days: Dict[Tuple[str, str], Set[str]] = defaultdict(set)
    flow_bytes: Dict[Tuple[str, str], List[int]] = defaultdict(list)
    flow_users: Dict[Tuple[str, str], Counter] = defaultdict(Counter)
    flow_jobs: Dict[Tuple[str, str], Counter] = defaultdict(Counter)

    source_host_times: Dict[Tuple[str, str], List[datetime]] = defaultdict(list)
    observed_users: Set[str] = set()
    observed_hosts: Set[str] = set()
    email_domains: Counter = Counter()

    for ev in distinct:
        dt = _ev_time(ev)
        f = ev["fields"]
        al = ev["aliases"]
        user = al.get("actor_user")
        src_ip = al.get("src_addr")
        dst = al.get("dst_addr")
        host = al.get("host")
        src = ev["source"]

        if user:
            observed_users.add(user)
            if f.get("device"):
                user_devices[user][str(f["device"])] += 1
            if f.get("geo"):
                user_geos[user][str(f["geo"])] += 1
            if src_ip:
                user_subnets[user][_subnet_24(src_ip)] += 1
                user_ips[user][src_ip] += 1
            if f.get("method") and ev["type"] in {"AUTH_SUCCESS", "SERVICE_INSTALL"}:
                user_methods[user][str(f["method"])] += 1
            if f.get("logon_type") is not None:
                user_logon_types[user][int(f["logon_type"])] += 1
            if host:
                user_hosts[user][host] += 1
                if host.upper().startswith("WS-"):
                    user_workstations[user][host] += 1
            if dt is not None:
                user_hours[user][dt.hour] += 1

        if host:
            observed_hosts.add(host)
            if dt is not None:
                source_host_times[(src, host)].append(dt)

        if src == "Proxy" and ev["type"] == "DATA_TRANSFER" and src_ip and dst:
            if dt is not None:
                flow_days[(src_ip, dst)].add(dt.strftime("%Y-%m-%d"))
            if isinstance(f.get("bytes_out"), int):
                flow_bytes[(src_ip, dst)].append(f["bytes_out"])
            if user:
                flow_users[(src_ip, dst)][user] += 1
            if f.get("job"):
                flow_jobs[(src_ip, dst)][str(f["job"])] += 1

        # Collect observed mail domains from legitimate SPF-pass inbound or internal messages
        for k in ("sender", "rcpt"):
            v = str(f.get(k) or "")
            if "@" in v and f.get("spf") == "pass":
                email_domains[v.split("@", 1)[1].lower()] += 1

    # Compute source-host inter-arrival medians for silence detection (R19)
    source_host_ia_median: Dict[Tuple[str, str], float] = {}
    for key, ts_list in source_host_times.items():
        if len(ts_list) < 3:
            continue
        ts_sorted = sorted(ts_list)
        gaps = [(ts_sorted[i + 1] - ts_sorted[i]).total_seconds() for i in range(len(ts_sorted) - 1)]
        pos_gaps = [g for g in gaps if g > 0]
        if pos_gaps:
            source_host_ia_median[key] = float(statistics.median(pos_gaps))

    corp_domains = set((header_metadata or {}).get("corporate_domains", []))
    if not corp_domains and email_domains:
        corp_domains.add(email_domains.most_common(1)[0][0])

    # Identify baseline nightly recurring backup flows (multi-day recurrence + high stable bytes)
    baseline_backup_dsts: Set[str] = set()
    flow_stats: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for key, days in flow_days.items():
        b_list = flow_bytes[key]
        med_b = float(statistics.median(b_list)) if b_list else 0.0
        is_recurring = len(days) >= 3 and (
            med_b >= 1_000_000_000 or "backup" in " ".join(flow_jobs[key].keys()).lower()
        )
        if is_recurring:
            baseline_backup_dsts.add(key[1])
        flow_stats[key] = {
            "distinct_days": len(days),
            "bytes_median": med_b,
            "count": len(b_list),
            "users": dict(flow_users[key]),
            "jobs": dict(flow_jobs[key]),
            "is_recurring_backup": is_recurring,
        }

    # Build primary known workstation/IP/device/geo/method per user
    user_primary: Dict[str, Dict[str, Any]] = {}
    for u in observed_users:
        user_primary[u] = {
            "devices": user_devices[u],
            "geos": user_geos[u],
            "subnets": user_subnets[u],
            "methods": user_methods[u],
            "logon_types": user_logon_types[u],
            "hosts": user_hosts[u],
            "hours": user_hours[u],
            "workstations": user_workstations[u],
            "ips": user_ips[u],
            "is_service_account": u.lower().startswith("svc-"),
        }

    # Identify dominant admin workstation IP (for non-DC remote service install comparison)
    admin_ips: Set[str] = set()
    from fnmatch import fnmatchcase
    servers = defaultdict(set)
    for row in distinct:
        fields = row["fields"]
        host = fields.get("host", "")
        if (row["type"] == "AUTH_SUCCESS" and fields.get("method") == "Kerberos"
                and host and not host.upper().startswith(("WS-", "LAPTOP", "DESKTOP"))):
            servers[fields.get("user"), fields.get("src_ip")].add(host)
    for user, ips in user_ips.items():
        if not ips or user.lower().startswith("svc-"):
            continue
        ip, count = ips.most_common(1)[0]
        if count > sum(ips.values()) / 2 and (len(servers[user, ip]) >= 3 or
                any(fnmatchcase(user.lower(), pattern.lower()) for pattern in admin_patterns)):
            admin_ips.add(ip)

    return {
        "observed_users": observed_users,
        "observed_hosts": observed_hosts,
        "corporate_domains": sorted(corp_domains),
        "dc_hosts": set((header_metadata or {}).get("dc_hosts", [])),
        "vpn_pool_cidrs": (header_metadata or {}).get("vpn_pool_cidrs", []),
        "internal_cidrs": (header_metadata or {}).get("internal_cidrs", []),
        "user_baselines": user_primary,
        "admin_workstation_ips": admin_ips,
        "flow_stats": flow_stats,
        "baseline_backup_dsts": baseline_backup_dsts,
        "source_host_ia_median": source_host_ia_median,
    }


# ---------------------------------------------------------------------------
# WI-08: Approved Change / Context Explanation Engine
# ---------------------------------------------------------------------------

_IPV4_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
_HOST_RE = re.compile(r"\b((?:SRV|WS|VPN|GW)-[A-Z0-9-]+)\b", re.IGNORECASE)
_DATE_RANGE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})\s*-\s*(\d{2}:\d{2})")
_DATE_TIME_RE = re.compile(r"(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})")
_DATE_ONLY_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_CTX_KEYWORDS = (
    "scan", "vuln", "patching", "patch", "psexec", "travel", "travelling",
    "traveling", "vpn", "remote", "maintenance", "backup", "rotation",
)


def parse_approved_contexts(
    events: List[Dict[str, Any]],
    observed_users: Set[str],
) -> List[Dict[str, Any]]:
    """Parse ITSM TICKET_CREATED summaries into structured ApprovedContext records."""
    contexts: List[Dict[str, Any]] = []
    for ev in events:
        if ev.get("is_duplicate"):
            continue
        if ev["source"] != "ITSM" or ev["type"] != "TICKET_CREATED":
            continue
        f = ev["fields"]
        ticket_id = str(f.get("id") or "")
        summary = str(f.get("summary") or "")
        if not ticket_id or not summary:
            continue
        low_sum = summary.lower()
        # Only parse approved change / travel / maintenance tickets (not incident alerts like INC-*)
        if not (
            ticket_id.upper().startswith(("CHG-", "HR-", "MAINT-"))
            or any(w in low_sum for w in ("approved", "travelling", "traveling", "patching", "vuln scan", "change"))
        ):
            continue

        source_ips = _IPV4_RE.findall(summary)
        hosts = sorted({h.upper() for h in _HOST_RE.findall(summary)})

        accounts: List[str] = []
        # Explicit 'acct <name>' capture
        for m_acct in re.finditer(r"\bacct\s+([A-Za-z0-9._-]+)", summary, re.IGNORECASE):
            accounts.append(m_acct.group(1).lower())
        # Known users mentioned in summary
        for u in observed_users:
            if re.search(rf"\b{re.escape(u)}\b", summary, re.IGNORECASE):
                if u.lower() not in accounts:
                    accounts.append(u.lower())

        win_start: Optional[datetime] = None
        win_end: Optional[datetime] = None
        m_range = _DATE_RANGE_RE.search(summary)
        if m_range:
            d_str, t1, t2 = m_range.groups()
            win_start = datetime.fromisoformat(f"{d_str}T{t1}:00+00:00")
            win_end = datetime.fromisoformat(f"{d_str}T{t2}:00+00:00")
        else:
            m_dt = _DATE_TIME_RE.search(summary)
            if m_dt:
                d_str, t1 = m_dt.groups()
                win_start = datetime.fromisoformat(f"{d_str}T{t1}:00+00:00")
                win_end = win_start + timedelta(hours=1)
            else:
                m_d = _DATE_ONLY_RE.search(summary)
                if m_d:
                    d_str = m_d.group(1)
                    win_start = datetime.fromisoformat(f"{d_str}T00:00:00+00:00")
                    win_end = datetime.fromisoformat(f"{d_str}T23:59:59+00:00")

        kws = [kw for kw in _CTX_KEYWORDS if kw in low_sum]
        # Map related keywords so PsExec service matches SERVICE_INSTALL, scan matches NetFlow/AUTH, etc.
        expanded_kws = set(kws)
        if "psexec" in expanded_kws or "patch" in expanded_kws or "patching" in expanded_kws:
            expanded_kws.update({"psexesvc", "patching", "service_install", "system_restart"})
        if "scan" in expanded_kws or "vuln" in expanded_kws:
            expanded_kws.update({"scan", "net_conn", "auth_success", "auth_failure"})
        if "travel" in expanded_kws or "travelling" in expanded_kws or "traveling" in expanded_kws:
            expanded_kws.update({"travel", "vpn_connect", "auth_success", "remote"})

        contexts.append(
            {
                "ticket_id": ticket_id,
                "event_id": ev["event_id"],
                "requester": str(f.get("requester") or f.get("reporter") or ""),
                "accounts": sorted(set(accounts)),
                "source_ips": sorted(set(source_ips)),
                "hosts": hosts,
                "window_start": win_start,
                "window_end": win_end,
                "keywords": sorted(expanded_kws),
                "raw_summary": summary,
            }
        )
    return contexts


def match_approved_context(
    ev: Dict[str, Any],
    contexts: List[Dict[str, Any]],
    *,
    min_matching_attributes: int = 3,
) -> Optional[Dict[str, Any]]:
    """Return matching approved context ONLY if >= min_matching_attributes match.

    Attributes checked:
      1. time_window
      2. source_ip
      3. account
      4. host
      5. behaviour_keyword

    A time-only match NEVER explains an event (WI-08).
    """
    dt = _ev_time(ev)
    src_ip = ev["aliases"].get("src_addr") or ""
    user = (ev["aliases"].get("actor_user") or "").lower()
    host = (ev["aliases"].get("host") or "").upper()
    ev_type_low = (ev.get("type") or "").lower()
    ev_blob = " ".join(
        str(ev["fields"].get(k) or "") for k in ("service", "reason", "summary", "process", "message")
    ).lower() + f" {ev_type_low}"

    best_match: Optional[Dict[str, Any]] = None
    for ctx in contexts:
        matched: List[str] = []
        if dt is not None and ctx["window_start"] and ctx["window_end"]:
            if ctx["window_start"] <= dt <= ctx["window_end"]:
                matched.append("time_window")
        if src_ip and src_ip in ctx["source_ips"]:
            matched.append("source_ip")
        if user and user in ctx["accounts"]:
            matched.append("account")
        if host and host in ctx["hosts"]:
            matched.append("host")
        if ctx["keywords"] and any(kw in ev_blob for kw in ctx["keywords"]):
            matched.append("behaviour_keyword")

        if len(matched) >= min_matching_attributes:
            if best_match is None or len(matched) > len(best_match["matched_attributes"]):
                best_match = {
                    "ticket_id": ctx["ticket_id"],
                    "ticket_event_id": ctx["event_id"],
                    "matched_attributes": matched,
                    "raw_summary": ctx["raw_summary"],
                }
    return best_match

def trusted_identity_baselines(events, suspicious_ips, mfa_activity):
    """Profile successful IDP sign-ins before a user's suspicious activity."""
    cutoffs = {}
    for event in events:
        if event["source"] != "IDP":
            continue
        aliases = event["aliases"]
        user = aliases.get("actor_user")
        if user and aliases.get("src_addr") in suspicious_ips:
            dt = _ev_time(event)
            cutoffs[user] = min(dt, cutoffs.get(user, dt))
    for event in mfa_activity:
        if user := event["aliases"].get("actor_user"):
            dt = _ev_time(event)
            cutoffs[user] = min(dt, cutoffs.get(user, dt))
    result = defaultdict(lambda: {"devices": Counter(), "geos": Counter()})
    for event in events:
        if event["source"] != "IDP" or event["type"] != "AUTH_SUCCESS":
            continue
        aliases = event["aliases"]
        user, ip = aliases.get("actor_user"), aliases.get("src_addr")
        if not user or not ip or ip in suspicious_ips or (user in cutoffs and _ev_time(event) >= cutoffs[user]):
            continue
        for field, key in (("device", "devices"), ("geo", "geos")):
            if value := event["fields"].get(field):
                result[user][key][str(value)] += 1
    return result
