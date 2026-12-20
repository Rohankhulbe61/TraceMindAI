import random, datetime as dt, re, json
from datetime import timedelta as td, timezone

import argparse, os

parser = argparse.ArgumentParser()
parser.add_argument("--seed", type=int, default=20261219)
parser.add_argument("--out-dir", default=os.environ.get("OUT_DIR", os.path.dirname(os.path.abspath(__file__))))
args = parser.parse_args()
seed = args.seed
R = random.Random(seed)
BASE = dt.datetime(2026, 11, 30, tzinfo=timezone.utc)
END = dt.datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)

def T(d, hms):
    h, m, s = map(int, hms.split(':'))
    return BASE + td(days=d, hours=h, minutes=m, seconds=s)

EV = []
def add(t, source, etype, sev, msg, label="BG", stage="", note="", **f):
    EV.append(dict(t=t, source=source, type=etype, sev=sev, msg=msg, f=f,
                   label=label, stage=stage, note=note, seq=len(EV)))
def mal(*a, **k):  return add(*a, label="MAL", **k)
def dec(*a, **k):  return add(*a, label="DECOY", **k)
def ctx(*a, **k):  return add(*a, label="CTX", **k)

USERS = {
 "finance.user": ("WS-FIN-014", "10.20.14.14", "fin"),
 "a.kowalski":   ("WS-FIN-009", "10.20.14.9",  "fin"),
 "d.ivanov":     ("WS-FIN-011", "10.20.14.11", "fin"),
 "t.nguyen":     ("WS-AP-005",  "10.20.14.5",  "fin"),
 "r.patel":      ("WS-EXEC-003","10.20.11.3",  "exec"),
 "j.smith":      ("WS-HR-022",  "10.20.12.22", "hr"),
 "m.chen":       ("WS-DEV-031", "10.20.31.31", "dev"),
 "l.okafor":     ("WS-LEG-002", "10.20.15.2",  "leg"),
}
PROC = {"fin": ["excel.exe","outlook.exe","chrome.exe","erp-client.exe"],
        "exec":["outlook.exe","powerpnt.exe","teams.exe","chrome.exe"],
        "hr":  ["excel.exe","outlook.exe","acrobat.exe","chrome.exe"],
        "dev": ["code.exe","git.exe","docker.exe","chrome.exe","powershell.exe"],
        "leg": ["winword.exe","outlook.exe","acrobat.exe","chrome.exe"]}
PATHS = {"fin": [r"\\SRV-FILE-01\Finance\AP\ledger-2026Q4.xlsx", r"\\SRV-FILE-01\Finance\AP\vendor-master.csv",
                 r"\\SRV-FILE-01\Finance\AR\aging-nov.xlsx", r"\\SRV-FILE-01\Finance\Reports\close-checklist.docx"],
         "exec":[r"\\SRV-FILE-01\Exec\board-pack-dec.pptx", r"\\SRV-FILE-01\Exec\budget-2027.xlsx"],
         "hr":  [r"\\SRV-FILE-01\HR\headcount-q4.xlsx", r"\\SRV-FILE-01\HR\policies\leave-policy.pdf"],
         "dev": [r"\\SRV-FILE-01\Eng\specs\gateway-v3.docx", r"\\SRV-FILE-01\Eng\release-notes.md"],
         "leg": [r"\\SRV-FILE-01\Legal\contracts\msa-template.docx", r"\\SRV-FILE-01\Legal\nda-register.xlsx"]}
SITES = ["news-example.test","docs-example.test","maps-example.test","cdn-example.test",
         "bank-portal-example.test","meridian-supplies-example.test","wiki-example.test"]
DNSQ = ["mail.northstar-example.test","intranet.northstar-example.test","files.northstar-example.test",
        "erp.northstar-example.test","updates.vendor-example.test"]

def action(user, host, ip, dept, t):
    k = R.choices(["proc","file","dns","proxy","mail","fs","fail"], [22,22,18,16,9,10,3])[0]
    if k == "proc":
        add(t, R.choice(["EDR","Windows-Security"]), "PROCESS_START", "INFO", "Process started",
            user=user, host=host, process=R.choice(PROC[dept]), pid=R.randint(1000,9999))
    elif k == "file":
        add(t, "File-Audit", "FILE_READ", "INFO", "File accessed", user=user, src_ip=ip,
            host="SRV-FILE-01", path=R.choice(PATHS[dept]), action="read")
    elif k == "dns":
        add(t, "DNS", "DNS_QUERY", "INFO", "DNS query observed", host=host, user=user, query=R.choice(DNSQ))
    elif k == "proxy":
        add(t, "Proxy", "URL_ALLOW", "INFO", "Web request allowed", client=ip, user=user,
            url="https://%s/" % R.choice(SITES), category=R.choice(["business","news","reference","finance"]))
    elif k == "mail":
        add(t, "Mail-Audit", "MAIL_SENT_INTERNAL", "INFO", "Internal mail sent", user=user,
            rcpt_count=R.randint(1,4), client="Outlook", ip=ip)
    elif k == "fs":
        add(t, "Windows-Security", "AUTH_SUCCESS", "INFO", "Authentication successful", user=user,
            src_ip=ip, host="SRV-FILE-01", method="Kerberos", logon_type=3)
    else:
        add(t, "Windows-Security", "AUTH_FAILURE", "WARN", "Authentication failed", user=user,
            src_ip=ip, host=host, reason="invalid_password")
        add(t+td(seconds=22), "Windows-Security", "AUTH_SUCCESS", "INFO", "Authentication successful",
            user=user, src_ip=ip, host=host, method="Kerberos", logon_type=2)

