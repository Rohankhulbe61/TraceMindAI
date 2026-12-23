from pathlib import Path


def test_cdr_upload_summary_filters_and_source_scope(client):
    first = client.post("/api/investigations", json={"title": "Synthetic calls"}).json()["id"]
    other = client.post("/api/investigations", json={"title": "Other case"}).json()["id"]
    route = f"/api/analysis/{first}/cdr"
    csv = (
        "A-Party,B-Party,Timestamp IST,Duration Sec,Call Type,IMEI\n"
        "001234,+15550101,2026-01-15 10:30:00,30,voice,000123\n"
        "001234,+15550101,2026-01-15 10:30:00,30,voice,000123\n"
        "+15550101,001234,2026-01-15T04:00:00Z,0,missed,\n"
        "001234,+15550101,2026-02-30 10:30:00,30,voice,\n"
    )
    data = {"investigation_id": first, "require_cdr": "true"}
    unrelated = client.post("/api/evidence/upload", data=data,
                            files={"files": ("ledger.csv", "name,amount\nA,2\n", "text/csv")})
    assert unrelated.status_code == 422
    assert client.get("/api/evidence", params={"investigation_id": first}).json() == []

    response = client.post("/api/evidence/upload", data=data, files={"files": ("calls.csv", csv, "text/csv")})
    assert response.status_code == 201, response.text
    evidence_id = response.json()[0]["id"]
    source = client.get(route).json()[0]
    assert source["id"] == evidence_id
    quality = source["quality"]
    assert (quality["rows_read"], quality["rows_accepted"], quality["duplicates"], quality["rows_rejected"]) == (4, 2, 1, 1)

    base = f"{route}/{evidence_id}"
    summary = client.get(f"{base}/summary").json()
    assert summary["hours_utc"][4:6] == [1, 1]
    assert summary["total_duration_seconds"] == 30
    assert summary["duration_count"] == 2
    assert summary["unique_parties"] == 2
    assert summary["top_pairs"] == [{"party_a": "+15550101", "party_b": "001234", "count": 2}]

    records = client.get(f"{base}/records", params={"party": "001-234"}).json()
    assert records["total"] == 2
    assert [row["source_location"] for row in records["records"]] == ["Line 4", "Line 2"]
    assert records["records"][1]["imei"] == "000123"
    assert records["records"][1]["timestamp_utc"] == "2026-01-15T05:00:00+00:00"
    assert client.get(f"{base}/records", params={"party": "1234"}).json()["total"] == 0
    assert client.get(f"/api/analysis/{other}/cdr/{evidence_id}/records").status_code == 404


def test_cdr_sample_graph_weights_and_utc_heatmap(client):
    sample = Path(__file__).parent / "fixtures" / "cdr_sample.csv"
    investigation = client.post("/api/investigations", json={"title": "CDR visualizations"}).json()["id"]
    response = client.post(
        "/api/evidence/upload",
        data={"investigation_id": investigation, "require_cdr": "true"},
        files={"files": (sample.name, sample.read_bytes(), "text/csv")},
    )
    assert response.status_code == 201, response.text
    source = response.json()[0]["id"]
    summary = client.get(f"/api/analysis/{investigation}/cdr/{source}/summary").json()
    assert summary["pair_count"] == 3
    assert summary["top_pairs"] == [
        {"party_a": "+12025550101", "party_b": "+12025550102", "count": 3},
        {"party_a": "+12025550102", "party_b": "+12025550103", "count": 2},
        {"party_a": "+12025550103", "party_b": "+12025550103", "count": 1},
    ]
    heatmap = summary["activity_utc"]
    assert len(heatmap) == 7
    assert all(len(day) == 24 for day in heatmap)
    assert {(day, hour): count for day, cells in enumerate(heatmap)
            for hour, count in enumerate(cells) if count} == {
        (0, 4): 2,
        (3, 18): 2,  # Friday 00:15 IST is Thursday 18:45 UTC.
        (4, 4): 1,
        (6, 23): 1,
    }
    assert sum(map(sum, heatmap)) == 6


