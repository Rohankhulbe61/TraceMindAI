"""Corroborate operational context and detection leads in mapped audit streams."""

from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import PureWindowsPath
from ipaddress import ip_address, ip_network
import re
from urllib.parse import urlsplit


def _time(event):
    return event.get("ts_corrected_utc") or event["ts_utc"]


def _url_host(value):
    try:
        return (urlsplit(str(value or "")).hostname or "").lower()
    except ValueError:
        return ""


def _when(value):
    try:
        dt = datetime.fromisoformat(str(value))
        return dt if dt.tzinfo else None
    except ValueError:
        return None


def approved_activity(events):
    """Match explicit ticket windows with scoped identities and permitted activity."""
    tickets = [e for e in events if e["type"] == "TICKET_CREATED" and e["fields"].get("approved_by")]
    matched = set()
    for ticket in tickets:
        fields = ticket["fields"]
        scope = str(fields.get("summary") or "").lower()
        start, end = (_when(fields.get(key)) for key in ("window_start", "window_end"))
        if not start or not end or start >= end:
            continue
        ips = set(re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", scope))
        hosts = set(re.findall(r"\bdomain\s+([\w.-]+)", scope))
        paths = re.findall(r"\\\\[^\s,]+", scope)
        accounts = set(re.findall(r"(?:\bby\s+|\badmin\s+|\b)(svc-[\w-]+|[a-z]+\.[a-z]+)\b", scope))
        in_window = [e for e in events if start <= _time(e) <= end]
        familiar_clients = {
            (e["aliases"].get("actor_user"), e["aliases"].get("src_addr"))
            for e in events if e["source"] == "IDP" and e["type"] == "AUTH_SUCCESS"
            and _time(e) < start
        } if "password rotation" in scope else set()
        patch_hosts = {
            ((e["aliases"].get("actor_user") or "").lower(), e["aliases"].get("host"))
            for e in in_window if e["type"] == "SERVICE_INSTALL" and re.search(
                r"\bmsiexec(?:\.exe)?\b|\bwusa(?:\.exe)?\b", str(e["fields"].get("cmdline") or ""), re.I
            )
        }
        travel_logins = defaultdict(list)
        for e in in_window:
            if e["type"] == "VPN_CONNECT":
                key = ((e["aliases"].get("actor_user") or "").lower(), e["aliases"].get("src_addr"))
                travel_logins[key].append(e)
        travel_sessions = {
            e["event_id"]: [vpn for vpn in travel_logins[
                (e["aliases"].get("actor_user", "").lower(), e["aliases"].get("src_addr"))
            ] if timedelta(0) <= _time(e) - _time(vpn) <= timedelta(minutes=10)]
            for e in in_window if e["type"] == "AUTH_SUCCESS" and e["source"] == "IDP"
            and e["aliases"].get("actor_user") and e["fields"].get("geo")
        }
        travel_ids = {eid for eid, sessions in travel_sessions.items() if sessions}
        travel_ids.update(e["event_id"] for sessions in travel_sessions.values() for e in sessions)
        groups = defaultdict(list)
        for event in in_window:
            if event["event_id"] in matched:
                continue
            aliases, typ, attrs = event["aliases"], event["type"], event["fields"]
            user, host, ip = (aliases.get(key) for key in ("actor_user", "host", "src_addr"))
            user = (user or "").lower()
            if ("penetration test" in scope or "vulnerability scan" in scope) and ip in ips and (
                typ in {"AUTH_FAILURE", "LDAP_QUERY"} or (typ == "AUTH_SUCCESS" and user in accounts)
            ):
                groups["Approved security assessment", ("ticket window", "source IP", "assessment activity")].append(event)
            elif "password rotation" in scope and event["source"] == "IDP" and typ == "AUTH_FAILURE" and (
                attrs.get("reason") in {"bad_password", "password_expired"} and
                (aliases.get("actor_user"), ip) in familiar_clients
            ):
                groups["Password rotation on an established client", ("ticket window", "credential error", "previous successful account and client")].append(event)
            elif "rollout" in scope and typ == "HTTP_REQUEST" and ip in ips and _url_host(attrs.get("url")) in hosts:
                groups["Approved software rollout", ("ticket window", "source IP", "destination domain")].append(event)
            elif "patch window" in scope and user in accounts and (user, host) in patch_hosts and (
                (typ == "SERVICE_INSTALL" and re.search(r"\b(?:msiexec|wusa)(?:\.exe)?\b", str(attrs.get("cmdline") or ""), re.I))
                or (typ == "AUTH_SUCCESS" and str(attrs.get("logon_type")) == "3")
            ):
                groups["Approved patch deployment", ("ticket window", "service account", "corroborated patch host")].append(event)
            elif typ == "FILE_COPY" and user in accounts and any(
                str(attrs.get("path") or "").lower().startswith(path.rstrip("\\") + "\\") for path in paths
            ):
                groups["Approved file export", ("ticket window", "account", "export path")].append(event)
            elif "travel" in scope and user in accounts and event["event_id"] in travel_ids:
                groups["Approved travel authentication", ("ticket window", "account", "matching VPN and sign-in")].append(event)
        for (title, attributes), group in groups.items():
            matched.update(e["event_id"] for e in group)
            yield title, str(fields.get("id") or ticket["event_id"]), attributes, group


def mapped_activity(events, leases, corporate_domains, flagged_ips, header):
    """Emit leads where normalized telemetry supplies explicit cross-record evidence."""
    by_type = defaultdict(list)
    for event in events:
        by_type[event["type"]].append(event)

    def same_actor(a, b):
        return bool(a["aliases"].get("actor_user")) and all(
            a["aliases"].get(key) == b["aliases"].get(key) for key in ("actor_user", "src_addr")
        )

    def since(a, b, hours):
        return timedelta(0) <= _time(b) - _time(a) <= timedelta(hours=hours)

    for mail in by_type["MAIL_INBOUND"]:
        fields = mail["fields"]
        recipient = str(fields.get("rcpt") or "").lower().partition("@")[0]
        sender_domain = str(fields.get("sender") or "").lower().rpartition("@")[2]
        url = str(fields.get("url") or "")
        if not recipient or not sender_domain or sender_domain in corporate_domains or not re.search(
            r"(?:^|[/._-])(?:login|sso|signin)(?:$|[/._?-])", url, re.I
        ):
            continue
        clicks = [e for e in by_type["URL_ALLOW"] if e["fields"].get("url") == url
                  and (e["aliases"].get("actor_user") or "").lower() == recipient and since(mail, e, 2)]
        if clicks:
            web = [
                e for e in by_type["HTTP_REQUEST"] if e["fields"].get("url") == url
                and (e["aliases"].get("actor_user") or "").lower() == recipient
                and any(abs(_time(e) - _time(click)) <= timedelta(minutes=5) for click in clicks)
            ]
            clients = {e["aliases"].get("src_addr") for e in web if e["aliases"].get("src_addr")}
            dns = [
                e for e in by_type["DNS_QUERY"] if e["fields"].get("query") == _url_host(url)
                and e["aliases"].get("src_addr") in clients
                and any(abs(_time(e) - _time(request)) <= timedelta(minutes=5) for request in web)
            ]
            yield "External sign-in link delivered and opened", [mail, *clicks, *web, *dns], "Mail and click telemetry agree on recipient, URL, and timing."

    for grant in by_type["APP_CONSENT_GRANTED"]:
        target = str(grant["fields"].get("target") or "").lower()
        if "mail.read" not in target and "files.readwrite" not in target:
            continue
        following = [e for e in by_type["MAILBOX_ACCESS"] if same_actor(grant, e) and since(grant, e, 2)]
        if following:
            yield "Broad application consent followed by mailbox access", [grant], "A new grant includes sensitive scopes and the same actor and client subsequently accessed mail."
            closures = [
                e for e in by_type["ALERT_AUTO_CLOSED"] if "CONSENT" in str(e["fields"].get("rule")).upper()
                and e["fields"].get("entity") == grant["aliases"].get("actor_user") and since(grant, e, 1)
            ]
            if closures:
                yield "Corroborated consent alert automatically closed", closures, "Cloud audit and the closure cite the same account and consent activity."
            yield "Mailbox access after application consent", following, "Mailbox access shares the grant actor, client address, and time window."
        rules = [e for e in by_type["MAIL_RULE"] if same_actor(grant, e) and since(grant, e, 2)
                 and re.search(r"\bfwd:|\bmove\b.*\b(?:invoice|payment|remit)", str(e["fields"].get("target") or ""), re.I)]
        if rules:
            yield "Mail forwarding or concealment rule", rules, "New forwarding or finance-mail move rules followed broad application consent."

    for lease in leases:
        assigned, start, end = lease.get("assigned_ip"), lease.get("start"), lease.get("end")
        if not assigned or not start:
            continue
        def during(event):
            return event["aliases"].get("src_addr") == assigned and _time(event) >= start and (
                _time(event) <= end if end else _time(event) - start <= timedelta(hours=12)
            )
        queries = [e for e in by_type["LDAP_QUERY"] if during(e) and str(e["fields"].get("returned") or "").isdigit()
                   and int(e["fields"]["returned"]) >= 100]
        if len(queries) >= 5:
            yield "Bulk directory enumeration through a VPN lease", queries, "Repeated high-result directory queries share the leased address and session window."

    for logon in by_type["AUTH_SUCCESS"]:
        aliases = logon["aliases"]
        if logon["source"] != "Windows-Security" or str(logon["fields"].get("logon_type")) != "10":
            continue
        flagged_lease = next((
            lease for lease in leases if lease["external_ip"] in flagged_ips
            and aliases.get("src_addr") == lease["assigned_ip"]
            and aliases.get("actor_user") != lease["user"]
            and timedelta(0) <= _time(logon) - lease["start"] <= timedelta(hours=24)
        ), None)
        if not flagged_lease or not aliases.get("host") or not aliases.get("actor_user"):
            continue
        dumps = [
            e for e in by_type["LSASS_ACCESS"] if e["aliases"].get("host") == aliases["host"]
            and e["aliases"].get("actor_user") == aliases["actor_user"] and since(logon, e, 1)
        ]
        if dumps:
            tools = [
                e for e in by_type["PROCESS_START"] if e["aliases"].get("host") == aliases["host"]
                and e["aliases"].get("actor_user") == aliases["actor_user"] and since(logon, e, 1 / 6)
            ]
            yield "Remote host logon followed by credential process activity", [logon, *tools], (
                "The endpoint account and host match later credential-process access. "
                "The source address had a prior flagged lease and may have been reassigned."
            )

    for event in by_type["FILE_READ"]:
        name = PureWindowsPath(str(event["fields"].get("path") or "")).name
        if not re.search(r"^(?:secrets?(?:[._-]|$)|\.env(?:\.|$)|id_(?:rsa|ed25519)(?:\.|$)|ci[-_.]config)", name, re.I):
            continue
        aliases = event["aliases"]
        if any(
            lease["external_ip"] in flagged_ips and lease["assigned_ip"] == aliases.get("src_addr")
            and lease["user"] == aliases.get("actor_user")
            and timedelta(0) <= _time(event) - lease["start"] <= timedelta(hours=24)
            for lease in leases
        ):
            yield "Credential-named file read by an account with a flagged VPN session", [event], (
                f"The account accessed {name} from the same pool address as its flagged session. "
                "The pool address alone does not establish session attribution."
            )

    servers = [ip_network(cidr, strict=False) for cidr in header.get("server_cidrs", ())]
    privileged = {
        e["fields"].get("actor") for e in by_type["GROUP_ADD"]
        if re.search(r"admin|privileg", str(e["fields"].get("group") or ""), re.I)
    }
    dc_hosts = {str(host).upper() for host in header.get("dc_hosts", ())}
    for event in by_type["AUTH_SUCCESS"]:
        aliases, fields = event["aliases"], event["fields"]
        if (event["source"] != "Windows-Security" or str(fields.get("logon_type")) != "3"
                or str(fields.get("auth") or fields.get("method") or "").upper() != "NTLM"
                or not aliases.get("actor_user") or aliases["actor_user"] not in privileged
                or (aliases.get("host") or "").upper() not in dc_hosts):
            continue
        try:
            address = ip_address(aliases.get("src_addr"))
        except ValueError:
            continue
        if any(address in network for network in servers):
            yield "Privileged NTLM network logon from a server to a domain controller", [event], (
                "The account performed privileged group administration and then used NTLM from the server network to the domain controller."
            )

    for event in by_type["LSASS_ACCESS"]:
        fields = event["fields"]
        if re.search(r"\blsass(?:\.exe)?\b", str(fields.get("target") or ""), re.I) and re.search(
            r"\bminidump\b|\bprocdump(?:\.exe)?\b", str(fields.get("cmdline") or ""), re.I
        ):
            yield "Credential process dump telemetry", [event], "Endpoint telemetry names the credential process and a memory dump operation."
            closures = [e for e in by_type["ALERT_AUTO_CLOSED"] if str(e["fields"].get("rule")).upper() == "LSASS_ACCESS"
                        and e["fields"].get("entity") == event["aliases"].get("host") and since(event, e, 1)]
            if closures:
                yield "Corroborated endpoint alert automatically closed", closures, "An automated closure cites the same host and alert type as independent endpoint telemetry."

    persistence = [e for e in by_type["SERVICE_INSTALL"] + by_type["PROCESS_START"]
                   if re.search(r"\bschtasks(?:\.exe)?\b.*\b(?:onlogon|onstart)\b|\b__EventFilter\b.*\bCREATE\b",
                                str(e["fields"].get("cmdline") or ""), re.I)]
    if persistence:
        yield "Logon-triggered or event-triggered persistence", persistence, "Endpoint telemetry shows creation of a logon task or permanent event filter."
    archives = [e for e in by_type["FILE_CREATE"] if PureWindowsPath(str(e["fields"].get("path") or "")).suffix.lower()
                in {".rar", ".7z", ".zip"} and str(e["fields"].get("bytes") or "").isdigit()
                and int(e["fields"]["bytes"]) >= 100_000_000]
    for archive in archives:
        path = str(archive["fields"]["path"]).lower()
        creators = [e for e in by_type["PROCESS_START"] if since(e, archive, 2)
                    and e["aliases"].get("host") == archive["aliases"].get("host")
                    and e["aliases"].get("actor_user") == archive["aliases"].get("actor_user")
                    and path in str(e["fields"].get("cmdline") or "").lower()]
        if creators:
            yield "Large archives written after compression", [*creators, archive], "Compression process and large archive write share host, account, and output path."
    staging_actors = {e["aliases"].get("actor_user") for e in archives}
    copies = [e for e in by_type["FILE_COPY"] if e["aliases"].get("actor_user") in staging_actors
              and str(e["fields"].get("bytes") or "").isdigit() and int(e["fields"]["bytes"]) >= 1_000_000_000]
    if copies:
        yield "Bulk share copies linked to an archive-staging account", copies, "Large share transfers use an account observed creating large archives."
    disabled = [e for e in by_type["BACKUP_JOB"] if e["fields"].get("status") == "disabled_by_user"]
    if disabled:
        yield "Backup job disabled by a user", disabled, "Backup job audit records explicitly attribute disabling to a user."