# ------------------------------------------------------------------ BACKGROUND
for d in range(5):
    day = BASE + td(days=d)
    for user, (host, ip, dept) in USERS.items():
        if user == "t.nguyen" and d == 1:
            continue
        t0 = day + td(hours=8, minutes=R.randint(0,45), seconds=R.randint(0,59))
        add(t0, "IDP", "AUTH_SUCCESS", "INFO", "Interactive sign-in", user=user, ip=ip,
            mfa="push_approved", device="corp-"+host.lower(), geo="US")
        add(t0+td(seconds=9), "Windows-Security", "AUTH_SUCCESS", "INFO", "Authentication successful",
            user=user, src_ip=ip, host="SRV-DC-01", method="Kerberos", logon_type=3)
        add(t0+td(seconds=15), "Windows-Security", "AUTH_SUCCESS", "INFO", "Authentication successful",
            user=user, src_ip=ip, host=host, method="Kerberos", logon_type=2)
        for _ in range(R.randint(24, 34)):
            action(user, host, ip, dept, day + td(hours=8, minutes=R.randint(5,540), seconds=R.randint(0,59)))
        if dept == "fin" or user == "r.patel":
            for _ in range(R.randint(2,4)):
                tt = day + td(hours=8, minutes=R.randint(20,520), seconds=R.randint(0,59))
                add(tt, "ERP", R.choice(["ERP_LOGIN","ERP_REPORT_RUN"]), "INFO", "ERP activity", actor=user, ip=ip,
                    module=R.choice(["AP","GL","AR"]))
    for _ in range(R.randint(18,26)):
        tt = day + td(hours=8, minutes=R.randint(20,540), seconds=R.randint(0,59))
        h = R.choice(["SRV-DC-01","SRV-FILE-01","SRV-APP-02","WS-IT-001"])
        if R.random() < .6:
            add(tt, "Windows-Security", "AUTH_SUCCESS", "INFO", "Authentication successful",
                user="admin.ops", src_ip="10.20.4.11", host=h, method="Kerberos", logon_type=3)
        else:
            add(tt, "EDR", "PROCESS_START", "INFO", "Process started", user="admin.ops", host=h,
                process=R.choice(["powershell.exe","explorer.exe","mmc.exe"]), pid=R.randint(1000,9999))
    add(day+td(hours=8,minutes=30,seconds=R.randint(0,59)), "Windows-Security", "AUTH_SUCCESS", "INFO",
        "Authentication successful", user="admin.ops", src_ip="10.20.4.11", host="SRV-DC-01", method="Kerberos", logon_type=3)
    for hh in (0,6,12,18):
        add(day+td(hours=hh,minutes=R.randint(0,3),seconds=R.randint(0,59)), "Windows-Security", "AUTH_SUCCESS", "INFO",
            "Service logon", user="svc-sql", src_ip="127.0.0.1", host="SRV-SQL-01", method="Service", logon_type=5)
    for _ in range(10):
        add(day+td(hours=8,minutes=R.randint(0,540),seconds=R.randint(0,59)), "Windows-Security", "AUTH_SUCCESS", "INFO",
            "Authentication successful", user="svc-erp", src_ip="10.20.6.40", host="SRV-SQL-01", method="Kerberos", logon_type=3)
    tb = day + td(hours=1, minutes=R.randint(0,4))
    for i in range(4):
        by = R.randint(9_000_000_000,11_500_000_000)
        tq = tb+td(minutes=i*32+R.randint(0,5))
        add(tq, "Proxy", "DATA_TRANSFER", "INFO", "Outbound transfer recorded",
            client="10.20.5.20", user="svc-backup", dst="192.0.2.200", bytes_out=by,
            url="https://vault.backup-vendor-example.test/ingest", job="nightly-backup")
        add(tq+td(seconds=30), "NetFlow", "NET_CONN", "INFO", "Flow record",
            src_ip="10.20.5.20", dst_ip="192.0.2.200", dst_port=443, action="allow", bytes=by)
    for h in range(0,24,2):
        for ipx in ("10.20.6.30","10.20.6.20"):
            add(day+td(hours=h,minutes=7), "Proxy", "PROXY_CONN", "INFO", "Proxy connection", client=ipx,
                dst="192.0.2.10", url="https://192.0.2.10/agent/checkin", method="POST", bytes_out=256, bytes_in=64, ua="NorthstarMon/4.2")
    for _ in range(14):
        add(day+td(minutes=R.randint(0,1439), seconds=R.randint(0,59)), "DNS", "DNS_QUERY", "INFO", "DNS query observed",
            host=R.choice(["SRV-APP-02","SRV-FILE-01","SRV-ERP-01","SRV-SQL-01"]), user="SYSTEM", query="updates.vendor-example.test")

for d in (1,2,3):
    dec(T(d,"10:15:00")+td(seconds=R.randint(0,240)), "EDR", "PROCESS_START", "INFO", "Process started",
        stage="D3-BuildScript", note="Encoded PowerShell from signed CI agent; benign",
        user="m.chen", host="WS-DEV-031", process="powershell.exe",
        cmdline="powershell.exe -NoProfile -EncodedCommand <BASE64_BLOB len=612>", parent="jenkins-agent.exe", signer="Northstar-Build-CA")
    for _ in range(3):
        rs = ''.join(R.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(24))
        dec(T(d,"11:00:00")+td(minutes=R.randint(0,300), seconds=R.randint(0,59)), "DNS", "DNS_QUERY", "INFO", "DNS query observed",
            stage="D4-CDN-entropy", note="High-entropy CDN hostnames from browsing; benign",
            host="WS-DEV-031", user="m.chen", query=rs+".cdn-example.test", qtype="A")

# ------------------------------------------------------------------ DECOYS
dec(T(0,"08:15:00"), "ITSM", "TICKET_CREATED", "INFO", "Change approved", stage="D1-VulnScan",
    note="Approved scan window 12-01 02:00-04:00 from 10.20.50.5",
    id="CHG-4471", requester="analyst01", summary="Q4 credentialed vuln scan 2026-12-01 02:00-04:00 UTC from 10.20.50.5 acct scan.svc")
dec(T(0,"08:40:00"), "ITSM", "TICKET_CREATED", "INFO", "Change approved", stage="D2-PatchWindow",
    note="Approved patch window 12-01 22:00-23:00; PSEXESVC from 10.20.4.11",
    id="CHG-4480", requester="admin.ops", summary="Monthly patching SRV-SQL-01 SRV-FILE-01 2026-12-01 22:00 UTC, uses PsExec service from 10.20.4.11")
dec(T(0,"08:55:00"), "ITSM", "TICKET_CREATED", "INFO", "Travel noted", stage="D5-Travel",
    note="t.nguyen approved travel; remote logins from 203.0.113.9 on corp device are benign",
    id="HR-2209", requester="j.smith", summary="t.nguyen travelling 2026-12-01, VPN/remote access expected, corp laptop")
hosts = ["SRV-DC-01","SRV-FILE-01","SRV-APP-02","SRV-SQL-01","SRV-ERP-01","WS-FIN-014","WS-HR-022","WS-DEV-031","WS-EXEC-003","WS-FIN-009"]
for i in range(60):
    tt = T(1,"02:00:00")+td(seconds=int(i*90*R.uniform(.7,1.3)))
    dec(tt, "NetFlow", "NET_CONN", "INFO", "Flow record", stage="D1-VulnScan", note="Authorized scanner traffic",
        src_ip="10.20.50.5", dst_ip="10.20.%d.%d"%(R.randint(0,31),R.randint(2,60)), dst_port=R.choice([22,135,139,445,1433,3389,5985]), action="allow")
