from types import SimpleNamespace
import math
from pathlib import Path
from unittest.mock import MagicMock

from app.config import settings
from app.services.cdr_tower_analysis import _coordinates
from app.services.ipdr_intelligence import assess_reputation, destinations, local_enrichment


def test_nonpublic_location_is_unknown():
    for ip in ("10.0.0.1", "127.0.0.1", "169.254.1.1", "172.16.0.1", "192.168.1.1", "224.0.0.1", "0.0.0.0", "::1", "fe80::1", "ff02::1", "::ffff:192.168.1.1"):
        result = local_enrichment(ip)
        assert result["address_type"] == "non-public"
        assert result["latitude"] is None
        assert result["longitude"] is None
        assert result["organization"] is None
        assert result["accuracy_radius_km"] is None


def test_invalid_ip_returns_consistent_schema():
    result = local_enrichment("not-an-ip")
    assert result == {
        "ip": "not-an-ip",
        "country": None,
        "city": None,
        "latitude": None,
        "longitude": None,
        "accuracy_radius_km": None,
        "asn": None,
        "organization": None,
        "address_type": "invalid",
    }


def test_destinations_excludes_duplicates():
    records = [
        SimpleNamespace(structured_json={"dest_ip": "192.0.2.1", "application": "HTTPS"}),
        SimpleNamespace(structured_json={"dest_ip": "192.0.2.1", "is_duplicate": True}),
    ]
    result = destinations(records)
    assert len(result) == 1
    assert result[0]["sessions"] == 1
    assert result[0]["application"] == "HTTPS"


def test_documentation_addresses_are_labeled():
    for ip in ("192.0.2.38", "198.51.100.44", "203.0.113.42", "2001:db8::1", "::ffff:192.0.2.1"):
        result = local_enrichment(ip)
        assert result["address_type"] == "documentation"
        assert result["latitude"] is None


def test_risk_screening():
    assert assess_reputation({})["level"] == "Unassessed"
    assert assess_reputation({"virustotal": {"last_analysis_stats": {"malicious": 3}}})["level"] == "High"
    assert assess_reputation({"abuseipdb": {"abuseConfidenceScore": 30}})["level"] == "Medium"
    assert assess_reputation({"virustotal": {"last_analysis_stats": {"malicious": 0, "suspicious": 0}}})["level"] == "Low"
    assert assess_reputation({"virustotal": {"error": "Provider returned HTTP 429"}})["level"] == "Unassessed"


def test_missing_geolite_database_is_graceful(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "geoip_city_db", str(tmp_path / "missing-city.mmdb"))
    monkeypatch.setattr(settings, "geoip_asn_db", str(tmp_path / "missing-asn.mmdb"))
    for ip in ("8.8.8.8", "2001:4860:4860::8888"):
        result = local_enrichment(ip)
        assert result["address_type"] == "public"
        assert result["latitude"] is None
        assert result["longitude"] is None
        assert result["country"] is None
        assert result["asn"] is None


def test_corrupt_geolite_database_is_graceful(monkeypatch, tmp_path):
    bad_city = tmp_path / "corrupt-city.mmdb"
    bad_city.write_bytes(b"not a valid mmdb file")
    monkeypatch.setattr(settings, "geoip_city_db", str(bad_city))
    monkeypatch.setattr(settings, "geoip_asn_db", str(tmp_path / "missing-asn.mmdb"))
    result = local_enrichment("8.8.8.8")
    assert result["address_type"] == "public"
    assert result["latitude"] is None
    assert result["longitude"] is None


