"""Conservative behavioral leads for logs that use alternate vocabularies."""

from collections import Counter, defaultdict
from datetime import timedelta
from ipaddress import ip_address
from pathlib import PureWindowsPath
from urllib.parse import urlsplit
import re

from app.services.detection_rules_service import _ev_time, cadence_stats


def _number(value):
    try:
        return int(value or 0)
    except (ValueError, TypeError):
        return 0


def _external(value, internal_networks):
    try:
        address = ip_address(value)
    except ValueError:
        return False
    return not (address.is_loopback or address.is_link_local or address.is_multicast or
                address.is_unspecified or any(address in network for network in internal_networks))


def _destination_domain(event):
    try:
        return (urlsplit(str(event["fields"].get("url") or "")).hostname or "").lower()
    except ValueError:
        return ""


def _detect_patterns(events, covered, header, min_transfer_bytes):
    from ipaddress import ip_network

    internal = [ip_network(cidr, strict=False) for cidr in (
        header.get("internal_cidrs") or ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]
    )]
    network = defaultdict(list)
    auth = defaultdict(list)
    pushes = defaultdict(list)
    logins = defaultdict(list)
    renames = defaultdict(list)
    accounts = {}
    off_hours = defaultdict(list)
    backup_days = defaultdict(set)
    dns = defaultdict(list)
    hours = header.get("business_hours")
    for event in events:
        if event["event_id"] in covered or "IMPLAUSIBLE_TIMESTAMP" in event.get("quality_flags", []):
            continue
        fields, aliases = event["fields"], event["aliases"]
        src, dst, user = (aliases.get(key) for key in ("src_addr", "dst_addr", "actor_user"))
        typ = event["type"].lower()
        result = str(fields.get("result") or fields.get("outcome") or "").lower()
        dt = _ev_time(event)
        if typ == "backup_job" and str(fields.get("status")).lower() in {"ok", "success", "completed"}:
            domain = str(fields.get("dest") or fields.get("destination") or "").lower()
            if domain:
                backup_days[domain].add(dt.date())
        if typ in {"dns_query", "dns_q"} and src:
            name = str(fields.get("query") or fields.get("qname") or "").lower().rstrip(".")
            if name:
                dns[src, name].append(event)
        if src and dst and _external(dst, internal):
            network[src, dst].append(event)
        if typ in {"auth_failure", "auth_success", "win_logon", "sso_signin"} and src and user:
            if typ == "auth_failure" or result in {"fail", "failed", "failure", "denied"}:
                auth[src].append(event)
            elif typ == "auth_success" or result == "success":
                logins[user].append(event)
                if hours:
                    local = dt + timedelta(minutes=hours["utc_offset_minutes"])
                    minute = local.hour * 60 + local.minute
                    if not hours["start_minute"] <= minute < hours["end_minute"]:
                        off_hours[user, src].append(event)
        if typ == "mfa_push" and user and src:
            pushes[user, src].append(event)
        if typ == "account_created" and user:
            accounts[str(fields.get("target_user") or user)] = event
        group = str(fields.get("group") or fields.get("group_name") or "")
        if typ in {"group_add", "group_member_added"} and (target := str(fields.get("target_user") or user)) in accounts and re.search(
            r"admin|privileg|backup operators", group, re.I
        ) and dt - _ev_time(accounts[target]) <= timedelta(hours=1):
            yield "New account added to a privileged group", [accounts[target], event], None
        cmd = str(fields.get("cmd") or fields.get("command_line") or fields.get("cmdline") or "")
        if typ in {"log_cleared", "tamper"} or re.search(
            r"wevtutil\s+(?:cl|clear-log)\b|vssadmin\s+delete\s+shadows|DisableRealtimeMonitoring(?:\s+\$?true|=1)",
            cmd + " " + str(fields.get("change") or ""), re.I,
        ):
            yield "Log, snapshot, or protection change", [event], None
        if typ == "file_rename":
            old = PureWindowsPath(str(fields.get("old") or fields.get("old_path") or fields.get("path") or "")).suffix.lower()
            new = PureWindowsPath(str(fields.get("new") or fields.get("new_path") or fields.get("newname") or "")).suffix.lower()
            if new and new != old and (src or aliases.get("host") or user):
                renames[src or aliases.get("host") or user, new].append(event)

    destinations = Counter(dst for _, dst in network)
    for (src, dst), group in network.items():
        gaps = [(_ev_time(b) - _ev_time(a)).total_seconds() for a, b in zip(group, group[1:])]
        cadence, jitter = cadence_stats(gaps)
        chunks = [event for event in group if _number(event["fields"].get("bytes_out")) >= 1_000_000]
        if destinations[dst] <= 2 and len(chunks) >= 8 and sum(
            _number(event["fields"].get("bytes_out")) for event in chunks
        ) >= min_transfer_bytes:
            days = Counter(_ev_time(event).date() for event in chunks)
            domains = {_destination_domain(event) for event in chunks}
            if len(days) >= 3 and len(set(days.values())) == 1 and len(domains) == 1:
                domain = next(iter(domains))
                if days.keys() <= backup_days.get(domain, set()):
                    yield "Recurring outbound backup transfers", chunks, (
                        f"Daily successful backup jobs to {domain}", ("daily recurrence", "destination", "successful backup records"),
                    )
                    continue
            yield "Large chunked outbound transfer", chunks, None
        elif len(group) >= 12 and 15 <= cadence <= 3600:
            signatures = {
                tuple(e["fields"].get(k) for k in ("url", "ua", "bytes_in", "bytes_out", "status"))
                for e in group
            }
            span = _ev_time(group[-1]) - _ev_time(group[0])
            if jitter < .005 and span >= timedelta(days=2) and len(signatures) == 1:
                url, agent, incoming, outgoing, status = next(iter(signatures))
                if url and agent and 0 < _number(outgoing) <= 4096 and 0 < _number(incoming) <= 4096 and _number(status) == 200:
                    yield "Stable scheduled web checks", group, (
                        "A fixed schedule and identical small successful exchanges recur over multiple days.",
                        ("fixed cadence", "stable endpoint and agent", "constant small payloads"),
                    )
            elif .01 <= jitter <= .20 and len({e["fields"].get("url") for e in group}) == 1:
                domain = _destination_domain(group[0])
                start = _ev_time(group[0]) - timedelta(minutes=5)
                end = _ev_time(group[-1]) + timedelta(minutes=5)
                queries = [e for e in dns.get((src, domain), ()) if start <= _ev_time(e) <= end]
                if destinations[dst] <= 2:
                    yield "Periodic outbound connections", group + queries, None

    for source, failures in auth.items():
        users = Counter(event["aliases"]["actor_user"] for event in failures)
        if len(users) >= 8 and max(users.values()) <= 3:
            first, last = _ev_time(failures[0]), _ev_time(failures[-1])
            successes = [
                e for user in users for e in logins[user] if e["aliases"].get("src_addr") == source
                and first <= _ev_time(e) <= last + timedelta(hours=6)
            ]
            yield "Authentication failures across many accounts", failures + successes, None
    for (user, src), attempts in pushes.items():
        for login in logins[user]:
            if login["aliases"].get("src_addr") == src:
                burst = [e for e in attempts if timedelta(0) <= _ev_time(login) - _ev_time(e) <= timedelta(minutes=15)]
                if len(burst) >= 4:
                    yield "MFA push burst followed by successful authentication", burst + [login], None
                    break
    for group in logins.values():
        for first, second in zip(group, group[1:]):
            if _ev_time(second) - _ev_time(first) > timedelta(minutes=30):
                continue
            a, b = first["fields"], second["fields"]
            if any(a.get(key) and b.get(key) and a[key] != b[key] for key in ("geo", "asn")):
                yield "Rapid change in authentication geography or network", [first, second], None
    for group in off_hours.values():
        if len(group) >= 4:
            yield "Repeated authentication outside business hours", group, None
    for group in renames.values():
        if len(group) >= 10 and _ev_time(group[-1]) - _ev_time(group[0]) <= timedelta(hours=1):
            yield "Bulk renames to a new extension", group, None