for hh in hosts:
    tt = T(1,"02:00:00")+td(minutes=R.randint(2,80), seconds=R.randint(0,59))
    if hh in ("WS-EXEC-003","WS-FIN-009"):
        dec(tt, "Windows-Security", "AUTH_FAILURE", "WARN", "Authentication failed", stage="D1-VulnScan",
            note="scan.svc creds not provisioned on these hosts", user="scan.svc", src_ip="10.20.50.5", host=hh, reason="account_restriction")
    else:
        dec(tt, "Windows-Security", "AUTH_SUCCESS", "INFO", "Authentication successful", stage="D1-VulnScan",
            note="Authorized credentialed scan", user="scan.svc", src_ip="10.20.50.5", host=hh, method="NTLM", logon_type=3)
for hh in ("SRV-SQL-01","SRV-FILE-01"):
    t1 = T(1,"22:00:00")+td(seconds=R.randint(0,50))
    dec(t1, "Windows-Security", "SERVICE_INSTALL", "INFO", "Service installed", stage="D2-PatchWindow",
        note="PSEXESVC from approved admin workstation, covered by CHG-4480", user="admin.ops", src_ip="10.20.4.11",
        host=hh, service="PSEXESVC", image=r"C:\Windows\PSEXESVC.exe", account="LocalSystem", method="Kerberos")
    dec(t1+td(minutes=5), "Windows-Security", "SYSTEM_RESTART", "INFO", "System restart initiated", stage="D2-PatchWindow",
        note="Planned reboot; kills in-memory beacon on SRV-SQL-01" if hh=="SRV-SQL-01" else "Planned reboot",
        user="admin.ops", host=hh, reason="patching CHG-4480")
for tt in (T(1,"05:30:00"), T(1,"09:10:00")):
    dec(tt, "IDP", "AUTH_SUCCESS", "INFO", "Interactive sign-in", stage="D5-Travel", note="Known device, approved travel",
        user="t.nguyen", ip="203.0.113.9", mfa="push_approved", device="corp-ws-ap-005", geo="VN")
dec(T(1,"05:31:10"), "VPN", "VPN_CONNECT", "INFO", "VPN connection established", stage="D5-Travel", note="Approved travel",
    user="t.nguyen", src_ip="203.0.113.9", assigned_ip="10.20.9.31")
dec(T(2,"19:05:00"), "IDP", "AUTH_SUCCESS", "INFO", "Interactive sign-in", stage="D6-PoolReuse", note="Known device WFH",
    user="m.chen", ip="203.0.113.55", mfa="push_approved", device="corp-ws-dev-031", geo="US")
dec(T(2,"19:05:40"), "VPN", "VPN_CONNECT", "INFO", "VPN connection established", stage="D6-PoolReuse",
    note="VPN pool address 10.20.9.77 reused from attacker session ended 12-01 07:10; correlate by session window",
    user="m.chen", src_ip="203.0.113.55", assigned_ip="10.20.9.77")
dec(T(2,"21:50:12"), "VPN", "VPN_DISCONNECT", "INFO", "VPN session ended", stage="D6-PoolReuse", note="m.chen legit session end",
    user="m.chen", assigned_ip="10.20.9.77", duration_s=10_172)
for i in range(22):
    dec(T(2,"02:00:20")+td(seconds=int(i*27+R.randint(0,12))), "Windows-Security", "AUTH_FAILURE", "WARN", "Authentication failed",
        stage="D7-SvcRotation", note="Backup service stale credential after rotation; benign burst",
        user="svc-backup", src_ip="10.20.5.20", host="SRV-FILE-01", reason="invalid_password")
dec(T(2,"02:11:30"), "Windows-Security", "AUTH_SUCCESS", "INFO", "Authentication successful", stage="D7-SvcRotation",
    note="After credential update", user="svc-backup", src_ip="10.20.5.20", host="SRV-FILE-01", method="Kerberos", logon_type=3)
dec(T(2,"14:02:11"), "File-Audit", "FILE_READ_BURST", "INFO", "Bulk read", stage="D8-HRExport",
    note="HR quarterly export by owner from own workstation; benign",
    user="j.smith", src_ip="10.20.12.22", host="SRV-FILE-01", share=r"\\SRV-FILE-01\HR", file_count=190)
dec(T(2,"14:09:40"), "EDR", "PROCESS_START", "INFO", "Process started", stage="D8-HRExport", note="Benign archive of HR export",
    user="j.smith", host="WS-HR-022", process="7z.exe", pid=5521)
dec(T(0,"08:50:12"), "Mail-GW", "MAIL_INBOUND", "INFO", "Inbound mail delivered", stage="D9-LegitVendorMail",
    note="Legitimate sender northstar-example.test (compare with examp1e)",
    msgid="<a91c@northstar-example.test>", sender="billing@northstar-example.test", rcpt="finance.user",
    subject="Updated vendor payment portal", spf="pass", dkim="pass", url_count=0, verdict="delivered")

# ------------------------------------------------------------------ ATTACK
for r_, tt in (("finance.user","09:14:07"),("r.patel","09:14:08"),("a.kowalski","09:14:09")):
    mal(T(0,tt), "Mail-GW", "MAIL_INBOUND", "WARN", "Inbound mail delivered", stage="S1-Phishing",
        note="Homoglyph domain northstar-examp1e.test (digit 1), SPF fail, no DKIM, delivered",
        msgid="<7be2@northstar-examp1e.test>", sender="billing@northstar-examp1e.test", rcpt=r_,
        subject="Updated vendor payment portal", spf="fail", dkim="none", url_count=1, verdict="delivered")
mal(T(0,"09:21:33"), "DNS", "DNS_QUERY", "INFO", "DNS query observed", stage="S1-Phishing", note="Victim resolves lookalike domain",
    host="WS-FIN-014", user="finance.user", query="portal.northstar-examp1e.test", answer="203.0.113.77")
mal(T(0,"09:21:35"), "Proxy", "URL_ALLOW", "INFO", "Web request allowed", stage="S1-Phishing", note="Click on lookalike link (proxy clock -161s)",
    client="10.20.14.14", user="finance.user", url="https://portal.northstar-examp1e.test/login", category="uncategorized")
mal(T(0,"09:22:10"), "Proxy", "HTTP_POST", "INFO", "Form submission", stage="S1-Phishing", note="Credential submission to phishing site",
    client="10.20.14.14", user="finance.user", url="https://portal.northstar-examp1e.test/login", bytes_out=612, status=302)
ctx(T(0,"09:30:00"), "Proxy", "POLICY_UPDATE", "INFO", "Threat feed updated", stage="S1-Phishing", note="Feed adds newly registered domains",
    feed="NRD-daily", action="block_newly_registered_domains")
