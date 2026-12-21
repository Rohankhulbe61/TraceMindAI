import pymupdf as fitz


def _upload(client, raw):
    case = client.post("/api/investigations", json={"title": "Structured schema regression"})
    assert case.status_code == 201
    case_id = case.json()["id"]
    uploaded = client.post(
        "/api/evidence/upload", data={"investigation_id": case_id},
        files={"files": ("events.txt", raw, "text/plain")},
    )
    assert uploaded.status_code == 201
    return case_id, uploaded.json()[0]["id"]


def test_mapping_confirmation_and_incomplete_report(client):
    raw = "\n".join(
        f"[2026-12-07T02:00:{i:02d}Z] event_id=E{i} source=SSO type=sso_signin "
        "severity=INFO result=fail user=alice src_ip=192.0.2.1"
        for i in range(8)
    )
    case, evidence = _upload(client, raw)
    root = f"/api/analysis/{case}"
    mapping_url = f"{root}/schema-mapping/{evidence}"
    suggestion = client.get(mapping_url).json()
    assert suggestion["confirmed"] is None
    assert suggestion["suggestions"][0]["canonical_type"] == "AUTH_FAILURE"
    assert client.post(f"{root}/run").status_code == 200
    report = client.post(f"/api/reports/{case}/generate")
    assert report.status_code == 200
    with fitz.open(stream=report.content, filetype="pdf") as document:
        text = "\n".join(page.get_text() for page in document)
    assert "ANALYSIS INCOMPLETE" in text
    assert "SSO/sso_signin" in text
    assert "Review recommended" not in text
    assert "Review complete" not in text
    assert client.put(mapping_url, json={"mappings": suggestion["suggestions"]}).status_code == 200
    assert client.post(f"{root}/run").status_code == 200
    result = client.get(f"/api/reports/{case}/results.json").json()
    assert result["schema_coverage"]["event_share"] == 1.0


def test_two_late_runs_for_same_source_and_host(client):
    raw = "\n".join(
        f"[2026-12-07T{hour}:00:{i:02d}Z] event_id=E{i} source=EDR type=PROCESS_START "
        "severity=INFO server=SRV-1"
        for i, hour in enumerate(("10", "06", "06", "11", "07", "07", "12"))
    )
    case, _ = _upload(client, raw)
    assert client.post(f"/api/analysis/{case}/run").status_code == 200
    result = client.get(f"/api/reports/{case}/results.json").json()
    batches = result["clock_analysis"]["late_ingest_findings"]
    assert [batch["host"] for batch in batches] == ["SRV-1", "SRV-1"]
    gap_fingerprints = {gap["fingerprint"] for gap in result["gaps"] if gap["title"].startswith("Late-ingested")}
    assert len(gap_fingerprints) == 2


def test_cross_source_clock_estimate_by_client_and_domain():
    from app.services.clock_skew_service import analyze_clock_and_ingestion
    from app.services.structured_log_parser import parse_structured_log_text

    records = []
    for i in range(3):
        records.extend([
            f"[2026-12-07T0{i}:00:00Z] event_id=D{i} source=resolver type=DNS_QUERY "
            "severity=INFO client=10.0.0.1 query=example.test",
            f"[2026-12-07T0{i}:01:34Z] event_id=W{i} source=gateway type=HTTP_REQUEST "
            "severity=INFO client=10.0.0.1 url=https://example.test",
        ])
    parsed = parse_structured_log_text("\n".join(records))
    findings = analyze_clock_and_ingestion(parsed["events"], {}, {})["skew_findings"]
    assert len(findings) == 1
    assert findings[0]["source"] == "gateway"
    assert findings[0]["estimated_skew_seconds"] == 94
    assert findings[0]["mad_seconds"] == 0
    assert findings[0]["upper_bound_seconds"] == 94


