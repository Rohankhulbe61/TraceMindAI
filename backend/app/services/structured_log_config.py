"""Loader for TraceMind AI structured-log detection & normalization YAML configuration."""

from copy import deepcopy
from pathlib import Path
from typing import Any, Dict

_CONFIG_PATH = Path(__file__).resolve().parent / "structured_log_config.yaml"

_DEFAULT_CONFIG: Dict[str, Any] = {
    "timezone": {"workspace_default": "UTC"},
    "clock_skew": {
        "min_anchors": 2,
        "max_mad_seconds": 10.0,
        "min_abs_median_seconds": 30.0,
        "high_confidence_n": 10,
        "medium_confidence_n": 3,
        "late_ingest_threshold_seconds": 1800,
        "causal_dns_proxy_window_seconds": 300,
        "idp_vpn_window_seconds": 300,
        "proxy_netflow_window_seconds": 300,
    },
    "context": {"min_matching_attributes": 3},
    "rules": {
        "R01": {"enabled": True, "max_edit_distance": 2},
        "R02": {"enabled": True, "click_window_seconds": 900},
        "R03": {"enabled": True, "min_pushes": 5, "window_seconds": 1800},
        "R04": {"enabled": True, "business_hour_start": 7, "business_hour_end": 20},
        "R05": {"enabled": True, "window_seconds": 1800},
        "R06": {"enabled": True},
        "R07": {
            "enabled": True,
            "suspicious_rule_keywords": ["invoice", "payment", "wire", "remittance", "bank"],
        },
        "R08": {"enabled": True, "min_distinct_dst_ports": 15, "window_seconds": 300},
        "R09": {"enabled": True, "min_spns": 2, "window_seconds": 60},
        "R10": {"enabled": True},
        "R11": {"enabled": True, "dump_window_seconds": 300},
        "R12": {"enabled": True},
        "R13": {"enabled": True},
        "R14": {"enabled": True},
        "R15": {"enabled": True},
        "R16": {"enabled": True, "min_diff_days": 1.0},
        "R17": {"enabled": True},
        "R18": {"enabled": True},
        "R19": {"enabled": True, "min_silence_seconds": 1800, "median_multiplier": 10.0},
        "R20": {"enabled": True},
        "R21": {
            "enabled": True,
            "min_events": 10,
            "jitter_cv_min": 0.03,
            "jitter_cv_max": 0.30,
            "exact_cv_max": 0.01,
        },
        "R22": {
            "enabled": True,
            "min_chunks": 10,
            "min_chunk_bytes": 1_000_000,
            "max_chunk_bytes": 100_000_000,
            "off_hours_start": 17,
            "off_hours_end": 8,
        },
        "R23": {
            "enabled": True,
            "min_distinct_labels": 20,
            "min_label_length": 30,
            "min_entropy": 3.5,
            "min_resp_len": 100,
        },
        "R24": {
            "enabled": True,
            "min_internal_rcpts": 5,
            "macro_extensions": [".xlsm", ".docm", ".pptm", ".xlsb"],
        },
        "R25": {"enabled": True, "max_days": 7},
        "R26": {
            "enabled": True,
            "min_distinct_accounts": 8,
            "max_attempts_per_account": 2,
            "min_span_seconds": 3600,
        },
        "R27": {"enabled": True},
    },
}

_CACHED_CFG: Dict[str, Any] | None = None


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_structured_log_config(config_path: Path | None = None) -> Dict[str, Any]:
    """Load YAML detection config with pure-Python defaults fallback."""
    global _CACHED_CFG
    if config_path is None and _CACHED_CFG is not None:
        return _CACHED_CFG
    target = config_path or _CONFIG_PATH
    loaded: Dict[str, Any] = {}
    if target.exists():
        try:
            import yaml

            parsed = yaml.safe_load(target.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                loaded = parsed
        except Exception:
            loaded = {}
    merged = _deep_merge(_DEFAULT_CONFIG, loaded)
    if config_path is None:
        _CACHED_CFG = merged
    return merged