def test_device_analysis_across_cdr_files(client):
    investigation = client.post("/api/investigations", json={"title": "CDR devices"}).json()["id"]
    other = client.post("/api/investigations", json={"title": "Separate devices"}).json()["id"]
    fixtures = Path(__file__).parent / "fixtures"
    ids = {}
    for name, destination in [
        ("cdr_devices_before.csv", investigation),
        ("cdr_devices_after.csv", investigation),
        ("cdr_devices_after.csv", other),
    ]:
        response = client.post(
            "/api/evidence/upload", data={"investigation_id": destination, "require_cdr": "true"},
            files={"files": (name, (fixtures / name).read_bytes(), "text/csv")},
        )
        assert response.status_code == 201, response.text
        ids[(destination, name)] = response.json()[0]["id"]

    route = f"/api/analysis/{investigation}/cdr/devices"
    result = client.get(route).json()
    assert result["source_count"] == 2
    assert result["identifier_rows"] == 9
    assert result["unassigned_rows"] == 2
    assert result["ambiguous_times"] == 1
    assert result["shared_device_count"] == 3
    device = result["shared_devices"][0]
    assert (device["imei"], device["number_count"], device["imsi_count"], device["source_count"]) == (
        "000000000000001", 2, 3, 2,
    )
    assert result["sim_change_count"] == 1
    change = result["sim_changes"][0]
    assert change["number"] == "+12025550101"
    for side, name, sim in [
        ("before", "cdr_devices_before.csv", "001010000000001"),
        ("after", "cdr_devices_after.csv", "001010000000002"),
    ]:
        assert change[side]["imsi"] == sim
        assert change[side]["evidence_id"] == ids[(investigation, name)]
        assert change[side]["source_location"] == "Line 2"
    caller_result = client.get(route, params={"fallback_party": "caller"}).json()
    assert caller_result["unassigned_rows"] == 0
    assert {change["number"] for change in caller_result["sim_changes"]} == {"+12025550101", "+12025550105"}
    isolated = client.get(f"/api/analysis/{other}/cdr/devices").json()
    assert isolated["source_count"] == 1
    assert [change["number"] for change in isolated["sim_changes"]] == ["+12025550104"]
    assert all(
        side["evidence_id"] == ids[(other, "cdr_devices_after.csv")]
        for change in isolated["sim_changes"] for side in (change["before"], change["after"])
    )


def test_tower_playback_uses_subscriber_scope_and_source_coordinates(client):
    investigation = client.post("/api/investigations", json={"title": "CDR towers"}).json()["id"]
    other = client.post("/api/investigations", json={"title": "Different tower case"}).json()["id"]
    sample = Path(__file__).parent / "fixtures" / "cdr_towers_sample.csv"
    response = client.post(
        "/api/evidence/upload",
        data={"investigation_id": investigation, "require_cdr": "true"},
        files={"files": (sample.name, sample.read_bytes(), "text/csv")},
    )
    assert response.status_code == 201, response.text
    source = response.json()[0]["id"]
    route = f"/api/analysis/{investigation}/cdr/{source}/towers"
    params = {"subscriber": "+919000000201"}
    result = client.get(route, params=params).json()
    assert result["observation_count"] == 9
    steps = result["steps"]
    assert result["total_steps"] == len(steps) == 6
    assert [step["timestamp_utc"][11:16] for step in steps] == ["04:30", "04:35", "04:37", "04:39", "04:42", "04:44"]
    towers = result["towers"]
    assert [[(towers[item["tower_index"]]["cell_id"], towers[item["tower_index"]]["lac"])
             for item in step["observations"]] for step in steps] == [
        [("101", "10")], [("102", "10")], [("103", "10")], [("104", "10")],
        [("101", "10"), ("102", "10")], [("101", "11")],
    ]
    assert [tower["coordinate_status"] for tower in towers] == ["mapped", "mapped", "missing", "conflicting", "mapped"]
    assert steps[0]["observations"][0]["source_location"] == "Line 2"
    assert towers[0]["coordinate_source"]["source_location"] == "Line 3"
    assert towers[0]["latitude"] == 28.6139
    assert towers[0]["longitude"] == 77.209
    assert all("latitude" not in tower for tower in towers if tower["coordinate_status"] != "mapped")
    fallback = client.get(route, params={**params, "fallback_party": "caller"}).json()
    assert fallback["observation_count"] == 10
    assert fallback["towers"][-1]["cell_id"] == "108"
    assert client.get(f"/api/analysis/{other}/cdr/{source}/towers", params=params).status_code == 404
    assert client.get(route, params={"subscriber": "unknown"}).status_code == 422


def test_anomaly_rules_and_citations(client):
    case = client.post("/api/investigations", json={"title": "Call patterns"}).json()["id"]
    sample = Path(__file__).parent / "fixtures" / "cdr_anomalies.csv"
    uploaded = client.post("/api/evidence/upload", data={"investigation_id": case, "require_cdr": "true"},
                           files={"files": (sample.name, sample.read_bytes(), "text/csv")})
    source = uploaded.json()[0]["id"]
    route = f"/api/analysis/{case}/cdr/{source}/anomalies"
    params = {"party": "+12025550101"}
    result = client.get(route, params=params).json()
    assert result["calls"] == 7 and result["excluded"] == 1
    assert result["counts"] == {"spike": 1, "short_calls": 1, "new_contact": 1}
    findings = {item["kind"]: item for item in result["findings"]}
    assert findings["spike"]["prior_calls"] == 2
    assert findings["new_contact"]["contact"] == "+12025550103"
    preview = client.get(f"/api/evidence/{source}/preview").json()
    ids = {row["id"]: row["page_or_row"] for row in preview["records"]}
    for kind, lines in {"new_contact": [4], "short_calls": [4, 5, 6], "spike": [4, 5, 6, 7, 8]}.items():
        assert [ids[row["record_id"]] for row in findings[kind]["rows"]] == [f"Line {line}" for line in lines]
    assert client.get(route, params={**params, "kind": "short_calls"}).json()["total"] == 1
    assert client.get(route, params={"party": "+12025550102"}).json()["total"] == 0
    assert client.get(route, params={"party": "bad"}).status_code == 422