def test_learned_keys_and_source_wide_severity_are_separate_from_truncation():
    from app.services.structured_log_parser import parse_structured_log_text

    rows = [
        f"[2026-12-07T02:00:00Z] event_id=M{i} source=cloud type=cloud_op op=read count=1"
        for i in range(60)
    ]
    rows.extend([
        "[2026-12-07T02:00:00Z] event_id=F source=cloud type=cloud_op op=forward",
        "[2026-12-07T02:00:00Z] event_id=R source=cloud type=cloud_op op=read",
    ])
    parsed = parse_structured_log_text("\n".join(rows))
    findings = parsed["quality_findings"]
    assert [(finding["kind"], finding["event_id"]) for finding in findings] == [
        ("SCHEMA_NOTE", ""), ("QUALITY_SUSPECT", "R"),
    ]
    assert parsed["events"][-1]["quality_flags"] == ["QUALITY_SUSPECT"]


def test_rollout_clock_offset_subtracts_peer_latency():
    from datetime import datetime, timedelta, timezone

    from app.services.clock_skew_service import analyze_clock_and_ingestion
    from app.services.structured_log_parser import parse_structured_log_text

    rows = []
    start = datetime(2026, 12, 10, 20, tzinfo=timezone.utc)
    for index in range(5):
        for sample in range(3):
            reference = start + timedelta(minutes=sample * 8)
            install = reference + timedelta(seconds=-216 if index == 0 else -30)
            rows.extend([
                f"[{install.isoformat()}] event_id=I{index}-{sample} source=EDR type=SERVICE_INSTALL "
                f'severity=INFO host=HOST-{index} user=installer service=Updates cmdline="installer /update"',
                f"[{reference.isoformat()}] event_id=L{index}-{sample} source=Windows-Security type=AUTH_SUCCESS "
                f"severity=INFO host=HOST-{index} user=installer logon_type=3",
            ])
    parsed = parse_structured_log_text("\n".join(rows))
    findings = analyze_clock_and_ingestion(parsed["events"], {}, {})["skew_findings"]
    assert [(row["host"], row["estimated_skew_seconds"], row["anchor_count"]) for row in findings] == [
        ("HOST-0", -186, 3)
    ]
    assert parsed["events"][0]["skew_applied_seconds"] == 186
    assert parsed["events"][6]["skew_applied_seconds"] == 0


def test_rollout_context_requires_window_and_both_network_selectors():
    from app.services.mapped_audit_service import approved_activity
    from app.services.structured_log_parser import parse_structured_log_text

    rows = [
        "[2026-12-10T19:00:00Z] event_id=T source=ITSM type=TICKET_CREATED severity=INFO "
        'approved_by=ops id=CHG-123 summary="Inventory rollout from 10.0.0.5 domain updates.example" '
        "window_start=2026-12-10T20:00:00Z window_end=2026-12-10T21:00:00Z"
    ]
    for event_id, time, client, domain in (
        ("inside", "20:30", "10.0.0.5", "updates.example"),
        ("wrong-client", "20:30", "10.0.0.6", "updates.example"),
        ("wrong-domain", "20:30", "10.0.0.5", "other.example"),
        ("outside", "21:30", "10.0.0.5", "updates.example"),
    ):
        rows.append(
            f"[2026-12-10T{time}:00Z] event_id={event_id} source=Proxy type=HTTP_REQUEST "
            f"severity=INFO client={client} url=https://{domain}"
        )
    parsed = parse_structured_log_text("\n".join(rows))
    groups = list(approved_activity(parsed["events"]))
    assert len(groups) == 1
    assert [event["event_id"] for event in groups[0][3]] == ["inside"]


