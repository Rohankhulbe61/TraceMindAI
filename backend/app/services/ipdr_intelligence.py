"""Local destination enrichment and explicitly enabled reputation lookups."""
from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path
from collections import Counter
import httpx
from app.config import BASE_DIR, settings


@lru_cache(maxsize=2)
def _reader(path):
    from geoip2.database import Reader
    return Reader(str(path))


def local_enrichment(value):
    result = {"ip": value, "country": None, "city": None, "latitude": None,
              "longitude": None, "asn": None, "organization": None, "address_type": "invalid"}
    try:
        address = ip_address(value)
        if not address.is_global:
            from ipaddress import ip_network
            documentation = ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")
            result["address_type"] = "documentation" if any(address in ip_network(n) for n in documentation) else "non-public"
            return result
        result["address_type"] = "public"
    except ValueError:
        return result
    for kind, filename in (("city", settings.geoip_city_db), ("asn", settings.geoip_asn_db)):
        path = Path(filename)
        if not path.is_absolute():
            path = BASE_DIR / path
        if not path.is_file():
            continue
        try:
            reader = _reader(str(path))
            if kind == "city":
                item = reader.city(value)
                result.update(country=item.country.name, city=item.city.name,
                              latitude=item.location.latitude, longitude=item.location.longitude,
                              accuracy_radius_km=item.location.accuracy_radius)
            else:
                item = reader.asn(value)
                result.update(asn=item.autonomous_system_number,
                              organization=item.autonomous_system_organization)
        except (ImportError, ValueError, OSError):
            continue
        except Exception as exc:
            from geoip2.errors import AddressNotFoundError
            if not isinstance(exc, AddressNotFoundError):
                raise
    return result


def destinations(records, limit=100):
    counts = Counter()
    apps = {}
    for record in records:
        row = record.structured_json or {}
        if row.get("is_duplicate"):
            continue
        ip = row.get("dest_ip")
        if ip:
            counts[ip] += 1
            apps.setdefault(ip, Counter())[row.get("application") or "Unknown"] += 1
    return [{**local_enrichment(ip), "sessions": count,
             "application": apps[ip].most_common(1)[0][0]}
            for ip, count in counts.most_common(limit)]


def assess_reputation(providers):
    """Transparent screening thresholds. Missing data remains unassessed."""
    vt = providers.get("virustotal", {})
    abuse = providers.get("abuseipdb", {})
    stats = vt.get("last_analysis_stats") or {}
    malicious = stats.get("malicious") if isinstance(stats, dict) else None
    suspicious = stats.get("suspicious") if isinstance(stats, dict) else None
    confidence = abuse.get("abuseConfidenceScore")
    reasons = []
    if isinstance(malicious, int):
        reasons.append(f"VirusTotal malicious detections: {malicious}")
    if isinstance(suspicious, int):
        reasons.append(f"VirusTotal suspicious detections: {suspicious}")
    if isinstance(confidence, (int, float)):
        reasons.append(f"AbuseIPDB confidence: {confidence}%")
    if not reasons:
        return {"level": "Unassessed", "reasons": ["No usable reputation data"]}
    if (isinstance(malicious, int) and malicious >= 3) or (isinstance(confidence, (int, float)) and confidence >= 75):
        level = "High"
    elif (isinstance(malicious, int) and malicious > 0) or (isinstance(suspicious, int) and suspicious > 0) or (isinstance(confidence, (int, float)) and confidence >= 25):
        level = "Medium"
    else:
        level = "Low"
    return {"level": level, "reasons": reasons}


def reputation(ip):
    from concurrent.futures import ThreadPoolExecutor
    if not settings.ipdr_external_lookups_enabled:
        raise PermissionError("External lookups are disabled")
    if not ip_address(ip).is_global:
        raise ValueError("A public IP is required")
    providers = [
        ("abuseipdb", settings.abuseipdb_api_key, "https://api.abuseipdb.com/api/v2/check",
         {"Key": settings.abuseipdb_api_key, "Accept": "application/json"}, {"ipAddress": ip}),
        ("virustotal", settings.virustotal_api_key, "https://www.virustotal.com/api/v3/ip_addresses/" + ip,
         {"x-apikey": settings.virustotal_api_key}, {}),
        ("ipinfo", settings.ipinfo_token, "https://ipinfo.io/" + ip + "/json",
         {"Authorization": "Bearer " + settings.ipinfo_token}, {}),
    ]

    def lookup(provider):
        name, key, url, headers, params = provider
        if not key:
            return name, {"error": "Provider not configured"}
        try:
            response = httpx.get(url, headers=headers, params=params, timeout=8)
            response.raise_for_status()
            data = response.json()
            if name == "abuseipdb":
                data = {k: data.get("data", {}).get(k) for k in
                        ("abuseConfidenceScore", "totalReports", "lastReportedAt", "usageType")}
            elif name == "virustotal":
                data = {k: data.get("data", {}).get("attributes", {}).get(k) for k in
                        ("last_analysis_stats", "reputation", "as_owner", "country")}
            else:
                data = {k: data.get(k) for k in ("ip", "hostname", "city", "region", "country", "org")}
            return name, data
        except httpx.HTTPStatusError as exc:
            return name, {"error": f"Provider returned HTTP {exc.response.status_code}"}
        except (httpx.HTTPError, ValueError, AttributeError):
            return name, {"error": "Provider unavailable"}

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = dict(pool.map(lookup, providers))
    return {"providers": results, "risk": assess_reputation(results)}


def reverse_dns(value):
    """Resolve a public destination's current PTR record on explicit request."""
    import dns.resolver
    import dns.reversename
    import dns.exception
    address = ip_address(value)
    if not address.is_global:
        raise ValueError("Reserved or private addresses cannot be resolved here")
    if not settings.ipdr_external_lookups_enabled:
        raise PermissionError("External lookups are disabled")
    try:
        answers = dns.resolver.resolve(dns.reversename.from_address(value), "PTR", lifetime=4)
        return {"hostname": str(answers[0].target).rstrip("."), "source": "Current PTR"}
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return {"hostname": None, "source": "No PTR record"}
    except dns.exception.DNSException:
        return {"hostname": None, "source": "DNS lookup unavailable"}