ctx(T(0,"09:40:21"), "DNS", "DNS_QUERY", "INFO", "DNS query observed", stage="S1-Phishing", note="Second recipient clicks",
    host="WS-FIN-009", user="a.kowalski", query="portal.northstar-examp1e.test", answer="203.0.113.77")
ctx(T(0,"09:40:23"), "Proxy", "URL_BLOCK", "WARN", "Web request blocked", stage="S1-Phishing", note="Blocked after feed update",
    client="10.20.14.9", user="a.kowalski", url="https://portal.northstar-examp1e.test/login", reason="newly_registered_domain")
ctx(T(0,"09:55:30"), "ITSM", "TICKET_CREATED", "INFO", "Ticket opened", stage="S1-Phishing", note="r.patel reports phish",
    id="INC-30211", reporter="r.patel", summary="Suspicious billing email")
ctx(T(0,"10:20:05"), "ITSM", "TICKET_UPDATE", "INFO", "Ticket updated", stage="S1-Phishing", note="Analyst identifies lookalike but does not check for clicks",
    id="INC-30211", actor="analyst01", comment="Lookalike domain examp1e. Block at proxy.")
ctx(T(0,"11:05:00"), "Proxy", "POLICY_UPDATE", "INFO", "Domain blocked", stage="S1-Phishing", note="Manual block",
    domain="northstar-examp1e.test", action="block")
ctx(T(0,"11:30:12"), "ITSM", "TICKET_CLOSED", "INFO", "Ticket closed", stage="S1-Phishing",
    note="Closed without confirming whether any user submitted credentials (incorrect conclusion)",
    id="INC-30211", actor="analyst01", resolution="blocked_domain_no_user_impact_confirmed")

ATT = "198.51.100.23"; DEV = "unknown-dev-7f3a"
mal(T(0,"23:47:02"), "IDP", "PASSWORD_OK", "WARN", "Primary credential accepted", stage="S2-MFA-Fatigue",
    note="First use of phished password from external residential-proxy IP", user="finance.user", ip=ATT, device=DEV, geo="BR", protocol="modern", ua="Chrome/119 Linux")
pushes = [("23:47:05","timeout"),("23:50:10","timeout"),("23:53:18","timeout"),("23:56:30","timeout"),("23:59:41","user_denied"),
          ("00:03:02","timeout"),("00:07:44","timeout"),("00:12:11","approved")]
for i,(hms,res) in enumerate(pushes):
    d = 0 if hms.startswith("23") else 1
    mal(T(d,hms), "IDP", "MFA_PUSH", "WARN", "MFA push result", stage="S2-MFA-Fatigue",
        note="MFA fatigue: %d pushes in 25 min, one denial, final approval at 00:12" % len(pushes),
        user="finance.user", ip=ATT, device=DEV, push_no=i+1, result=res)
mal(T(1,"00:12:40"), "IDP", "AUTH_SUCCESS", "WARN", "Interactive sign-in", stage="S2-MFA-Fatigue",
    note="Account takeover; new device, foreign geo, off-hours", user="finance.user", ip=ATT, mfa="push_approved", device=DEV, geo="BR")
mal(T(1,"00:13:30"), "IDP", "MFA_METHOD_ADDED", "WARN", "MFA method registered", stage="S3-Persistence",
    note="Attacker adds own TOTP authenticator", user="finance.user", ip=ATT, method="totp_app", device=DEV)
mal(T(1,"00:15:02"), "VPN", "VPN_CONNECT", "INFO", "VPN connection established", stage="S3-Access",
    note="Maps external 198.51.100.23 to internal 10.20.9.77 (session 00:15:02-07:10:15)", user="finance.user", src_ip=ATT, assigned_ip="10.20.9.77")
for d_, hms in ((1,"08:15:00"),(1,"16:20:00"),(2,"00:30:00"),(2,"01:50:00")):
    mal(T(d_,hms), "IDP", "TOKEN_REFRESH", "INFO", "Session token refreshed", stage="S3-Persistence",
        note="Attacker session refresh from same device", user="finance.user", ip=ATT, device=DEV, geo="BR")

mal(T(1,"00:18:12"), "Mail-Audit", "MAIL_RULE", "WARN", "Mailbox rule created", stage="S4-Mailbox",
    note="Rule hides payment/invoice mail (time shown in -05:00 local)", user="finance.user", ip=ATT, client="OWA", rule="Sync-Calendar",
    action="created", conditions="subject~invoice|payment|wire|remittance", actions="move:RSS Subscriptions;mark_read")
for hms, n in (("00:19:00",142),("00:26:30",310),("00:33:10",95),("00:41:05",208)):
    mal(T(1,hms), "Mail-Audit", "MAILBOX_ACCESS", "INFO", "Mailbox accessed", stage="S4-Mailbox",
        note="Legacy IMAP basic auth from attacker IP bypasses MFA", user="finance.user", ip=ATT, protocol="IMAP", auth="basic", items_read=n)

for i in range(24):
    mal(T(1,"00:24:10")+td(seconds=int(i*8*R.uniform(.7,1.3))), "NetFlow", "NET_CONN", "INFO", "Flow record", stage="S5-Recon",
        note="Port sweep from VPN address", src_ip="10.20.9.77",
        dst_ip="10.20.6.%d" % R.randint(10,60), dst_port=R.choice([445,135,1433,3389,389]), action="allow")
for hms, flt, n in (("00:27:02","(&(objectClass=group)(cn=Domain Admins))",1),("00:27:40","(&(objectClass=user)(adminCount=1))",14),
                    ("00:28:15","(servicePrincipalName=*)",37),("00:29:01","(objectClass=computer)",212),("00:30:44","(&(objectClass=group)(cn=Finance*))",3)):
    mal(T(1,hms), "Windows-Security", "LDAP_QUERY", "INFO", "Directory query", stage="S5-Recon",
        note="Enumeration of admins and SPNs from VPN pool address (DC log offset +05:30)", user="finance.user", src_ip="10.20.9.77",
        host="SRV-DC-01", filter=flt, returned=n)
mal(T(1,"00:34:20"), "File-Audit", "SHARE_ENUM", "INFO", "Share enumeration", stage="S5-Recon", note="Share listing by finance.user from VPN IP",
    user="finance.user", src_ip="10.20.9.77", host="SRV-FILE-01", shares=9)

for spn in ("MSSQLSvc/SRV-SQL-01.northstar-example.test:1433","HTTP/SRV-APP-02.northstar-example.test","MSSQLSvc/SRV-ERP-01.northstar-example.test:1433"):
    mal(T(1,"00:55:20")+td(seconds=R.randint(0,40)), "Windows-Security", "KERBEROS_TGS", "WARN", "Service ticket requested", stage="S6-Kerberoast",
        note="RC4 (0x17) TGS requests for multiple SPNs from VPN address; only svc-sql cracked later",
        user="finance.user", src_ip="10.20.9.77", host="SRV-DC-01", service=spn, enc_type="0x17", status="success")