def test_vpn_disconnect_by_session_preserves_time_bounded_attribution():
    from app.services.session_context_service import build_vpn_lease_table
    from app.services.structured_log_parser import parse_structured_log_text

    rows = [
        "[2026-12-10T01:00:00Z] event_id=A source=VPN type=VPN_CONNECT severity=INFO session=one assigned_ip=10.1.2.3 user=first",
        "[2026-12-10T02:00:00Z] event_id=B source=VPN type=VPN_CONNECT severity=INFO session=two assigned_ip=10.1.2.3 user=second",
        "[2026-12-10T03:00:00Z] event_id=C source=VPN type=VPN_DISCONNECT severity=INFO session=one bytes=25",
        "[2026-12-10T04:00:00Z] event_id=D source=VPN type=VPN_DISCONNECT severity=INFO session=two bytes=50",
    ]
    leases, unclosed = build_vpn_lease_table(parse_structured_log_text("\n".join(rows))["events"], [])
    assert not unclosed
    assert [lease["disconnect_event_id"] for lease in leases] == ["C", "D"]
    assert leases[0]["end"] == leases[1]["start"]
    assert leases[0]["closed_by"] == "NEXT_VPN_CONNECT"
    assert leases[1]["end"].hour == 4


def test_trusted_baseline_excludes_failed_campaign_sources():
    from app.services.session_context_service import trusted_identity_baselines
    from app.services.structured_log_parser import parse_structured_log_text

    rows = [
        "[2026-12-10T01:00:00Z] event_id=A source=IDP type=AUTH_SUCCESS severity=INFO user=alex src_ip=203.0.113.19 geo=GB",
        "[2026-12-10T02:00:00Z] event_id=B source=IDP type=AUTH_FAILURE severity=INFO user=alex src_ip=198.51.100.17 geo=RO",
        "[2026-12-10T03:00:00Z] event_id=C source=IDP type=AUTH_SUCCESS severity=INFO user=alex src_ip=198.51.100.17 geo=RO",
        "[2026-12-10T04:00:00Z] event_id=D source=IDP type=AUTH_SUCCESS severity=INFO user=alex src_ip=198.51.100.18 geo=RO",
    ]
    events = parse_structured_log_text("\n".join(rows))["events"]
    assert trusted_identity_baselines(events, {"198.51.100.17"}, [])["alex"]["geos"] == {"GB": 1}


def test_reanalysis_recovers_server_network_from_legacy_upload(client, test_ctx):
    from app.models.entities import EvidenceFile

    rows = ["Collection header", "", "Server VLAN 10.20.8.0/24; DC SRV-DC-02 (10.20.0.5).", ""]
    rows.extend([
        "[2026-12-10T01:00:00Z] event_id=G source=WINSEC type=group_add severity=INFO actor=alex target_user=svc-new "
        'computer=SRV-DC-02 group="Domain Admins"',
        "[2026-12-10T01:01:00Z] event_id=N source=WINSEC type=win_logon severity=INFO auth=NTLM result=success "
        "target_user=alex computer=SRV-DC-02 ipaddr=10.20.8.33 logon_type=3",
    ])
    rows.extend(
        f"[2026-12-10T02:00:0{i}Z] event_id=E{i} source=WINSEC type=win_logon severity=INFO result=success "
        "target_user=ordinary computer=WKS-01 ipaddr=10.20.40.5 logon_type=2"
        for i in range(6)
    )
    case, evidence = _upload(client, "\n".join(rows))
    with test_ctx["SessionLocal"]() as db:
        file = db.get(EvidenceFile, evidence)
        metadata = dict(file.metadata_json)
        header = dict(metadata["header_metadata"])
        assert header.pop("server_cidrs") == ["10.20.8.0/24"]
        file.metadata_json = dict(metadata, header_metadata=header)
        db.commit()

    route = f"/api/analysis/{case}/schema-mapping/{evidence}"
    mappings = client.get(route).json()["suggestions"]
    assert client.put(route, json={"mappings": mappings}).status_code == 200
    assert client.post(f"/api/analysis/{case}/run").status_code == 200
    findings = client.get(f"/api/reports/{case}/results.json").json()["findings"]
    assert any("Privileged NTLM network logon" in finding["title"] and finding["event_ids"] == ["N"]
               for finding in findings)