def test_geolite_coordinate_validation_and_zero_coordinates(monkeypatch, tmp_path):
    city_db = tmp_path / "GeoLite2-City.mmdb"
    asn_db = tmp_path / "GeoLite2-ASN.mmdb"
    city_db.write_bytes(b"stub")
    asn_db.write_bytes(b"stub")
    monkeypatch.setattr(settings, "geoip_city_db", str(city_db))
    monkeypatch.setattr(settings, "geoip_asn_db", str(asn_db))

    mock_city_responses = {
        "8.8.8.8": SimpleNamespace(
            country=SimpleNamespace(name="Null Island"),
            city=SimpleNamespace(name="Origin"),
            location=SimpleNamespace(latitude=0.0, longitude=0.0, accuracy_radius=100),
        ),
        "1.1.1.1": SimpleNamespace(
            country=SimpleNamespace(name="Australia"),
            city=SimpleNamespace(name="BadLat"),
            location=SimpleNamespace(latitude=95.0, longitude=10.0, accuracy_radius=10),
        ),
        "9.9.9.9": SimpleNamespace(
            country=SimpleNamespace(name="Example"),
            city=SimpleNamespace(name="NaNCoords"),
            location=SimpleNamespace(latitude=math.nan, longitude=10.0, accuracy_radius=10),
        ),
        "2001:4860:4860::8888": SimpleNamespace(
            country=SimpleNamespace(name="United States"),
            city=SimpleNamespace(name="Mountain View"),
            location=SimpleNamespace(latitude=37.386, longitude=-122.0838, accuracy_radius=50),
        ),
    }

    fake_reader = MagicMock()
    fake_reader.city.side_effect = lambda ip: mock_city_responses[ip]
    fake_reader.asn.return_value = SimpleNamespace(autonomous_system_number=15169, autonomous_system_organization="GOOGLE")
    monkeypatch.setattr("app.services.ipdr_intelligence._reader", lambda _path: fake_reader)

    zero_res = local_enrichment("8.8.8.8")
    assert zero_res["latitude"] == 0.0
    assert zero_res["longitude"] == 0.0
    assert zero_res["asn"] == 15169
    assert zero_res["organization"] == "GOOGLE"

    bad_lat = local_enrichment("1.1.1.1")
    assert bad_lat["latitude"] is None and bad_lat["longitude"] is None

    nan_coords = local_enrichment("9.9.9.9")
    assert nan_coords["latitude"] is None and nan_coords["longitude"] is None

    ipv6 = local_enrichment("2001:4860:4860::8888")
    assert ipv6["address_type"] == "public"
    assert ipv6["latitude"] == 37.386 and ipv6["longitude"] == -122.0838


def test_cdr_tower_coordinate_validation():
    assert _coordinates({"tower_latitude": "0", "tower_longitude": "0"}) == (0.0, 0.0)
    assert _coordinates({"tower_latitude": "nan", "tower_longitude": "10"}) is None
    assert _coordinates({"tower_latitude": "inf", "tower_longitude": "10"}) is None
    assert _coordinates({"tower_latitude": "91", "tower_longitude": "10"}) is None
    assert _coordinates({"tower_latitude": "10", "tower_longitude": "-181"}) is None


def test_ipdr_destinations_endpoint_contract(client):
    fixture = Path(__file__).parent / "fixtures" / "ipdr_planted.csv"
    client.post("/api/investigations", json={"id": "IPDR-DEST", "title": "Destinations API"})
    client.post(
        "/api/evidence/upload",
        data={"investigation_id": "IPDR-DEST"},
        files=[("files", ("ipdr_planted.csv", fixture.read_bytes(), "text/csv"))],
    )
    client.post("/api/analysis/IPDR-DEST/run", json={})
    resp = client.get("/api/analysis/IPDR-DEST/ipdr/destinations")
    assert resp.status_code == 200
    payload = resp.json()
    assert isinstance(payload["external_enabled"], bool)
    assert isinstance(payload["destinations"], list) and len(payload["destinations"]) > 0
    for item in payload["destinations"]:
        assert {"ip", "country", "city", "latitude", "longitude", "accuracy_radius_km", "asn", "organization", "address_type", "sessions", "application"} <= item.keys()