ctx(T(1,"01:12:00"), "SIEM", "ALERT_SUPPRESSED", "LOW", "Alert suppressed", stage="S6-Kerberoast",
    note="Kerberoast-like alert suppressed by broad scan rule", rule="KERBEROAST_RC4", reason="approved_change_window CHG-4471", src_ip="10.20.9.77")
mal(T(1,"02:58:41"), "Windows-Security", "AUTH_SUCCESS", "WARN", "Authentication successful", stage="S7-Lateral",
    note="svc-sql interactive RDP (type 10) from VPN pool; baseline is type 5 only; ~2h after Kerberoast (offline crack)",
    user="svc-sql", src_ip="10.20.9.77", host="SRV-SQL-01", method="Password", logon_type=10)
def sqlmal(t, et, msg, **f):
    mal(t, "EDR", et, "INFO", msg, stage="S8-Execution", host="SRV-SQL-01", user="svc-sql", **f)
sqlmal(T(1,"03:05:12"), "PROCESS_START", "Process started", process="whoami.exe", cmdline="whoami.exe /all", parent="cmd.exe", note="Discovery")
sqlmal(T(1,"03:05:40"), "PROCESS_START", "Process started", process="net.exe", cmdline='net.exe group "Domain Admins" /domain', parent="cmd.exe", note="Discovery")
sqlmal(T(1,"03:07:33"), "PROCESS_START", "Process started", process="powershell.exe", cmdline="powershell.exe -nop -w hidden -enc <BASE64_BLOB len=1824>", parent="cmd.exe", note="Hidden encoded PowerShell, stage-1 loader (contrast with benign CI build script)")
sqlmal(T(1,"03:12:44"), "LSASS_ACCESS", "Process accessed lsass.exe", src_process="rundll32.exe", target="lsass.exe", granted_access="0x1fffff", note="Credential dumping")
sqlmal(T(1,"03:12:46"), "FILE_CREATE", "File created", path=r"C:\Windows\Temp\debug.dmp", size=61440000, note="LSASS dump artifact")
sqlmal(T(1,"03:14:03"), "FILE_DELETE", "File deleted", path=r"C:\Windows\Temp\debug.dmp", note="Cleanup after dump")
b = T(1,"03:08:10"); beacon_end = T(1,"22:05:00")
while b < beacon_end:
    mal(b, "Proxy", "PROXY_CONN", "INFO", "Proxy connection", stage="S9-C2", note="HTTPS beacon ~30 min jitter, constant bytes_out, odd UA; SQL beacon ends at reboot 22:05",
        client="10.20.6.10", dst="192.0.2.55", url="https://192.0.2.55/api/v2/ping", method="POST", bytes_out=R.randint(405,420),
        bytes_in=R.choice([128,128,128,136,18432]), ua="Mozilla/4.0 (compatible; MSIE 9.0)", category="uncategorized")
    b += td(seconds=int(1800*R.uniform(.85,1.15)))
mal(T(1,"03:31:05"), "Windows-Security", "AUTH_SUCCESS", "WARN", "Authentication successful", stage="S10-PassTheHash",
    note="admin.ops NTLM network logon from VPN pool; baseline is Kerberos from 10.20.4.11",
    user="admin.ops", src_ip="10.20.9.77", host="SRV-DC-01", method="NTLM", logon_type=3)
ctx(T(1,"03:31:40"), "SIEM", "ALERT_AUTO_CLOSED", "MEDIUM", "Alert auto-closed", stage="S10-PassTheHash",
    note="NTLM-from-VPN alert auto-closed by time-only suppression", rule="NTLM_ADMIN_FROM_VPN", reason="approved_change_window CHG-4471 (time match only)", user="admin.ops")
mal(T(1,"03:33:10"), "Windows-Security", "DIRECTORY_REPLICATION", "WARN", "Directory replication requested by non-DC", stage="S11-CredAccess",
    note="DCSync-like replication from VPN address using admin.ops", user="admin.ops", src_ip="10.20.9.77", host="SRV-DC-01", right="DS-Replication-Get-Changes-All")
mal(T(1,"03:41:02"), "Windows-Security", "SERVICE_INSTALL", "WARN", "Service installed", stage="S12-Lateral",
    note="Remote service WinUpdSvc from VPN pool (contrast PSEXESVC from 10.20.4.11 in patch window)",
    user="admin.ops", src_ip="10.20.9.77", host="SRV-FILE-01", service="WinUpdSvc", image=r"C:\Windows\Temp\wup.exe", account="LocalSystem", method="NTLM")
mal(T(1,"03:41:04"), "EDR", "FILE_CREATE", "WARN", "File created with timestamp anomaly", stage="S12-Lateral",
    note="Timestomping: $SI created 2024 vs $FN 2026-12-01", host="SRV-FILE-01", path=r"C:\Windows\Temp\wup.exe", created_si="2024-03-12T10:00:00+00:00", created_fn="2026-12-01T03:41:02+00:00", sha256="9f2c-synthetic")
mal(T(1,"03:41:20"), "EDR", "PROCESS_START", "INFO", "Process started", stage="S12-Lateral", note="Attacker implant runs as SYSTEM",
    host="SRV-FILE-01", user="SYSTEM", process="wup.exe", parent="services.exe", pid=4412)

chunks = []; t = T(1,"06:45:00")
while t < T(3,"05:00:00"):
    if 8 <= t.hour < 17 and R.random() < .8:
        t += td(minutes=R.randint(10,30)); continue
    chunks.append((t, R.randint(6_000_000, 14_000_000)))
    t += td(minutes=R.randint(18,55))
S = sum(x for _,x in chunks)
arch = [int(S*r) for r in (.38,.27,.22)]; arch.append(S-sum(arch))
NAMES = ["batch01.7z","batch02.7z","batch03.7z","batch04.7z"]
bursts = [("04:10:30",412,"Finance\\AP"),("04:22:10",1096,"Finance\\AR"),("04:48:55",733,"Finance\\Reports"),
          ("05:03:20",529,"Exec"),("05:18:44",388,"Legal\\contracts"),("05:29:00",641,"Finance\\Banking")]
for hms,n,sh in bursts:
    mal(T(1,hms), "File-Audit", "FILE_READ_BURST", "INFO", "Bulk read", stage="S13-Staging",
        note="Bulk read as SYSTEM via 7z; no interactive user; ties to wup.exe", user="SYSTEM", host="SRV-FILE-01",
        process="7z.exe", share="\\\\SRV-FILE-01\\"+sh, file_count=n)
