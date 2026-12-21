"""Suggest, apply, and measure structured log schema mappings."""

from collections import Counter
from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path

import yaml


@lru_cache(maxsize=1)
def _config():
    return yaml.safe_load(Path(__file__).with_name("schema_mapping.yaml").read_text(encoding="utf-8"))


def _is_ip(value):
    try:
        ip_address(str(value))
        return True
    except ValueError:
        return False


def normalize_aliases(fields, existing=None):
    aliases = dict(existing or {})
    for target, keys in _config()["fields"].items():
        for key in keys:
            value = fields.get(key)
            if value in (None, "", "-") or (key == "client" and not _is_ip(value)):
                continue
            aliases[target] = str(value)
            break
    return aliases


def _suggest_pair(event):
    config = _config()
    source, event_type = event["source"], event["type"]
    mapping = config["types"].get(event_type.lower(), {})
    canonical_type = mapping.get("values", {}).get(
        str(event["fields"].get(mapping.get("field"), "")).lower(), mapping.get("default", event_type.upper())
    )
    canonical_source = mapping.get("source") or config["sources"].get(source.lower(), source)
    return canonical_source, canonical_type


def suggest_mapping(events):
    counts = Counter(
        (event["source"], event["type"], *_suggest_pair(event))
        for event in events if event["source"] and event["type"]
    )
    return [
        {"source": source, "type": typ, "canonical_source": target, "canonical_type": target_type, "sample_count": count}
        for (source, typ, target, target_type), count in sorted(counts.items())
        if (source, typ) != (target, target_type)
    ]


def canonicalize_event(event, confirmed_mapping=None):
    source = event.get("original_source", event["source"])
    typ = event.get("original_type", event["type"])
    if confirmed_mapping:
        target, target_type = _suggest_pair(dict(event, source=source, type=typ))
        for row in confirmed_mapping:
            if (source, typ, target, target_type) == (
                row["source"], row["type"], row["canonical_source"], row["canonical_type"]
            ):
                source, typ = target, target_type
                break
    fields = dict(event["fields"])
    if (source, typ) != (event["source"], event["type"]):
        for canonical, alias in {
            "query": "qname", "cmdline": "cmd", "items_read": "count", "ticket_id": "ticket",
            "id": "ticket", "summary": "scope", "attachment": "attach", "bytes": "size",
            "result": "outcome", "service": "svcname",
        }.items():
            if canonical not in fields and alias in fields:
                fields[canonical] = fields[alias]
    return dict(
        event, source=source, type=typ, fields=fields,
        original_source=event.get("original_source", event["source"]),
        original_type=event.get("original_type", event["type"]),
        aliases=normalize_aliases(event["fields"], event.get("aliases")),
    )


def schema_coverage(events, recognized_pairs):
    total = Counter()
    recognized = Counter()
    for event in events:
        if event.get("is_duplicate"):
            continue
        pair = (event["original_source"], event["original_type"])
        total[pair] += 1
        if (event["source"], event["type"]) in recognized_pairs:
            recognized[pair] += 1
    unrecognized = [
        {"source": source, "type": typ, "event_count": count - recognized[source, typ]}
        for (source, typ), count in sorted(total.items()) if recognized[source, typ] < count
    ]
    return {
        "event_share": sum(recognized.values()) / max(1, sum(total.values())),
        "pair_share": (len(total) - len(unrecognized)) / max(1, len(total)),
        "pair_count": len(total),
        "unrecognized": unrecognized,
    }