_PATTERN_RISK = {
    "Periodic outbound connections": ("HIGH", "Command and Control", "T1071.001"),
    "Large chunked outbound transfer": ("HIGH", "Exfiltration", "T1567"),
    "Bulk renames to a new extension": ("HIGH", "Impact", "T1486"),
    "New account added to a privileged group": ("HIGH", "Privilege Escalation", "T1098"),
    "Log, snapshot, or protection change": ("HIGH", "Defense Evasion", "T1070.001"),
    "Authentication failures across many accounts": ("MEDIUM", "Credential Access", "T1110.003"),
    "MFA push burst followed by successful authentication": ("HIGH", "Credential Access", "T1621"),
    "Rapid change in authentication geography or network": ("MEDIUM", "Initial Access", "T1078"),
    "Repeated authentication outside business hours": ("LOW", "Initial Access", "T1078"),
}


def detect_generic(events, covered, header, min_transfer_mb=1000):
    for title, group, context in _detect_patterns(events, covered, header, min_transfer_mb * 1_000_000):
        severity, tactic, technique = ("INFO", "", "") if context else _PATTERN_RISK[title]
        if title == "Log, snapshot, or protection change":
            fields = group[0]["fields"]
            command = str(fields.get("cmdline") or fields.get("cmd") or fields.get("command_line") or "").lower()
            if "vssadmin" in command:
                tactic, technique = "Impact", "T1490"
            elif "disablerealtimemonitoring" in command or fields.get("change"):
                technique = "T1562.001"
        entities = {
            name: sorted({e["aliases"][key] for e in group if e["aliases"].get(key)})
            for name, key in (("actor_ips", "src_addr"), ("destination_ips", "dst_addr"),
                              ("users", "actor_user"), ("hosts", "host"))
        }
        if title == "New account added to a privileged group":
            entities["users"] = sorted({str(e["fields"].get("target_user") or e["aliases"].get("actor_user"))
                                       for e in group if e["fields"].get("target_user") or e["aliases"].get("actor_user")})
        entities["domains"] = sorted({domain for e in group if (domain := _destination_domain(e)) and not _is_address(domain)})
        entities["ips"] = sorted(set(entities["actor_ips"] + entities["destination_ips"]))
        total = sum(_number(e["fields"].get("bytes_out")) for e in group)
        details = [
            f"{name}: {', '.join(values)}" for key, name in (
                ("actor_ips", "Sources"), ("destination_ips", "Destinations"), ("domains", "Domains"),
                ("users", "Accounts"), ("hosts", "Hosts"),
            ) if (values := entities[key])
        ]
        if total:
            details.append(f"Outbound volume: {total:,} bytes ({total / 1e9:.2f} GB)")
        yield {
            "title": title, "events": group, "context": context, "severity": severity, "tactic": tactic,
            "technique": technique, "entities": entities, "metrics": {"bytes_out": total},
            "rationale": f"{title} across {len(group)} records." + (" " + ". ".join(details) + "." if details else ""),
        }


def _is_address(value):
    try:
        ip_address(value)
        return True
    except ValueError:
        return False