for i,nm in enumerate(NAMES):
    tt = T(1,"04:08:00")+td(minutes=i*20+R.randint(0,6))
    mal(tt, "EDR", "PROCESS_START", "INFO", "Process started", stage="S13-Staging", note="Archiving under SYSTEM, parent is implant",
        host="SRV-FILE-01", user="SYSTEM", process="7z.exe", parent="wup.exe",
        cmdline="7z.exe a -mx3 -p<REDACTED> C:\\ProgramData\\Intel\\cache\\%s @filelist.txt" % nm)
    mal(tt+td(minutes=12), "EDR", "FILE_CREATE", "INFO", "File created", stage="S13-Staging", note="Staging archive in disguised path",
        host="SRV-FILE-01", path="C:\\ProgramData\\Intel\\cache\\"+nm, size=arch[i])
mal(T(1,"05:40:15"), "NetFlow", "NET_CONN", "INFO", "Flow record", stage="S14-InternalTransfer", note="Staging archives moved SRV-FILE-01 -> SRV-APP-02 (total equals exfil sum)",
    src_ip="10.20.6.20", dst_ip="10.20.6.30", dst_port=445, action="allow", bytes=S, protocol="SMB")
for i,nm in enumerate(NAMES):
    mal(T(1,"05:40:15")+td(seconds=2+i), "EDR", "FILE_CREATE", "INFO", "File created", stage="S14-InternalTransfer",
        note="Archive arrives on SRV-APP-02 (EDR clock +252s)", host="SRV-APP-02", user="admin.ops", path="C:\\ProgramData\\Intel\\cache\\"+nm, size=arch[i])
mal(T(1,"05:49:30"), "EDR", "CONFIG_CHANGE", "WARN", "Tamper protection disabled", stage="S15-DefenseEvasion", note="AV tamper protection off before exclusion",
    host="SRV-FILE-01", user="SYSTEM", setting="tamper_protection", value="off")
mal(T(1,"05:50:10"), "EDR", "AV_EXCLUSION_ADDED", "WARN", "AV exclusion added", stage="S15-DefenseEvasion", note="Exclusion for staging dir",
    host="SRV-FILE-01", user="SYSTEM", path=r"C:\ProgramData\Intel")
mal(T(1,"06:21:05"), "Windows-Security", "EVENT_LOG_CLEARED", "WARN", "Security log cleared", stage="S15-DefenseEvasion",
    note="Log clearing on SQL server", user="svc-sql", host="SRV-SQL-01", log="Security")
mal(T(1,"06:22:20"), "Windows-Security", "EVENT_LOG_CLEARED", "WARN", "Security log cleared", stage="S15-DefenseEvasion",
    note="Log clearing on file server (last Windows-Security event from this host until 08:40)", user="SYSTEM", host="SRV-FILE-01", log="Security")
mal(T(1,"06:35:48"), "EDR", "SCHEDULED_TASK_CREATED", "WARN", "Scheduled task created", stage="S16-Persistence",
    note="Daily persistence at 03:00 on SRV-APP-02 survives the 12-01 patch reboot", host="SRV-APP-02", user="SYSTEM",
    task="IntelCacheUpdater", trigger="daily 03:00", action=r"C:\ProgramData\Intel\cache\svchelper.exe")
mal(T(1,"07:10:15"), "VPN", "VPN_DISCONNECT", "INFO", "VPN session ended", stage="S3-Access", note="End of attacker VPN session (duration 24913s)",
    user="finance.user", assigned_ip="10.20.9.77", duration_s=24913, bytes_out=int(S*0.06))
for d in (2,3,4):
    mal(T(d,"03:00:04"), "EDR", "PROCESS_START", "INFO", "Process started", stage="S16-Persistence", note="Scheduled task runs implant daily",
        host="SRV-APP-02", user="SYSTEM", process="svchelper.exe", parent="svchost.exe", pid=R.randint(2000,9000))
b = T(2,"03:01:30")
while b < T(4,"09:10:00"):
    mal(b, "Proxy", "PROXY_CONN", "INFO", "Proxy connection", stage="S9-C2", note="C2 beacon continues from SRV-APP-02 after SQL beacon dies (proxy clock -161s)",
        client="10.20.6.30", dst="192.0.2.55", url="https://192.0.2.55/api/v2/ping", method="POST", bytes_out=R.randint(405,420),
        bytes_in=R.choice([128,128,128,136,18432]), ua="Mozilla/4.0 (compatible; MSIE 9.0)", category="uncategorized")
    b += td(seconds=int(1800*R.uniform(.85,1.15)))
cum = 0
for t_, by in chunks:
    k = 0
    for i in range(4):
        if cum >= sum(arch[:i]): k = i
    obj = "%s.p%03d" % (NAMES[k], int(cum/1_000_000))
    cum += by
    mal(t_, "Proxy", "DATA_TRANSFER", "INFO", "Outbound transfer recorded", stage="S17-Exfil",
        note="Low-and-slow chunked upload to lookalike storage, mostly off-hours (proxy clock -161s)",
        client="10.20.6.30", user="svc-app", dst="203.0.113.140", url="https://cdn-northstar-storage.test/u/"+''.join(R.choice("0123456789abcdef") for _ in range(12)),
        method="PUT", bytes_out=by, obj=obj)
t_ = T(1,"06:50:00")
while t_ < T(4,"03:10:00"):
    for _ in range(R.randint(1,2)):
        lab_ = ''.join(R.choice("abcdefghijklmnopqrstuvwxyz234567") for _ in range(36))
        mal(t_+td(seconds=R.randint(0,40)), "DNS", "DNS_QUERY", "INFO", "DNS query observed", stage="S18-DNSTunnel",
            note="Long random labels, TXT, large responses, beacon-like cadence", host="SRV-APP-02", user="SYSTEM",
            query=lab_+".t7.upd-sync-example.test", qtype="TXT", resp_len=R.randint(180,250), rcode="NOERROR")
    t_ += td(minutes=int(R.uniform(30,60)))

mal(T(2,"02:05:30"), "Mail-Audit", "MAILBOX_ACCESS", "INFO", "Mailbox accessed", stage="S19-BEC", note="Attacker reads vendor thread before replying",
    user="finance.user", ip=ATT, protocol="IMAP", auth="basic", items_read=47)
mal(T(2,"02:10:44"), "Mail-Audit", "MAIL_SENT_INTERNAL", "WARN", "Internal mail sent", stage="S19-BEC",
    note="Second-wave spear-phish to AP team (attachment name)", user="finance.user", ip=ATT, client="OWA", rcpt_count=14,
    subject="Updated vendor banking details form", attachment="Vendor_Bank_Update.xlsm")
