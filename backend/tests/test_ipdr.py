"""End-to-end and rule-level regression for IPDR, using synthetic source data only."""

import csv
from pathlib import Path

import pymupdf

from app.services.extraction_service import extract_evidence_content
from app.services.ipdr_service import analyze_ipdr, attribute, subscriber_graph

FIXTURE = Path(__file__).parent / "fixtures" / "ipdr_planted.csv"


def test_streamed_ipdr_accounting_and_explicit_ist():
    text, quality, rows = extract_evidence_content(FIXTURE, "CSV")
    assert quality["is_ipdr"]
    assert quality["rows_read"] == 190
    assert quality["rows_accepted"] == 189
    assert quality["rows_rejected"] == 1
    assert quality["rejection_reasons"] == {"invalid uplink_bytes": 1}
    assert quality["duplicates"] == 1
    assert rows[-1]["structured_json"]["source_row"] == 190
    assert rows[0]["structured_json"]["msisdn"] == "919000000001"
    assert rows[0]["timezone_detected"] == "IST (+05:30, source column)"
    assert rows[0]["timestamp_normalized"].hour == 3
    assert "IPDR-0001" not in text


def test_20k_rows_do_not_truncate(tmp_path):
    path = tmp_path / "large.csv"
    with FIXTURE.open(newline="", encoding="utf-8") as source:
        first = next(csv.DictReader(source))
    with path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=list(first))
        writer.writeheader()
        for index in range(20_000):
            writer.writerow({**first, "record_id": str(index), "msisdn": f"919{index:09d}",
                             "imsi": f"404{index:012d}", "imei": f"356{index:012d}"})
    assert path.stat().st_size > 500_000
    _, quality, rows = extract_evidence_content(path, "CSV")
    assert quality["rows_read"] == quality["rows_accepted"] == len(rows) == 20_000
    assert rows[-1]["structured_json"]["record_id"] == "19999"
    assert analyze_ipdr(rows, quality)["totals"]["sessions"] == 20_000


def test_planted_leads_normal_exclusion_and_exact_attribution():
    _, quality, rows = extract_evidence_content(FIXTURE, "CSV")
    result = analyze_ipdr(rows, quality)
    assert result["totals"]["sessions"] == 188
    assert result["leads"][0]["kind"] == "session_upload"
    assert "500.0 MB" in result["leads"][0]["what_happened"]
    assert "median session" in result["leads"][0]["compared_with"]
    assert all(l["source_rows"] and l["innocent_explanation"] and l["next_record"] for l in result["leads"])
    assert any(l["kind"] == "shared_imei" for l in result["leads"])
    assert any(l["kind"] == "rare_destination" and "3 subscriber" in l["what_happened"] for l in result["leads"])
    rows_by_number = {row["structured_json"]["source_row"]: row["structured_json"] for row in rows}
    shared = next(l for l in result["leads"] if l["kind"] == "shared_imei")
    assert {rows_by_number[n]["msisdn"] for n in shared["source_rows"]} == {"919000000001", "919000000002"}
    rare = next(l for l in result["leads"] if l["kind"] == "rare_destination" and "3 subscriber" in l["what_happened"])
    assert {rows_by_number[n]["msisdn"] for n in rare["source_rows"]} == {
        "919000000001", "919000000002", "919000000003"}
    assert any(l["kind"] == "unusual_night" for l in result["leads"])
    assert all("919000000006" not in l["msisdn"] for l in result["leads"])
    assert any(set(x["source_rows"]) == {188, 189} for x in result["attribution_summary"]["examples"])
    match = attribute(rows, "203.0.113.10", 49999, "TCP", "2026-01-09 09:07:00")
    assert match["ambiguous"] and len(match["subscribers"]) == 2
    assert {m["source_row"] for m in match["matches"]} == {188, 189}
    assert attribute(rows, "203.0.113.10", 49999, "UDP", "2026-01-09 09:07:00")["status"] == "no match"
    assert attribute(rows, "203.0.113.10", 49999, "TCP", "2026-01-09 10:07:00")["status"] == "no match"
    assert attribute(rows, "203.0.113.10", 49999, "TCP", "2026-01-09 09:10:00")["subscribers"] == ["919000000002"]
    graph = subscriber_graph(rows, "919000000001", cap=2)
    assert graph["shown"] == 2 and graph["total"] > 2
    assert len({(e["kind"], e["value"]) for e in graph["edges"]}) == 2


