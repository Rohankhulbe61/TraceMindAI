"""Local destination enrichment and explicitly enabled reputation lookups."""
from collections import Counter
from functools import lru_cache
from ipaddress import ip_address, ip_network
import math
from pathlib import Path
import httpx
from app.config import BASE_DIR, settings

_DOCUMENTATION_NETWORKS = tuple(
    ip_network(cidr) for cidr in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")
)


def _unwrap_address(address):
    return getattr(address, "ipv4_mapped", None) or address


def _is_public_routable(address) -> bool:
    effective = _unwrap_address(address)
    return bool(
        effective.is_global
        and not effective.is_multicast
        and not effective.is_unspecified
        and not effective.is_reserved
        and not effective.is_loopback
        and not effective.is_link_local
    )


def _valid_coordinates(latitude, longitude) -> tuple[float, float] | None:
    if isinstance(latitude, bool) or isinstance(longitude, bool):
        return None
    try:
        lat = float(latitude)
        lon = float(longitude)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    return lat, lon


@lru_cache(maxsize=4)
def _reader(path):
    from geoip2.database import Reader
    return Reader(str(path))


def local_enrichment(value):
    result = {
        "ip": value,
        "country": None,
        "city": None,
        "latitude": None,
        "longitude": None,
        "accuracy_radius_km": None,
        "asn": None,
        "organization": None,
        "address_type": "invalid",
    }
    try:
        address = ip_address(str(value or "").strip())
    except ValueError:
        return result

    effective = _unwrap_address(address)
    if not _is_public_routable(address):
        result["address_type"] = (
            "documentation" if any(effective in net for net in _DOCUMENTATION_NETWORKS) else "non-public"
        )
        return result

    result["address_type"] = "public"
    lookup_ip = str(effective)
    for kind, filename in (("city", settings.geoip_city_db), ("asn", settings.geoip_asn_db)):
        if not filename:
            continue
        path = Path(filename)
        if not path.is_absolute():
            path = BASE_DIR / path
        if not path.is_file():
            continue
        try:
            reader = _reader(str(path))
            if kind == "city":
                item = reader.city(lookup_ip)
                coords = _valid_coordinates(item.location.latitude, item.location.longitude)
                radius = item.location.accuracy_radius
                valid_radius = (
                    int(radius)
                    if isinstance(radius, (int, float))
                    and not isinstance(radius, bool)
                    and math.isfinite(radius)
                    and radius >= 0
                    else None
                )
                result["country"] = item.country.name
                result["city"] = item.city.name
                if coords is not None:
                    result["latitude"], result["longitude"] = coords
                    result["accuracy_radius_km"] = valid_radius
            else:
                item = reader.asn(lookup_ip)
                asn = item.autonomous_system_number
                result["asn"] = int(asn) if isinstance(asn, int) and not isinstance(asn, bool) else None
                result["organization"] = item.autonomous_system_organization
        except (ImportError, ValueError, OSError):
            continue
        except Exception as exc:
            from geoip2.errors import GeoIP2Error
            from maxminddb import InvalidDatabaseError
            if isinstance(exc, (GeoIP2Error, InvalidDatabaseError)):
                continue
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
    address = ip_address(str(ip or "").strip())
    if not _is_public_routable(address):
        raise ValueError("A public IP is required")
    lookup_ip = str(_unwrap_address(address))
    providers = [
        ("abuseipdb", settings.abuseipdb_api_key, "https://api.abuseipdb.com/api/v2/check",
         {"Key": settings.abuseipdb_api_key, "Accept": "application/json"}, {"ipAddress": lookup_ip}),
        ("virustotal", settings.virustotal_api_key, "https://www.virustotal.com/api/v3/ip_addresses/" + lookup_ip,
         {"x-apikey": settings.virustotal_api_key}, {}),
        ("ipinfo", settings.ipinfo_token, "https://ipinfo.io/" + lookup_ip + "/json",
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
    address = ip_address(str(value or "").strip())
    if not _is_public_routable(address):
        raise ValueError("Reserved or private addresses cannot be resolved here")
    if not settings.ipdr_external_lookups_enabled:
        raise PermissionError("External lookups are disabled")
    try:
        answers = dns.resolver.resolve(dns.reversename.from_address(str(_unwrap_address(address))), "PTR", lifetime=4)
        return {"hostname": str(answers[0].target).rstrip("."), "source": "Current PTR"}
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return {"hostname": None, "source": "No PTR record"}
    except dns.exception.DNSException:
        return {"hostname": None, "source": "DNS lookup unavailable"}