mal(T(2,"02:40:19"), "Mail-Audit", "MAIL_SENT_EXTERNAL", "WARN", "External mail sent", stage="S19-BEC",
    note="BEC: impersonates finance.user to vendor with new remittance details", user="finance.user", ip=ATT, client="OWA",
    rcpt="ar@meridian-supplies-example.test", subject="RE: Invoice 88231 - updated remittance details", msgid="<c4d1@northstar-example.test>")
mal(T(2,"05:15:07"), "Mail-Audit", "MAIL_RULE_HIT", "INFO", "Mailbox rule applied", stage="S19-BEC",
    note="Vendor reply hidden by Sync-Calendar rule", user="finance.user", rule="Sync-Calendar", action="move:RSS Subscriptions;mark_read",
    sender="ar@meridian-supplies-example.test", subject="RE: Invoice 88231 - updated remittance details")
mal(T(2,"05:25:40"), "ERP", "VENDOR_BANK_CHANGE", "WARN", "Vendor bank details changed", stage="S20-Fraud",
    note="Bank change by attacker session from external IP", actor="finance.user", ip=ATT, vendor="V-20418", old_acct_last4="3391", new_acct_last4="7720", approval="pending")
ctx(T(2,"09:40:12"), "ERP", "VENDOR_BANK_CHANGE_APPROVE", "INFO", "Vendor bank change approved", stage="S20-Fraud",
    note="Dual-control approval by d.ivanov relying on forged vendor letter", actor="d.ivanov", ip="10.20.14.11", vendor="V-20418", ref="mail:<c4d1@northstar-example.test>")
mal(T(3,"10:02:33"), "ERP", "PAYMENT_APPROVE", "INFO", "Payment approved", stage="S20-Fraud", note="Fraudulent payment of 284910.00 to attacker account",
    actor="r.patel", ip="10.20.11.3", vendor="V-20418", invoice="88231", amount="284910.00", currency="USD", acct_last4="7720")
mal(T(3,"10:30:05"), "ERP", "PAYMENT_RELEASE", "INFO", "Payment released", stage="S20-Fraud", note="Funds sent",
    actor="svc-erp", vendor="V-20418", invoice="88231", amount="284910.00", status="sent", acct_last4="7720")

names = ["admin.ops","d.ivanov","a.kowalski","svc-erp","t.nguyen","j.smith","m.chen","l.okafor","r.patel","analyst01","svc-backup"]
ATT2 = "198.51.100.88"
for i,u in enumerate(names):
    tt = T(3,"20:00:00")+td(minutes=20*i+R.randint(0,3), seconds=R.randint(0,59))
    if u == "r.patel":
        mal(tt, "IDP", "AUTH_SUCCESS", "INFO", "Legacy protocol sign-in", stage="S21-Spray",
            note="Spray hit; legacy IMAP exempt from MFA (no WARN severity)", user=u, ip=ATT2, protocol="IMAP", mfa="not_applicable", device="unavailable", geo="NL")
    else:
        mal(tt, "IDP", "AUTH_FAILURE", "WARN", "Authentication failed", stage="S21-Spray",
            note="Low-and-slow password spray: one attempt per account every ~20 min", user=u, ip=ATT2, protocol="modern", reason="invalid_password", geo="NL")
for hms in ["22:41:10","22:52:30","23:05:00","23:18:45","23:33:20","23:49:00"]:
    mal(T(3,hms), "Mail-Audit", "MAILBOX_ACCESS", "INFO", "Mailbox accessed", stage="S21-Spray", note="r.patel mailbox read via IMAP from second attacker IP",
        user="r.patel", ip=ATT2, protocol="IMAP", auth="basic", items_read=R.randint(40,260))

ctx(T(3,"14:40:20"), "SIEM", "ALERT", "LOW", "Alert raised", stage="S18-DNSTunnel", note="Detected tunneling at LOW priority",
    rule="DNS_TUNNEL_SUSPECT", host="SRV-APP-02", queries_24h=61)
ctx(T(3,"15:05:10"), "ITSM", "TICKET_CLOSED", "INFO", "Ticket closed", stage="S18-DNSTunnel", note="Wrongly dismissed as CDN traffic",
    id="INC-30340", actor="analyst01", resolution="false_positive_cdn_traffic")
ctx(T(4,"08:25:00"), "ITSM", "TICKET_CREATED", "HIGH", "Ticket opened", stage="S22-Response", note="Vendor says payment not received; detection by fraud notice",
    id="INC-30377", reporter="d.ivanov", summary="Meridian reports payment 88231 not received; bank details differ")
for off, h_ in ((0,"SRV-APP-02"),(20,"SRV-FILE-01"),(40,"SRV-SQL-01")):
    ctx(T(4,"09:10:00")+td(seconds=off), "EDR", "HOST_ISOLATE", "HIGH", "Host isolated", stage="S22-Response", note="Containment", host=h_, actor="analyst01")
for u in ("finance.user","r.patel"):
    ctx(T(4,"09:12:00"), "IDP", "SESSION_REVOKE", "INFO", "Sessions revoked and password reset", stage="S22-Response", note="Containment", user=u, actor="analyst01")
ctx(T(4,"09:14:10"), "IDP", "MFA_METHOD_REMOVED", "INFO", "MFA method removed", stage="S22-Response", note="Attacker TOTP device removed",
    user="finance.user", device=DEV, actor="analyst01")
ctx(T(4,"09:31:02"), "IDP", "AUTH_FAILURE", "WARN", "Authentication failed", stage="S22-Response", note="Attacker retries after reset, fails",
    user="r.patel", ip=ATT2, protocol="IMAP", reason="account_disabled", geo="NL")

# ------------------------------------------------------------------ POST-PROCESS
# Independent clock anchors tied to a Windows logon session.
for i in range(9):
    when = T(3, "11:00:00") + td(minutes=10*i)
    session = dict(host="SRV-APP-02", user="svc-app", session_id=f"batch-{i}")
    add(when, "Windows-Security", "AUTH_SUCCESS", "INFO", "Batch logon",
        src_ip="10.20.6.30", method="Kerberos", logon_type=4, **session)
    add(when+td(seconds=1), "EDR", "PROCESS_START", "INFO", "Batch process",
        process="inventory.exe", parent="taskeng.exe", **session)

def keep(e):
    if e["t"] > END: return False
    if e["label"] == "BG" and e["source"] == "Windows-Security" and e["f"].get("host") == "SRV-FILE-01" \
       and T(1,"06:22:30") <= e["t"] <= T(1,"08:40:00"): return False
    return True
EV = [e for e in EV if keep(e)]

def ing(e):
    if e["source"] == "EDR" and e["f"].get("host") == "SRV-SQL-01" and e["label"] == "MAL" and T(1,"03:00:00") <= e["t"] <= T(1,"06:30:00"):
        return T(1,"07:15:00") + (e["t"] - T(1,"03:00:00")) / 1000
    return e["t"]