def test_no_manufactured_leads_and_identifier_strings(tmp_path):
    with FIXTURE.open(newline="", encoding="utf-8") as source:
        first = next(csv.DictReader(source))
    path = tmp_path / "quiet.csv"
    with path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=list(first))
        writer.writeheader()
        writer.writerow({**first, "msisdn": "0012345", "imsi": "000012345", "imei": "000000123456789",
                         "start_time_ist": "2026-01-01 12:00:00", "end_time_ist": "2026-01-01 12:10:00"})
    _, quality, rows = extract_evidence_content(path, "CSV")
    assert rows[0]["structured_json"]["msisdn"] == "0012345"
    assert rows[0]["structured_json"]["imsi"] == "000012345"
    assert rows[0]["structured_json"]["imei"] == "000000123456789"
    assert analyze_ipdr(rows, quality)["leads"] == []


def test_regular_connections_and_one_number_with_several_handsets(tmp_path):
    with FIXTURE.open(newline="", encoding="utf-8") as source:
        first = next(csv.DictReader(source))
    path = tmp_path / "beacon.csv"
    with path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=list(first))
        writer.writeheader()
        for index in range(6):
            hour = 10 + index
            writer.writerow({**first, "record_id": str(index), "start_time_ist": f"2026-01-01 {hour:02d}:00:00",
                             "end_time_ist": f"2026-01-01 {hour:02d}:10:00",
                             "imei": "356000000000002" if index == 5 else first["imei"]})
    _, quality, rows = extract_evidence_content(path, "CSV")
    kinds = {lead["kind"] for lead in analyze_ipdr(rows, quality)["leads"]}
    assert kinds == {"regular_connections", "multiple_imeis"}


def test_ipdr_api_pdf_and_source_export(client):
    response = client.post("/api/investigations", json={"id": "IPDR-SYN", "title": "Synthetic IPDR case"})
    assert response.status_code == 201, response.text
    uploaded = client.post("/api/evidence/upload", data={"investigation_id": "IPDR-SYN"},
                           files=[("files", ("ipdr_planted.csv", FIXTURE.read_bytes(), "text/csv"))])
    assert uploaded.status_code == 201, uploaded.text
    evidence_id = uploaded.json()[0]["id"]
    assert uploaded.json()[0]["metadata_json"]["rows_read"] == 190
    run = client.post("/api/analysis/IPDR-SYN/run", json={})
    assert run.status_code == 200, run.text
    assert run.json()["records_analyzed"] == 188
    assert run.json()["nlp_backend"] == "none"
    assert run.json()["ecve_findings_created"] == 0
    assert run.json()["ipdr_leads_created"] == 7
    ipdr = client.get("/api/analysis/IPDR-SYN/ipdr")
    assert ipdr.status_code == 200 and len(ipdr.json()["leads"]) >= 4
    assert client.get("/api/analysis/IPDR-SYN/ipdr/subscriber/919000000006").status_code == 200
    attr = client.get("/api/analysis/IPDR-SYN/ipdr/attribution", params={
        "public_ip": "203.0.113.10", "public_port": 49999, "protocol": "TCP", "at_ist": "2026-01-09 09:07:00"})
    assert attr.status_code == 200 and attr.json()["ambiguous"]
    source = client.get("/api/analysis/IPDR-SYN/ipdr/rows", params={"numbers": "188,189"})
    assert source.status_code == 200 and len(source.json()["rows"]) == 2
    original = client.get(f"/api/reports/IPDR-SYN/ipdr-source/{evidence_id}.csv")
    assert original.status_code == 200 and original.content == FIXTURE.read_bytes()
    report = client.post("/api/reports/IPDR-SYN/generate")
    assert report.status_code == 200, report.text
    pdf = pymupdf.open(stream=report.content, filetype="pdf")
    assert 7 <= len(pdf) <= 12
    body = "\n".join(page.get_text() for page in pdf)
    assert "500.0 MB" in body and "Data quality" in body and "Attribution lookups" in body
    assert "IPDR-0001" not in body and "request email headers" not in body.lower()
