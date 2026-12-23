from types import SimpleNamespace
from app.services.ipdr_intelligence import destinations, local_enrichment


def test_nonpublic_location_is_unknown():
    result = local_enrichment("192.0.2.1")
    assert result["latitude"] is None
    assert result["organization"] is None


def test_destinations_excludes_duplicates():
    records = [SimpleNamespace(structured_json={"dest_ip": "192.0.2.1", "application": "HTTPS"}),
               SimpleNamespace(structured_json={"dest_ip": "192.0.2.1", "is_duplicate": True})]
    result = destinations(records)
    assert len(result) == 1
    assert result[0]["sessions"] == 1
    assert result[0]["application"] == "HTTPS"


def test_documentation_addresses_are_labeled():
    for ip in ("192.0.2.38", "198.51.100.44", "203.0.113.42", "2001:db8::1"):
        result = local_enrichment(ip)
        assert result["address_type"] == "documentation"
        assert result["latitude"] is None
