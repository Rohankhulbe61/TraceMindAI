"""Clock-skew estimation, ingestion-order anomaly detection, and ordering sanity checks (WI-04)."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import re
import statistics
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _median_mad(values: List[float]) -> Tuple[float, float]:
    if not values:
        return 0.0, 0.0
    med = float(statistics.median(values))
    abs_devs = [abs(v - med) for v in values]
    mad = float(statistics.median(abs_devs)) if abs_devs else 0.0
    return med, mad


def _url_host(url: str) -> str:
    if not url:
        return ""
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def _confidence_label(n: int, cfg: Dict[str, Any]) -> str:
    if n >= int(cfg.get("high_confidence_n", 10)):
        return "HIGH"
    if n >= int(cfg.get("medium_confidence_n", 3)):
        return "MEDIUM"
    return "LOW"


def analyze_clock_and_ingestion(
    events: List[Dict[str, Any]],
    header_metadata: Dict[str, Any],
    cfg: Dict[str, Any],
) -> Dict[str, Any]:
    """Estimate clock skew, detect late-ingested batches, and flag effect-before-cause ordering anomalies.

    Mutates event dicts additively (never overwriting ts_raw / ts_utc):
      - ts_recorded_utc: original UTC datetime before skew adjustment
      - ts_corrected_utc: adjusted UTC datetime when skew correction is applied (else ts_recorded_utc)
      - skew_applied_seconds: float offset added to recorded time (i.e., -estimated_skew)
      - skew_status: 'ALIGNED' | 'VERIFIED_CORRECTED' | 'UNVERIFIED_CLOCK'
      - late_ingest: bool
    """
    skew_cfg = (cfg or {}).get("clock_skew", {})
    min_anchors = int(skew_cfg.get("min_anchors", 2))
    max_mad = float(skew_cfg.get("max_mad_seconds", 10.0))
    min_abs_med = float(skew_cfg.get("min_abs_median_seconds", 30.0))
    late_thr = float(skew_cfg.get("late_ingest_threshold_seconds", 1800.0))
    dns_proxy_win = float(skew_cfg.get("causal_dns_proxy_window_seconds", 300.0))
    idp_vpn_win = float(skew_cfg.get("idp_vpn_window_seconds", 300.0))
    pf_win = float(skew_cfg.get("proxy_netflow_window_seconds", 300.0))

    distinct_events = [e for e in events if not e.get("is_duplicate")]
    ip_to_host = (header_metadata or {}).get("ip_to_host", {})

    for ev in events:
        rec_dt = _as_utc(ev.get("ts_utc"))
        ev["ts_recorded_utc"] = rec_dt
        ev["ts_corrected_utc"] = rec_dt
        ev["skew_applied_seconds"] = 0.0
        ev["skew_status"] = "ALIGNED"
        ev["late_ingest"] = False

    # ------------------------------------------------------------------
    # 1. Anchor Pairing
    # ------------------------------------------------------------------
    idp_success_by_key: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    dns_by_user_query: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    netflow_by_bytes: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    netflow_smb_by_dst: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    edr_file_create_by_host: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    proxy_exact_cadence: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = defaultdict(list)

    for ev in distinct_events:
        dt = ev["ts_recorded_utc"]
        if dt is None:
            continue
        src = ev["source"]
        typ = ev["type"]
        f = ev["fields"]
        al = ev["aliases"]

        if src == "IDP" and typ == "AUTH_SUCCESS" and al.get("actor_user") and al.get("src_addr"):
            idp_success_by_key[(al["actor_user"], al["src_addr"])].append(ev)
        elif src == "DNS" and typ == "DNS_QUERY" and al.get("actor_user") and f.get("query"):
            dns_by_user_query[(al["actor_user"], str(f["query"]).lower())].append(ev)
        elif src == "NetFlow" and typ == "NET_CONN":
            b_val = f.get("bytes")
            if isinstance(b_val, int) and b_val > 0:
                netflow_by_bytes[b_val].append(ev)
            if str(f.get("protocol") or "").upper() == "SMB" or f.get("dst_port") == 445:
                dst_ip = al.get("dst_addr") or ""
                if dst_ip and isinstance(b_val, int) and b_val > 10_000_000:
                    netflow_smb_by_dst[dst_ip].append(ev)
        elif src == "EDR" and typ == "FILE_CREATE" and al.get("host"):
            edr_file_create_by_host[al["host"]].append(ev)
        elif src == "Proxy" and typ == "PROXY_CONN" and f.get("dst"):
            proxy_exact_cadence[(str(al.get("src_addr") or ""), str(f["dst"]), str(f.get("ua") or ""))].append(ev)

    # 1a. IDP AUTH_SUCCESS <-> VPN VPN_CONNECT (delta = t_vpn - t_idp)
    idp_vpn_deltas: List[float] = []
    ordering_anomalies: List[Dict[str, Any]] = []
    for ev in distinct_events:
        if ev["source"] == "VPN" and ev["type"] == "VPN_CONNECT" and ev["ts_recorded_utc"]:
            key = (ev["aliases"].get("actor_user") or "", ev["aliases"].get("src_addr") or "")
            best_delta: Optional[float] = None
            best_idp: Optional[Dict[str, Any]] = None
            for idp_ev in idp_success_by_key.get(key, []):
                delta = (ev["ts_recorded_utc"] - idp_ev["ts_recorded_utc"]).total_seconds()
                if -idp_vpn_win <= delta <= idp_vpn_win:
                    if best_delta is None or abs(delta) < abs(best_delta):
                        best_delta = delta
                        best_idp = idp_ev
            if best_delta is not None and best_idp is not None:
                idp_vpn_deltas.append(best_delta)
                if best_delta < -5.0:
                    ordering_anomalies.append(
                        {
                            "kind": "EFFECT_BEFORE_CAUSE",
                            "cause_event_id": best_idp["event_id"],
                            "effect_event_id": ev["event_id"],
                            "cause_source": "IDP",
                            "effect_source": "VPN",
                            "delta_seconds": round(best_delta, 1),
                            "description": (
                                f"VPN_CONNECT ({ev['event_id']}) recorded {abs(best_delta):.0f}s before "
                                f"matching IDP AUTH_SUCCESS ({best_idp['event_id']})."
                            ),
                        }
                    )

    # 1b. DNS DNS_QUERY <-> Proxy URL_ALLOW/HTTP_POST (delta = t_proxy - t_dns)
    proxy_dns_deltas: List[float] = []
    proxy_dns_pairs: List[Tuple[Dict[str, Any], Dict[str, Any], float]] = []
    for ev in distinct_events:
        if ev["source"] == "Proxy" and ev["type"] in {"URL_ALLOW", "URL_BLOCK", "HTTP_POST"} and ev["ts_recorded_utc"]:
            # Only anchor on URL_ALLOW / URL_BLOCK (direct click after lookup)
            if ev["type"] == "HTTP_POST":
                continue
            user = ev["aliases"].get("actor_user") or ""
            uhost = _url_host(str(ev["fields"].get("url") or ""))
            if not user or not uhost:
                continue
            best_delta = None
            best_dns = None
            for dns_ev in dns_by_user_query.get((user, uhost), []):
                delta = (ev["ts_recorded_utc"] - dns_ev["ts_recorded_utc"]).total_seconds()
                if -dns_proxy_win <= delta <= dns_proxy_win:
                    if best_delta is None or abs(delta) < abs(best_delta):
                        best_delta = delta
                        best_dns = dns_ev
            if best_delta is not None and best_dns is not None:
                proxy_dns_deltas.append(best_delta)
                proxy_dns_pairs.append((best_dns, ev, best_delta))
                if best_delta < -5.0:
                    ordering_anomalies.append(
                        {
                            "kind": "EFFECT_BEFORE_CAUSE",
                            "cause_event_id": best_dns["event_id"],
                            "effect_event_id": ev["event_id"],
                            "cause_source": "DNS",
                            "effect_source": "Proxy",
                            "delta_seconds": round(best_delta, 1),
                            "description": (
                                f"Proxy {ev['type']} ({ev['event_id']}, recorded {ev['ts_raw']}) appears "
                                f"{abs(best_delta):.0f}s before DNS_QUERY ({best_dns['event_id']}, {best_dns['ts_raw']}) "
                                f"for {user} -> {uhost}."
                            ),
                        }
                    )

    # 1c. Proxy DATA_TRANSFER(bytes_out=N) <-> NetFlow NET_CONN(bytes=N) (delta = t_proxy - t_netflow)
    proxy_nf_deltas: List[float] = []
    for ev in distinct_events:
        if ev["source"] == "Proxy" and ev["type"] == "DATA_TRANSFER" and ev["ts_recorded_utc"]:
            b_out = ev["fields"].get("bytes_out")
            if not isinstance(b_out, int) or b_out <= 0:
                continue
            for nf_ev in netflow_by_bytes.get(b_out, []):
                if nf_ev["ts_recorded_utc"] is None:
                    continue
                delta = (ev["ts_recorded_utc"] - nf_ev["ts_recorded_utc"]).total_seconds()
                if -pf_win <= delta <= pf_win:
                    proxy_nf_deltas.append(delta)
                    break

    # 1d. Exact 2-hour cadence monitoring check-in phase observation (reveals odd second/minute phase)
    cadence_hints: List[Dict[str, Any]] = []
    for (client, dst, ua), group in proxy_exact_cadence.items():
        if len(group) < 10:
            continue
        ts_list = sorted(e["ts_recorded_utc"] for e in group if e["ts_recorded_utc"])
        diffs = [(ts_list[i + 1] - ts_list[i]).total_seconds() for i in range(len(ts_list) - 1)]
        if not diffs:
            continue
        mean_d = statistics.mean(diffs)
        std_d = statistics.pstdev(diffs) if len(diffs) > 1 else 0.0
        cv = (std_d / mean_d) if mean_d > 0 else 1.0
        if cv < 0.01 and mean_d >= 300:
            # Round schedule check: if seconds != 0, clock may be offset from UTC minute boundary
            secs = {t.second for t in ts_list}
            mins = {t.minute for t in ts_list}
            if len(secs) == 1 and len(mins) == 1 and next(iter(secs)) != 0:
                cadence_hints.append(
                    {
                        "source": "Proxy",
                        "client": client,
                        "dst": dst,
                        "ua": ua,
                        "period_seconds": round(mean_d, 1),
                        "observed_minute": next(iter(mins)),
                        "observed_second": next(iter(secs)),
                        "n": len(ts_list),
                    }
                )

    # 1e. NetFlow SMB transfer -> EDR FILE_CREATE on destination host (checks SRV-APP-02 EDR skew)
    host_edr_skew_candidates: Dict[str, List[float]] = defaultdict(list)
    for dst_ip, nf_list in netflow_smb_by_dst.items():
        dst_host = ip_to_host.get(dst_ip)
        if not dst_host:
            continue
        creates = edr_file_create_by_host.get(dst_host, [])
        for nf_ev in nf_list:
            nf_dt = nf_ev["ts_recorded_utc"]
            if nf_dt is None:
                continue
            for fc_ev in creates:
                fc_dt = fc_ev["ts_recorded_utc"]
                if fc_dt is None:
                    continue
                delta = (fc_dt - nf_dt).total_seconds()
                if 0 <= delta <= 900:
                    host_edr_skew_candidates[dst_host].append(delta)

    # ------------------------------------------------------------------
    # 2. Estimate skew & build findings (do NOT silently rewrite raw timestamps)
    # ------------------------------------------------------------------
    skew_findings: List[Dict[str, Any]] = []
    source_corrections: Dict[str, float] = {}
    unverified_host_sources: set[Tuple[str, str]] = set()
    audit_decisions: List[Dict[str, Any]] = []

    # Proxy skew estimation
    dns_med, dns_mad = _median_mad(proxy_dns_deltas) if proxy_dns_deltas else (0.0, 0.0)
    nf_med, nf_mad = _median_mad(proxy_nf_deltas) if proxy_nf_deltas else (0.0, 0.0)

    proxy_dns_valid = len(proxy_dns_deltas) >= min_anchors and dns_mad < max_mad and abs(dns_med) > min_abs_med
    proxy_nf_valid = len(proxy_nf_deltas) >= min_anchors and nf_mad < max_mad and abs(nf_med) > min_abs_med

    if proxy_dns_valid or proxy_nf_valid:
        # Prefer causal request-response DNS->Proxy anchor (no 30s NetFlow export lag)
        if proxy_dns_valid:
            est_skew_sec = dns_med
            primary_n = len(proxy_dns_deltas)
            primary_mad = dns_mad
            primary_basis = "DNS_QUERY -> Proxy URL_ALLOW/URL_BLOCK causal anchor"
        else:
            est_skew_sec = nf_med
            primary_n = len(proxy_nf_deltas)
            primary_mad = nf_mad
            primary_basis = "Proxy DATA_TRANSFER -> NetFlow NET_CONN byte-equal anchor"

        # Determine confidence: upgrade to HIGH when NetFlow corroborates same direction/range
        corroborated = (
            proxy_dns_valid
            and proxy_nf_valid
            and (dns_med * nf_med > 0)
            and abs(dns_med - nf_med) <= 60.0
        )
        conf = "HIGH" if corroborated or primary_n >= int(skew_cfg.get("high_confidence_n", 10)) else _confidence_label(primary_n, skew_cfg)

        correction_sec = -round(est_skew_sec, 0)
        source_corrections["Proxy"] = correction_sec

        details_parts = []
        if proxy_dns_valid:
            details_parts.append(
                f"DNS->Proxy causal anchors: median={dns_med:+.1f}s (MAD={dns_mad:.1f}s, n={len(proxy_dns_deltas)})"
            )
        if proxy_nf_valid:
            details_parts.append(
                f"Proxy<->NetFlow equal-byte anchors: median={nf_med:+.1f}s (MAD={nf_mad:.1f}s, n={len(proxy_nf_deltas)}; "
                "includes typical ~30s flow-export lag)"
            )
        if cadence_hints:
            ch = cadence_hints[0]
            details_parts.append(
                f"2h exact-cadence check-in ({ch['ua']}) shows off-boundary phase :{ch['observed_minute']:02d}:{ch['observed_second']:02d} (n={ch['n']})"
            )

        behind_ahead = "behind" if est_skew_sec < 0 else "ahead of"
        skew_findings.append(
            {
                "kind": "CLOCK_SKEW",
                "source": "Proxy",
                "host": None,
                "estimated_skew_seconds": round(est_skew_sec, 1),
                "recommended_correction_seconds": correction_sec,
                "mad_seconds": round(primary_mad, 2),
                "anchor_count": primary_n,
                "corroborating_anchor_count": len(proxy_nf_deltas) if proxy_dns_valid else 0,
                "confidence": conf,
                "status": "PROPOSED_CORRECTION",
                "severity": "MEDIUM",
                "basis": primary_basis,
                "description": (
                    f"Proxy clock appears ≈{abs(est_skew_sec):.0f}s ({abs(est_skew_sec)/60.0:.2f} min) {behind_ahead} "
                    f"DNS/NetFlow reference clocks ({conf} confidence). Applied correction {correction_sec:+.0f}s "
                    f"(human confirmation required). Evidence: {'; '.join(details_parts)}."
                ),
                "event_ids": [p[1]["event_id"] for p in proxy_dns_pairs[:4]],
            }
        )
        audit_decisions.append(
            {
                "action": "CLOCK_SKEW_ESTIMATED",
                "source": "Proxy",
                "estimated_skew_seconds": round(est_skew_sec, 1),
                "correction_seconds": correction_sec,
                "confidence": conf,
                "basis": primary_basis,
            }
        )

    # Match independent events by session or file, never by host alone.
    anchors = defaultdict(list)
    paired = defaultdict(list)
    host_corrections = {}

    def anchor_key(row):
        fields = row["fields"]
        host = fields.get("host")
        if host and row["type"] in {"AUTH_SUCCESS", "PROCESS_START"} and fields.get("session_id"):
            return host, fields["session_id"], fields.get("user")
        if host and row["type"] == "FILE_CREATE" and fields.get("path"):
            return host, fields["path"]

    for row in distinct_events:
        key = anchor_key(row)
        if key and row["source"] in {"Windows-Security", "File-Audit"} and row["ts_recorded_utc"]:
            anchors[key].append(row)
    for row in distinct_events:
        key = anchor_key(row)
        if key and row["source"] == "EDR" and row["ts_recorded_utc"] and len(anchors[key]) == 1:
            other = anchors[key].pop()
            delta = (row["ts_recorded_utc"] - other["ts_recorded_utc"]).total_seconds()
            if abs(delta) <= 900:
                paired[key[0]].append((delta, row["event_id"], other["event_id"]))

    for host in sorted(set(host_edr_skew_candidates) | set(paired)):
        flow = host_edr_skew_candidates[host]
        matched = [p[0] for p in paired[host]]
        use_pairs = len(matched) >= 3 and _median_mad(matched)[1] < 10
        deltas = matched if use_pairs else flow or matched
        bound = min(flow) if flow else None
        bound_text = f" Offset <= {bound:+.0f} s." if flow else ""
        ids = [eid for pair in paired[host] for eid in pair[1:]] or [
            e["event_id"] for e in edr_file_create_by_host.get(host, [])[:4]]
        med, mad = _median_mad(deltas)
        if abs(med) <= min_abs_med and mad < max_mad:
            continue
        if len(deltas) >= 3 and mad < 10 and abs(med) > min_abs_med:
            # Sufficient low-variance anchors (e.g., future dataset v2 with tighter anchors)
            conf = _confidence_label(len(deltas), skew_cfg)
            corr = -round(min(med, bound) if flow else med)
            host_corrections[host] = corr
            skew_findings.append(
                {
                    "kind": "CLOCK_SKEW",
                    "source": "EDR",
                    "host": host,
                    "estimated_skew_seconds": round(med, 1),
                    "recommended_correction_seconds": corr,
                    "mad_seconds": round(mad, 2),
                    "anchor_count": len(deltas),
                    "confidence": conf,
                    "status": "PROPOSED_CORRECTION",
                    "severity": "MEDIUM",
                    "basis": "Matched session/file anchors" if use_pairs else "NetFlow SMB -> EDR FILE_CREATE anchor",
                    "upper_bound_seconds": bound,
                    "description": (
                        f"EDR clock on {host} appears ≈{abs(med):.0f}s {'ahead of' if med > 0 else 'behind'} "
                        f"reference ({conf} confidence, MAD={mad:.1f}s, n={len(deltas)}).{bound_text}"
                    ),
                    "event_ids": ids,
                }
            )
            unverified_host_sources.add(("EDR", host)) if conf == "LOW" else None
        else:
            unverified_host_sources.add(("EDR", host))
            hint_msg = (
                f"Candidate NetFlow SMB -> FILE_CREATE deltas on {host} span "
                f"{min(deltas):.0f}s..{max(deltas):.0f}s (median {med:+.0f}s, MAD={mad:.1f}s, n={len(deltas)}), "
                "suggesting a possible positive offset, but variance exceeds threshold for automatic correction."
                if deltas
                else "No low-variance cross-source anchors available."
            )
            skew_findings.append(
                {
                    "kind": "UNVERIFIED_CLOCK",
                    "source": "EDR",
                    "host": host,
                    "estimated_skew_seconds": round(med, 1) if deltas else None,
                    "upper_bound_seconds": bound,
                    "recommended_correction_seconds": 0.0,
                    "mad_seconds": round(mad, 2) if deltas else None,
                    "anchor_count": len(deltas),
                    "confidence": "LOW",
                    "status": "UNVERIFIED_CLOCK",
                    "severity": "LOW",
                    "basis": "Insufficient low-variance cross-source anchors",
                    "description": (
                        f"EDR clock offset on {host} cannot be verified — insufficient anchors. "
                        f"{hint_msg}{bound_text} Events for EDR/{host} are tagged UNVERIFIED_CLOCK."
                    ),
                    "event_ids": [e["event_id"] for e in edr_file_create_by_host.get(host, [])[:4]],
                }
            )

    # Correlate unique nearby anchors across sources. Keep these estimates advisory,
    # since operation latency and reference-clock error are both unknown.
    existing = {(finding["source"], finding["host"]) for finding in skew_findings}
    for finding in _cross_source_skew(distinct_events, min_anchors, min_abs_med, max_mad):
        if (finding["source"], finding["host"]) not in existing:
            skew_findings.append(finding)

    for finding in _service_install_clock_offsets(distinct_events, min_abs_med, max_mad):
        key = finding["source"], finding["host"]
        if key not in existing:
            skew_findings.append(finding)
            host_corrections[finding["host"]] = finding["recommended_correction_seconds"]

    # Apply Proxy correction to corrected_ts (never mutating ts_raw / ts_utc)
    for ev in distinct_events:
        src = ev["source"]
        host = ev["aliases"].get("host") or ""
        rec_dt = ev["ts_recorded_utc"]
        if rec_dt is None:
            continue
        if src in source_corrections or (src == "EDR" and host in host_corrections):
            corr = source_corrections[src] if src in source_corrections else host_corrections[host]
            ev["ts_corrected_utc"] = rec_dt + timedelta(seconds=corr)
            ev["skew_applied_seconds"] = corr
            ev["skew_status"] = "VERIFIED_CORRECTED"
        elif (src, host) in unverified_host_sources:
            ev["skew_status"] = "UNVERIFIED_CLOCK"

    # ------------------------------------------------------------------
    for sf in skew_findings:
        sf["id"] = f"SK-{sf['source']}-{sf['host'] or 'all'}"
        if sf["status"] == "PROPOSED_CORRECTION" and sf["recommended_correction_seconds"]:
            sf["status"] = "VERIFIED_CORRECTED"
    by_id = {e["event_id"]: e for e in distinct_events}
    for anomaly in ordering_anomalies:
        cause, effect = (by_id[anomaly[k]] for k in ("cause_event_id", "effect_event_id"))
        delta = (effect["ts_corrected_utc"] - cause["ts_corrected_utc"]).total_seconds()
        anomaly.update(corrected_delta_seconds=delta, status="OPEN", severity="MEDIUM")
        if delta >= 0:
            link = f"SK-{effect['source']}-all"
            anomaly.update(status="RESOLVED_BY_CORRECTION", severity="LOW", skew_finding_id=link)
            anomaly["description"] += f" Resolved by {link} (corrected interval {delta:+g}s)."
        else:
            effect["ordering_anomaly"] = True

    # 3. Ingestion-Order Check (LATE_INGEST)
    # ------------------------------------------------------------------
    late_ingest_findings: List[Dict[str, Any]] = []
    running_max: Optional[datetime] = None
    late_runs: List[List[Dict[str, Any]]] = []
    current_run: List[Dict[str, Any]] = []

    for ev in distinct_events:
        dt = ev["ts_recorded_utc"]
        if dt is None or "IMPLAUSIBLE_TIMESTAMP" in ev.get("quality_flags", []):
            continue
        if running_max is None or dt >= running_max:
            running_max = dt
            if current_run:
                late_runs.append(current_run)
                current_run = []
            continue
        lag = (running_max - dt).total_seconds()
        if lag >= late_thr:
            ev["late_ingest"] = True
            ev["_ingest_lag_seconds"] = lag
            ev["_running_max_utc"] = running_max
            if (
                current_run
                and current_run[-1]["source"] == ev["source"]
                and (current_run[-1]["aliases"].get("host") or "") == (ev["aliases"].get("host") or "")
            ):
                current_run.append(ev)
            else:
                if current_run:
                    late_runs.append(current_run)
                current_run = [ev]
        else:
            if current_run:
                late_runs.append(current_run)
                current_run = []

    if current_run:
        late_runs.append(current_run)

    for run in late_runs:
        src = run[0]["source"]
        host = run[0]["aliases"].get("host") or "unknown"
        lags = [r["_ingest_lag_seconds"] for r in run]
        ev_times = [r["ts_recorded_utc"] for r in run if r["ts_recorded_utc"]]
        t_min = min(ev_times)
        t_max = max(ev_times)
        ing_ref = run[0]["_running_max_utc"]
        avg_lag_h = (sum(lags) / len(lags)) / 3600.0
        late_ingest_findings.append(
            {
                "kind": "LATE_INGEST",
                "source": src,
                "host": host,
                "count": len(run),
                "line_start": run[0]["line_no"],
                "line_end": run[-1]["line_no"],
                "event_time_start": t_min.isoformat(),
                "event_time_end": t_max.isoformat(),
                "ingested_after": ing_ref.isoformat(),
                "avg_delay_hours": round(avg_lag_h, 2),
                "severity": "MEDIUM",
                "event_ids": [r["event_id"] for r in run],
                "description": (
                    f"Late-ingested batch of {len(run)} {src} record(s) for host {host} "
                    f"(event times {t_min.strftime('%Y-%m-%d %H:%M')}–{t_max.strftime('%H:%M')} UTC) "
                    f"appeared at lines {run[0]['line_no']}–{run[-1]['line_no']} after events timestamped "
                    f"{ing_ref.strftime('%Y-%m-%d %H:%M')} UTC (~{avg_lag_h:.1f} h ingestion delay)."
                ),
            }
        )
        audit_decisions.append(
            {
                "action": "LATE_INGEST_DETECTED",
                "source": src,
                "host": host,
                "count": len(run),
                "event_ids": [r["event_id"] for r in run],
            }
        )

    # Clean up temporary helper fields
    for ev in distinct_events:
        ev.pop("_ingest_lag_seconds", None)
        ev.pop("_running_max_utc", None)

    return {
        "skew_findings": skew_findings,
        "late_ingest_findings": late_ingest_findings,
        "ordering_anomalies": ordering_anomalies,
        "source_corrections": source_corrections,
        "unverified_host_sources": sorted([list(x) for x in unverified_host_sources]),
        "idp_vpn_anchor_count": len(idp_vpn_deltas),
        "cadence_hints": cadence_hints,
        "audit_decisions": audit_decisions,
    }

def _cross_source_skew(events, min_anchors, min_abs_med, max_mad):
    causes = defaultdict(list)
    effects = defaultdict(list)
    for event in events:
        dt = event["ts_recorded_utc"]
        if dt is None or "IMPLAUSIBLE_TIMESTAMP" in event.get("quality_flags", []):
            continue
        typ, fields, aliases = event["type"], event["fields"], event["aliases"]
        ip, user, host = (aliases.get(key) for key in ("src_addr", "actor_user", "host"))
        if typ == "DNS_QUERY" and ip and (domain := fields.get("query") or fields.get("qname")):
            causes["DNS to web request", ip, str(domain).lower().rstrip(".")].append(event)
        if typ in {"HTTP_REQUEST", "URL_ALLOW", "URL_BLOCK", "HTTP_POST"} and ip and (domain := _url_host(fields.get("url"))):
            effects["DNS to web request", ip, domain.lower().rstrip(".")].append(event)
        if typ == "AUTH_SUCCESS" and ip and user:
            causes["Authentication to VPN", ip, user].append(event)
            if event["source"] == "IDP":
                causes["Authentication to host logon", ip, user].append(event)
            elif host:
                effects["Authentication to host logon", ip, user].append(event)
        if typ == "VPN_CONNECT" and ip and user:
            effects["Authentication to VPN", ip, user].append(event)
        if host and (path := fields.get("path")):
            if typ == "PROCESS_START":
                causes["Process to file write", host, str(path).lower()].append(event)
            elif typ == "FILE_CREATE":
                effects["Process to file write", host, str(path).lower()].append(event)

    samples = defaultdict(list)
    for key in causes.keys() & effects.keys():
        matched = []
        for effect in effects[key]:
            candidates = [
                cause for cause in causes[key]
                if cause["source"] != effect["source"]
                and abs((effect["ts_recorded_utc"] - cause["ts_recorded_utc"]).total_seconds()) <= 300
            ]
            if len(candidates) == 1:
                matched.append((candidates[0], effect))
        used = Counter(cause["line_no"] for cause, _ in matched)
        for cause, effect in matched:
            if used[cause["line_no"]] == 1:
                delta = (effect["ts_recorded_utc"] - cause["ts_recorded_utc"]).total_seconds()
                host = effect["aliases"].get("host") or ""
                samples[effect["source"], host, cause["source"], key[0]].append(
                    (delta, cause["event_id"], effect["event_id"])
                )
    emitted = set()
    for (source, host, reference, basis), pairs in sorted(samples.items(), key=lambda item: (-len(item[1]), item[0])):
        deltas = [row[0] for row in pairs]
        median, mad = _median_mad(deltas)
        if (source, host) in emitted or len(pairs) < max(3, min_anchors) or abs(median) <= min_abs_med or mad >= max_mad:
            continue
        emitted.add((source, host))
        yield {
            "kind": "CLOCK_SKEW", "source": source, "host": host,
            "status": "ESTIMATED", "confidence": "LOW", "severity": "LOW",
            "basis": f"{basis} with {reference}", "anchor_count": len(pairs),
            "estimated_skew_seconds": round(median, 1), "mad_seconds": round(mad, 2),
            "upper_bound_seconds": round(min(deltas), 1), "recommended_correction_seconds": 0,
            "description": (
                f"{basis} with {reference}: relative offset {median:+.1f}s "
                f"(MAD {mad:.1f}s, n={len(pairs)}). Upper bound {min(deltas):+.1f}s."
            ),
            "event_ids": [eid for _, first, second in pairs[:4] for eid in (first, second)],
        }

def _service_install_clock_offsets(events, min_offset, max_mad):
    """Compare ordered installation/logon pairs for the same rollout across hosts."""
    installs = defaultdict(list)
    logons = defaultdict(list)
    for event in events:
        dt = event["ts_recorded_utc"]
        host = (event["aliases"].get("host") or "").upper()
        user = (event["aliases"].get("actor_user") or "").lower()
        if not dt or not host or not user or "IMPLAUSIBLE_TIMESTAMP" in event.get("quality_flags", []):
            continue
        key = (user, dt.date(), host)
        if event["source"] == "EDR" and event["type"] == "SERVICE_INSTALL":
            fields = event["fields"]
            service = str(fields.get("service") or "").lower()
            command = str(fields.get("cmdline") or "").lower()
            if service and command:
                installs[key].append((service, command, event))
        elif event["source"] == "Windows-Security" and event["type"] == "AUTH_SUCCESS" and str(
            event["fields"].get("logon_type")
        ) == "3":
            logons[key].append(event)

    cohorts = defaultdict(dict)
    for (user, day, host), rows in installs.items():
        peers = logons[user, day, host]
        workloads = {(service, command) for service, command, _ in rows}
        if len(workloads) != 1 or len(rows) != len(peers):
            continue
        ordered = zip(sorted((row[2] for row in rows), key=lambda e: e["ts_recorded_utc"]),
                      sorted(peers, key=lambda e: e["ts_recorded_utc"]))
        pairs = [
            ((install["ts_recorded_utc"] - logon["ts_recorded_utc"]).total_seconds(), install, logon)
            for install, logon in ordered
        ]
        if any(abs(delta) > 600 for delta, _, _ in pairs):
            continue
        median, mad = _median_mad([delta for delta, _, _ in pairs])
        if mad < max_mad:
            cohorts[user, day, next(iter(workloads))][host] = (median, pairs)
    emitted = set()
    for cohort in cohorts.values():
        for host, (median, pairs) in cohort.items():
            peers = [delta for other, (delta, _) in cohort.items() if other != host]
            if host in emitted or len(pairs) < 3 or len(peers) < 4:
                continue
            baseline, peer_mad = _median_mad(peers)
            agreeing = [delta for delta in peers if abs(delta - baseline) < max_mad]
            skew = median - baseline
            if peer_mad >= max_mad or len(agreeing) < .8 * len(peers) or abs(skew) <= min_offset:
                continue
            residuals = [delta - baseline for delta, _, _ in pairs]
            _, mad = _median_mad(residuals)
            emitted.add(host)
            yield {
                "kind": "CLOCK_SKEW", "source": "EDR", "host": host,
                "estimated_skew_seconds": round(skew, 1), "mad_seconds": round(mad, 2),
                "recommended_correction_seconds": round(-skew, 1),
                "upper_bound_seconds": round(max(residuals) + peer_mad, 1),
                "anchor_count": len(pairs), "confidence": "MEDIUM", "severity": "MEDIUM",
                "status": "PROPOSED_CORRECTION", "basis": "Matched service deployment and network logon compared with peer hosts",
                "description": (
                    f"EDR on {host} differs from {len(agreeing)} rollout peers by {skew:+.1f}s. "
                    f"Host median {median:+.1f}s, peer median {baseline:+.1f}s, MAD {mad:.1f}s."
                ),
                "event_ids": [row["event_id"] for _, *events in pairs for row in events],
            }