security = sorted((e for e in EV if e["source"] == "Windows-Security"
                   and e["f"].get("host") == "SRV-FILE-01"), key=lambda e: e["t"])
for before, after in zip(security, security[1:]):
    if "Log clearing" in before["note"]:
        before["note"] = f"Log clearing on file server. Next security event at {after['t'].isoformat()}."
EV.sort(key=lambda e: (ing(e), e["seq"]))
for i,e in enumerate(EV): e["eid"] = "EVT-%05d" % (i+1)

TZ_M5 = timezone(td(hours=-5)); TZ_IN = timezone(td(hours=5, minutes=30))
def skew_tz(e):
    s = 0; tz = timezone.utc
    if e["source"] == "Proxy": s = -161
    if e["source"] == "EDR" and e["f"].get("host") == "SRV-APP-02": s = 252
    if e["source"] == "Mail-Audit": tz = TZ_M5
    if e["source"] == "Windows-Security" and e["f"].get("host") == "SRV-DC-01": tz = TZ_IN
    return s, tz
def q(v):
    v = str(v)
    if re.search(r'[\s"=]', v): return '"%s"' % v.replace('"', "'")
    return v
LINES = []
for e in EV:
    s, tz = skew_tz(e)
    e["rec"] = (e["t"] + td(seconds=s)).astimezone(tz).replace(microsecond=0).isoformat()
    base = '[%s] event_id=%s source=%s type=%s severity=%s message="%s"' % (e["rec"], e["eid"], e["source"], e["type"], e["sev"], e["msg"])
    LINES.append(base + "".join(" %s=%s" % (k, q(v)) for k,v in e["f"].items() if v is not None))

bg_idx = [i for i,e in enumerate(EV) if e["label"] == "BG" and 50 < i < len(EV)-50]
R2 = random.Random(seed ^ 77); pick = R2.sample(bg_idx, 14)
anoms = []
for i in pick[0:3]:
    LINES[i] = LINES[i][:int(len(LINES[i])*.62)]; anoms.append((EV[i]["eid"], "truncated line"))
for i in pick[3:6]:
    LINES[i] = LINES[i].replace(" severity=%s" % EV[i]["sev"], ""); anoms.append((EV[i]["eid"], "missing severity field"))
i = pick[6]; LINES[i] = LINES[i].replace(EV[i]["eid"], EV[i-1]["eid"]); anoms.append((EV[i-1]["eid"], "event_id collision: two different events share this ID (second at original position %d)" % (i+1)))
i = pick[7]; LINES[i] = re.sub(r'message="([^"]*)"', lambda m: "message=" + m.group(1), LINES[i]); anoms.append((EV[i]["eid"], "message value unquoted (contains spaces)"))
i = pick[12]; LINES[i] = LINES[i].replace(EV[i]["rec"], EV[i]["rec"][:10] + " " + EV[i]["rec"][11:19]); anoms.append((EV[i]["eid"], "timestamp lacks offset and uses space separator"))
for i in sorted(pick[8:12], reverse=True):
    LINES.insert(i+1, LINES[i]); anoms.append((EV[i]["eid"], "exact duplicate (retransmission) on following line"))

HEADER = """TRACEMIND AI — SYNTHETIC FORENSIC TEST DATASET (HARD / MULTI-DAY)
Dataset ID: TM-SYNTH-2026-027
Classification: FICTIONAL / TRAINING ONLY
Purpose: Stress-test evidence ingestion, multi-source normalization, clock-skew handling, entity resolution,
timeline reconstruction, correlation, anomaly detection, false-positive reduction and reporting.
All people, domains, IPs (RFC 5737 documentation ranges), hosts and events are synthetic.
Do not treat this as real incident evidence.

INVESTIGATION SCENARIO
Northstar (fictional) reports a possible financial-fraud and data-loss incident spanning several days.
Evidence was collected from identity, VPN, proxy, DNS, mail, endpoint, Windows, file, ERP, ticketing and SIEM sources.
Determine whether an intrusion occurred, how it started, what was accessed and removed, which activity is benign,
and what the defenders missed. No indicator list is provided.

DATA NOTES
- One event per line. Timestamps carry explicit UTC offsets; sources are NOT guaranteed to be clock-synchronised.
- Field names vary by source (src_ip / client / ip / actor / assigned_ip ...).
- Log quality is imperfect: truncated lines, duplicates, missing fields and ID collisions exist.
- Record order is ingestion order, not necessarily event-time order.
- Approved change tickets and other legitimate-activity evidence are present in the data.

ENTITY REFERENCE (assets only)
Domain controller: SRV-DC-01 (10.20.0.10)   File server: SRV-FILE-01 (10.20.6.20)   App server: SRV-APP-02 (10.20.6.30)
SQL server: SRV-SQL-01 (10.20.6.10)   ERP server: SRV-ERP-01 (10.20.6.40)   VPN gateway: VPN-GW-01   Identity provider: IDP
Internal ranges: 10.20.0.0/16 (VPN pool 10.20.9.0/24)   Corporate domain: northstar-example.test

EVENT RECORDS
"""
OUT_DIR = args.out_dir
os.makedirs(OUT_DIR, exist_ok=True)
with open(os.path.join(OUT_DIR, "TraceMind_Synthetic_Forensic_Dataset_HARD_TM-SYNTH-2026-027.txt"), "w", encoding="utf-8", newline="\n") as fh:
    fh.write(HEADER + "\n".join(LINES) + "\n\nEND OF SYNTHETIC DATASET\n")

lab = [e for e in EV if e["label"] != "BG"]
mal_ev = [e for e in lab if e["label"] == "MAL"]
beac = [e for e in mal_ev if e["stage"]=="S9-C2"]; exf = [e for e in mal_ev if e["stage"]=="S17-Exfil"]; dnst = [e for e in mal_ev if e["stage"]=="S18-DNSTunnel"]
gt = [dict(event_id=e["eid"], true_utc=e["t"].isoformat(), recorded=e["rec"], source=e["source"], type=e["type"], label=e["label"], stage=e["stage"], note=e["note"]) for e in lab]
with open(os.path.join(OUT_DIR, "TraceMind_HARD_TM-SYNTH-2026-027_ground_truth.json"), "w", encoding="utf-8", newline="\n") as fh:
    json.dump(dict(seed=seed, dataset="TM-SYNTH-2026-027", total_lines=len(LINES), exfil_bytes=S, exfil_chunks=len(exf), anomalies=anoms, labeled_events=gt), fh, indent=1)
print(len(LINES), len(mal_ev), S, len(exf), len(dnst), len(beac))
