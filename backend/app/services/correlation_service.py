"""Engine 1: TraceMind Core - Cross-source evidence correlation, search, and NetworkX graph."""

from app.services.performance import timed
from datetime import datetime, timezone
import math
from typing import Any, Dict, List, Optional, Tuple
import networkx as nx

from app.models.entities import (
    ECVEFinding,
    EvidenceFile,
    EvidenceRecord,
    ExtractedEntity,
    TimelineEvent,
)
from app.services.embedding_service import (
    compute_query_similarities,
    ensure_record_embeddings,
    pairwise_cosine_matrix,
)
from app.services.entity_service import compute_entity_similarity


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Normalize SQLite-naive or Postgres-aware datetimes to UTC for safe arithmetic."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def compute_temporal_proximity(rec_a: EvidenceRecord, rec_b: EvidenceRecord) -> Optional[float]:
    """Compute temporal proximity T in [0, 1] when both records have normalized UTC timestamps.

    Returns None when either timestamp is missing so missing values are handled explicitly.
    """
    ta = _as_utc(rec_a.timestamp_normalized)
    tb = _as_utc(rec_b.timestamp_normalized)
    if ta is None or tb is None:
        return None
    delta_hours = abs((ta - tb).total_seconds()) / 3600.0
    # Smooth exponential decay: 0h -> 1.0, 2h -> 0.72, 6h -> 0.37, 24h -> 0.02
    return round(math.exp(-delta_hours / 6.0), 4)


def compute_hybrid_score(
    semantic_e: float,
    entity_m: float,
    temporal_t: Optional[float],
    w_e: float,
    w_m: float,
    w_t: float,
) -> Tuple[float, Dict[str, Any]]:
    """Compute S = wE*E + wM*M + wT*T, explicitly handling missing temporal component T."""
    if temporal_t is None:
        denom = w_e + w_m
        eff_we = (w_e / denom) if denom > 0 else 0.5
        eff_wm = (w_m / denom) if denom > 0 else 0.5
        combined = eff_we * semantic_e + eff_wm * entity_m
        breakdown = {
            "semantic_E": round(semantic_e, 4),
            "entity_M": round(entity_m, 4),
            "temporal_T": None,
            "temporal_missing": True,
            "effective_weights": {"E": round(eff_we, 3), "M": round(eff_wm, 3), "T": 0.0},
            "combined_S": round(combined, 4),
            "formula": "Renormalized S = wE'*E + wM'*M (temporal timestamp missing)",
        }
        return round(combined, 4), breakdown

    total_w = w_e + w_m + w_t
    eff_we = (w_e / total_w) if total_w > 0 else 0.45
    eff_wm = (w_m / total_w) if total_w > 0 else 0.35
    eff_wt = (w_t / total_w) if total_w > 0 else 0.20
    combined = eff_we * semantic_e + eff_wm * entity_m + eff_wt * temporal_t
    breakdown = {
        "semantic_E": round(semantic_e, 4),
        "entity_M": round(entity_m, 4),
        "temporal_T": round(temporal_t, 4),
        "temporal_missing": False,
        "effective_weights": {"E": round(eff_we, 3), "M": round(eff_wm, 3), "T": round(eff_wt, 3)},
        "combined_S": round(combined, 4),
        "formula": "S = wE*E + wM*M + wT*T",
    }
    return round(combined, 4), breakdown


@timed("discover_cross_source_correlations")
def discover_cross_source_correlations(
    records: List[EvidenceRecord],
    w_e: float = 0.45,
    w_m: float = 0.35,
    w_t: float = 0.20,
    threshold: float = 0.38,
) -> Tuple[List[Dict[str, Any]], str]:
    """Identify potentially related pairs across distinct evidence files with full provenance."""
    if len(records) < 2:
        return [], "none"

    emb_matrix, emb_backend = ensure_record_embeddings(records)
    if len({rec.evidence_id for rec in records}) < 2:
        return [], emb_backend
    sim_matrix = pairwise_cosine_matrix(emb_matrix) if len(records) <= 256 else None

    correlations: List[Dict[str, Any]] = []
    # Precompute lightweight entity-key sets per record to skip O(N^2) dict builds on unrelated pairs
    rec_exact_keys = [
        {(e.get("entity_type"), e.get("normalized_value")) for e in (r.entities_json or []) if e.get("entity_type") not in {"DATE", "TIME"}}
        for r in records
    ]
    rec_has_fuzzy = [
        any(e.get("entity_type") in {"PERSON", "ORGANISATION"} for e in (r.entities_json or []))
        for r in records
    ]
    from collections import defaultdict
    postings = defaultdict(list)
    for index, record in enumerate(records):
        data = record.structured_json or {}
        for field in ("transaction_id", "session_id", "device_id", "reference"):
            if data.get(field):
                rec_exact_keys[index].add((field, str(data[field]).casefold()))
        for key in rec_exact_keys[index]:
            if key[1]:
                postings[key].append(index)

    # Bounded temporal and approximate semantic neighborhoods for larger cases.
    neighbors = defaultdict(set)
    if sim_matrix is None:
        dated = sorted((_as_utc(r.timestamp_normalized), i) for i, r in enumerate(records)
                       if r.timestamp_normalized)
        for pos, (stamp, i) in enumerate(dated):
            for other, j in dated[pos+1:pos+13]:
                if (other-stamp).total_seconds() <= 6*3600:
                    neighbors[min(i, j)].add(max(i, j))
        if not isinstance(emb_matrix[0], dict):
            import numpy as np
            matrix = np.asarray(emb_matrix)
            rng = np.random.default_rng(73)
            for direction in rng.normal(size=(4, matrix.shape[1])):
                order = np.argsort(matrix @ direction)
                for pos, i in enumerate(order):
                    for j in order[pos+1:pos+5]:
                        neighbors[min(i, j)].add(max(i, j))

    def candidates(index):
        if sim_matrix is not None:
            return range(index + 1, len(records))
        from bisect import bisect_right
        hits = neighbors[index]
        for key in rec_exact_keys[index]:
            ids = postings[key]
            start = bisect_right(ids, index)
            hits.update(ids[start:start + 64])
        return sorted(hits)

    for i in range(len(records)):
        rec_a = records[i]
        if (rec_a.structured_json or {}).get("is_metadata_header"):
            continue
        keys_a = rec_exact_keys[i]
        fuzzy_a = rec_has_fuzzy[i]
        for j in candidates(i):
            rec_b = records[j]
            if (rec_b.structured_json or {}).get("is_metadata_header"):
                continue
            # Focus on cross-source discovery across different evidence files
            if rec_a.evidence_id == rec_b.evidence_id:
                continue

            if sim_matrix is not None:
                similarity = sim_matrix[i][j]
            else:
                a, b = emb_matrix[i], emb_matrix[j]
                if isinstance(a, dict):
                    similarity = sum(v*b.get(k, 0) for k, v in a.items())
                else:
                    import numpy as np
                    similarity = np.dot(a, b) / max(1e-12, np.linalg.norm(a) * np.linalg.norm(b))
            sem_e = max(0.0, float(similarity))
            shared = keys_a & rec_exact_keys[j]
            left, right = rec_a.structured_json or {}, rec_b.structured_json or {}
            if any(left.get(k) and right.get(k) and str(left[k]).casefold() != str(right[k]).casefold()
                   for k in ("transaction_id", "reference")):
                continue
            identifiers = [key for key, value in shared if value and key in
                           {"transaction_id", "reference", "session_id", "device_id"}]
            may_match_entity = (not keys_a.isdisjoint(rec_exact_keys[j])) or (fuzzy_a and rec_has_fuzzy[j])
            if may_match_entity:
                ent_m, ent_matches = compute_entity_similarity(
                    rec_a.entities_json or [], rec_b.entities_json or []
                )
            else:
                ent_m, ent_matches = 0.0, []
            temp_t = compute_temporal_proximity(rec_a, rec_b)

            # Skip pairs that only happen to occur close in time without semantic OR entity connection
            if identifiers:
                ent_m = max(ent_m, 0.85)
            if ent_m == 0 and (temp_t is None or temp_t < 0.45 or sem_e < 0.40):
                continue

            combined_s, breakdown = compute_hybrid_score(sem_e, ent_m, temp_t, w_e, w_m, w_t)

            # Include if combined threshold met OR strong semantic equivalence (e.g. "payment initiated" ~ "transfer request submitted")
            # OR exact strong identifier match
            strong_semantic = sem_e >= 0.48
            strong_entity = ent_m >= 0.50
            if combined_s >= threshold or strong_semantic or strong_entity:
                methods: List[str] = sorted(identifiers)
                if ent_matches:
                    methods.extend(sorted({m["method"] for m in ent_matches}))
                if sem_e >= 0.35:
                    methods.append(f"semantic_similarity ({sem_e:.2f})")
                if temp_t is not None and temp_t >= 0.50:
                    methods.append(f"temporal_proximity ({temp_t:.2f})")

                correlations.append(
                    {
                        "record_a": rec_a,
                        "record_b": rec_b,
                        "combined_score": combined_s,
                        "semantic_e": round(sem_e, 4),
                        "entity_m": round(ent_m, 4),
                        "temporal_t": temp_t,
                        "entity_matches": ent_matches,
                        "methods": methods or ["hybrid_correlation"],
                        "breakdown": breakdown,
                    }
                )

    correlations.sort(key=lambda c: c["combined_score"], reverse=True)
    return correlations, emb_backend


def search_records(
    records: List[EvidenceRecord],
    query: str,
    mode: str = "hybrid",
    limit: int = 25,
) -> Tuple[List[Dict[str, Any]], str]:
    """Search records by semantic similarity, entity, transaction ID, email, or keyword."""
    q = (query or "").strip()
    if not q or not records:
        return [], "none"

    q_lower = q.lower()
    sem_scores, backend = compute_query_similarities(q, records)
    results: List[Dict[str, Any]] = []

    for rec, sem in zip(records, sem_scores):
        entities = rec.entities_json or []
        content_lower = rec.content.lower()
        exact_keyword = q_lower in content_lower

        matched_entities = [
            e
            for e in entities
            if q_lower in str(e.get("value", "")).lower()
            or q_lower in str(e.get("normalized_value", "")).lower()
        ]

        if mode == "entity" and not matched_entities:
            continue
        if mode == "transaction":
            txn_hit = any(
                e.get("entity_type") == "TRANSACTION_ID" and q_lower in e.get("normalized_value", "").lower()
                for e in entities
            ) or (q_lower in content_lower and "txn" in q_lower)
            if not txn_hit:
                continue
        if mode == "email":
            email_hit = any(
                e.get("entity_type") == "EMAIL" and q_lower in e.get("normalized_value", "").lower()
                for e in entities
            )
            if not email_hit:
                continue
        if mode == "keyword" and not exact_keyword:
            continue

        score = sem
        reasons: List[str] = []
        if matched_entities:
            score = min(1.0, max(score, 0.85) + 0.1)
            reasons.append(f"Entity match: {matched_entities[0]['entity_type']} ({matched_entities[0]['value']})")
        if exact_keyword:
            score = min(1.0, max(score, 0.72))
            reasons.append("Exact keyword match")
        if sem >= 0.22:
            reasons.append(f"Semantic similarity ({sem:.2f})")

        if mode == "semantic" and sem < 0.18 and not exact_keyword:
            continue
        if mode == "hybrid" and score < 0.18 and not exact_keyword and not matched_entities:
            continue

        results.append(
            {
                "record_id": rec.id,
                "evidence_id": rec.evidence_id,
                "source_filename": rec.source_filename,
                "page_or_row": rec.page_or_row,
                "timestamp_raw": rec.timestamp_raw,
                "content": rec.content,
                "similarity_score": round(score, 4),
                "match_reason": "; ".join(reasons) or "Semantic match",
                "entities": entities,
            }
        )

    results.sort(key=lambda r: r["similarity_score"], reverse=True)
    return results[:limit], backend


def build_evidence_graph(
    investigation_id: str,
    evidence_files: List[EvidenceFile],
    records: List[EvidenceRecord],
    entities: List[ExtractedEntity],
    timeline_events: List[TimelineEvent],
    ecve_findings: List[ECVEFinding],
    entity_candidates: Optional[List[Any]] = None,
    evidence_gaps: Optional[List[Any]] = None,
    structured_analysis=None,
    consistency_findings=None,
) -> Dict[str, Any]:
    """Construct a structured, deduplicated forensic graph with clusters and gap placeholders."""
    if structured_analysis:
        return structured_graph(investigation_id, structured_analysis)
    G = nx.MultiGraph()
    rec_map = {r.id: r for r in records}
    ev_map = {e.id: e for e in evidence_files}

    ENTITY_CATEGORY_MAP = {
        "PERSON": "Person",
        "EMAIL": "Email",
        "ACCOUNT_ID": "Account",
        "TRANSACTION_ID": "Transaction",
        "IP_ADDRESS": "IP address",
        "ORGANISATION": "Organisation",
        "LOCATION": "Location",
        "DATE": "Date",
        "TIME": "Time",
        "AMOUNT": "Amount",
        "CASE_ID": "Case ID",
        "DEVICE_ID": "Device",
    }
    LAYER_RANK = {
        "Evidence file": 0,
        "Person": 1,
        "Email": 1,
        "Account": 2,
        "Transaction": 3,
        "IP address": 2,
        "Event": 3,
        "Missing evidence": 4,
    }

    # 1. Evidence file nodes (always core layer)
    for ev in evidence_files:
        node_id = f"ev:{ev.id}"
        G.add_node(
            node_id,
            category="Evidence file",
            label=ev.original_filename,
            data={
                "evidence_id": ev.id,
                "source_filename": ev.original_filename,
                "file_format": ev.file_format,
                "sha256_hash": ev.sha256_hash,
                "file_size": ev.file_size,
                "cluster_id": "cluster:Evidence file",
                "layer": 0,
                "is_core": True,
                "confidence": 1.0,
                "verification_status": ev.processing_status,
            },
        )

    # 2. Entity nodes & Mentioned in edges
    entity_node_sources: Dict[str, set] = {}
    for ent in entities:
        category = ENTITY_CATEGORY_MAP.get(ent.entity_type)
        if not category:
            continue
        node_id = f"ent:{ent.entity_type}:{ent.normalized_value}"
        if not G.has_node(node_id):
            G.add_node(
                node_id,
                category=category,
                label=ent.value,
                data={
                    "entity_type": ent.entity_type,
                    "normalized_value": ent.normalized_value,
                    "mentions": [],
                    "source_files": [],
                    "cluster_id": f"cluster:{category}",
                    "layer": LAYER_RANK.get(category, 2),
                    "is_core": ent.entity_type in {"PERSON", "EMAIL", "ACCOUNT_ID", "TRANSACTION_ID"},
                    "confidence": 0.92,
                    "verification_status": "EXTRACTED",
                },
            )
            entity_node_sources[node_id] = set()

        rec = rec_map.get(ent.record_id)
        if rec:
            if rec.source_filename not in G.nodes[node_id]["data"]["source_files"]:
                G.nodes[node_id]["data"]["source_files"].append(rec.source_filename)
            if not any(m["record_id"] == rec.id for m in G.nodes[node_id]["data"]["mentions"]):
                G.nodes[node_id]["data"]["mentions"].append(
                    {
                        "record_id": rec.id,
                        "evidence_id": rec.evidence_id,
                        "source_filename": rec.source_filename,
                        "location": rec.page_or_row,
                        "excerpt": rec.content[:180],
                    }
                )

        ev_node_id = f"ev:{ent.evidence_id}"
        pair_key = (node_id, ev_node_id)
        if G.has_node(ev_node_id) and pair_key not in entity_node_sources[node_id]:
            entity_node_sources[node_id].add(pair_key)
            G.add_edge(
                node_id,
                ev_node_id,
                category="Mentioned in",
                label="Mentioned in",
                data={
                    "relationship_type": "Mentioned in",
                    "matching_method": ent.extraction_method,
                    "supporting_evidence": [
                        {
                            "evidence_id": ent.evidence_id,
                            "record_id": ent.record_id,
                            "source_filename": rec.source_filename if rec else ent.evidence_id,
                            "location": ent.page_or_row,
                            "excerpt": rec.content[:200] if rec else "",
                        }
                    ],
                    "similarity_score": 0.92,
                    "review_status": "OBSERVED",
                    "directional": True,
                    "priority": "low",
                },
            )

    # Mark high-degree or cross-source entities as core
    for nid, attrs in G.nodes(data=True):
        if nid.startswith("ent:"):
            attrs["data"]["is_core"] = (
                len(attrs["data"].get("source_files", [])) >= 2
                or attrs["category"] in {"Transaction", "Account", "Person"}
            )

    # 3. Correlated findings -> deduplicated high-signal file-to-file links
    correlated = [f for f in ecve_findings if f.ecve_level == "CORRELATED_FINDING"]
    aggregated_file_edges: Dict[tuple, Dict[str, Any]] = {}
    for finding in correlated[:40]:
        supp = finding.supporting_records_json or []
        if len(supp) < 2:
            continue
        rec_a = rec_map.get(supp[0].get("record_id"))
        rec_b = rec_map.get(supp[1].get("record_id"))
        if not rec_a or not rec_b:
            continue

        breakdown = finding.score_breakdown_json or {}
        sem_e = breakdown.get("semantic_E", 0.0) or 0.0
        ent_m = breakdown.get("entity_M", 0.0) or 0.0
        temp_t = breakdown.get("temporal_T")

        if ent_m >= 0.45:
            edge_cat = "Associated with"
        elif sem_e >= 0.42:
            edge_cat = "Semantically related"
        elif temp_t is not None and temp_t >= 0.55:
            edge_cat = "Occurred near"
        else:
            edge_cat = "Semantically related"

        src_node = f"ev:{rec_a.evidence_id}"
        tgt_node = f"ev:{rec_b.evidence_id}"
        if not (G.has_node(src_node) and G.has_node(tgt_node)) or src_node == tgt_node:
            continue

        edge_key = (tuple(sorted([src_node, tgt_node])), edge_cat)
        score = float(finding.algorithmic_score or 0.0)
        if edge_key not in aggregated_file_edges or score > aggregated_file_edges[edge_key]["similarity_score"]:
            aggregated_file_edges[edge_key] = {
                "src": src_node,
                "tgt": tgt_node,
                "category": edge_cat,
                "finding_id": finding.id,
                "matching_method": finding.matching_methodology,
                "supporting_evidence": list(supp),
                "similarity_score": score,
                "score_breakdown": breakdown,
                "review_status": finding.review_status,
                "match_count": 1,
            }
        else:
            aggregated_file_edges[edge_key]["match_count"] += 1

    for item in aggregated_file_edges.values():
        sc = item["similarity_score"]
        cnt = item["match_count"]
        suffix = f" x{cnt}" if cnt > 1 else ""
        G.add_edge(
            item["src"],
            item["tgt"],
            category=item["category"],
            label=f"{item['category']} ({sc:.2f}{suffix})" if sc else item["category"],
            data={
                "finding_id": item["finding_id"],
                "relationship_type": item["category"],
                "matching_method": item["matching_method"],
                "supporting_evidence": item["supporting_evidence"],
                "similarity_score": sc,
                "score_breakdown": item["score_breakdown"],
                "review_status": item["review_status"],
                "match_count": cnt,
                "directional": False,
                "priority": "high" if sc >= 0.65 or item["review_status"] == "ACCEPTED" else "medium",
            },
        )

    # 4. Key Timeline Events (discrepancies or high-signal events)
    flagged_or_key_events = [
        ev for ev in timeline_events if ev.timestamp_status == "DISCREPANCY_FLAGGED" or ev.event_category in {"TRANSACTION", "AUTHENTICATION"}
        or (rec_map.get(ev.record_id) and (rec_map[ev.record_id].structured_json or {}).get("kind") == "ocr_displayed_text")
    ][:12]
    for te in flagged_or_key_events:
        ev_node = f"ev:{te.evidence_id}"
        evt_node = f"evt:{te.id}"
        G.add_node(
            evt_node,
            category="Event",
            label=te.description[:42] + ("..." if len(te.description) > 42 else ""),
            data={
                "event_id": te.id,
                "evidence_id": te.evidence_id,
                "record_id": te.record_id,
                "source_filename": te.source_filename,
                "location": te.source_location,
                "original_timestamp": te.original_timestamp,
                "timestamp_status": te.timestamp_status,
                "description": te.description,
                "cluster_id": "cluster:Event",
                "layer": 3,
                "is_core": te.timestamp_status == "DISCREPANCY_FLAGGED",
                "confidence": te.confidence_indicator,
                "verification_status": te.review_status,
            },
        )
        if G.has_node(ev_node):
            G.add_edge(
                evt_node,
                ev_node,
                category="Extracted from",
                label="Extracted from",
                data={
                    "relationship_type": "Extracted from",
                    "matching_method": "ChronoTrace event extraction",
                    "supporting_evidence": [
                        {
                            "evidence_id": te.evidence_id,
                            "record_id": te.record_id,
                            "source_filename": te.source_filename,
                            "location": te.source_location,
                            "excerpt": te.description[:200],
                        }
                    ],
                    "similarity_score": te.confidence_indicator,
                    "review_status": te.review_status,
                    "directional": True,
                    "priority": "high" if te.timestamp_status == "DISCREPANCY_FLAGGED" else "low",
                },
            )

    # 5. Entity Resolution Candidate edges between entity nodes (visually distinct from verified links)
    for cand in (entity_candidates or [])[:20]:
        na = f"ent:{cand.entity_a_type}:{cand.entity_a_norm}"
        nb = f"ent:{cand.entity_b_type}:{cand.entity_b_norm}"
        if G.has_node(na) and G.has_node(nb) and na != nb:
            G.add_edge(
                na,
                nb,
                category="Candidate match",
                label=f"Candidate match ({cand.similarity_score:.2f})",
                data={
                    "candidate_id": cand.id,
                    "relationship_type": "Candidate match",
                    "matching_method": cand.matching_methodology,
                    "supporting_evidence": cand.source_records_json or [],
                    "similarity_score": cand.similarity_score,
                    "uncertainty": cand.uncertainty,
                    "review_status": cand.verification_status,
                    "directional": False,
                    "priority": "high",
                },
            )

    # 6. Evidence Gap Placeholder Nodes (visually & structurally distinct from actual evidence)
    for gap in (evidence_gaps or [])[:15]:
        gap_node_id = f"gap:{gap.id}"
        G.add_node(
            gap_node_id,
            category="Missing evidence",
            label=f"Missing: {gap.expected_evidence_type[:38]}",
            data={
                "is_placeholder": True,
                "gap_id": gap.id,
                "gap_category": gap.gap_category,
                "title": gap.title,
                "description": gap.description,
                "severity": gap.severity,
                "expected_evidence_type": gap.expected_evidence_type,
                "resolution_status": gap.resolution_status,
                "supporting_sources": gap.supporting_sources_json or [],
                "cluster_id": "cluster:Missing evidence",
                "layer": 4,
                "is_core": True,
                "confidence": gap.confidence_indicator,
                "verification_status": gap.resolution_status,
            },
        )
        # Connect placeholder to related evidence or entity nodes
        linked = False
        linked_evidence = set()
        for src in (gap.supporting_sources_json or [])[:2]:
            ev_nid = f"ev:{src.get('evidence_id')}"
            if G.has_node(ev_nid) and ev_nid not in linked_evidence:
                linked_evidence.add(ev_nid)
                G.add_edge(
                    ev_nid,
                    gap_node_id,
                    category="Expected evidence",
                    label=f"Gap ({gap.severity})",
                    data={
                        "gap_id": gap.id,
                        "relationship_type": "Expected evidence",
                        "matching_method": gap.detection_method,
                        "supporting_evidence": gap.supporting_sources_json or [],
                        "similarity_score": gap.confidence_indicator,
                        "review_status": gap.resolution_status,
                        "is_placeholder_edge": True,
                        "directional": True,
                        "priority": "high",
                    },
                )
                linked = True
        if not linked:
            for rel_ent in (gap.related_entities_json or [])[:2]:
                et = rel_ent.get("type")
                val = str(rel_ent.get("value", ""))
                cand_nid = f"ent:{et}:{val.lower() if et in {'EMAIL', 'PERSON'} else val.upper()}"
                if G.has_node(cand_nid):
                    G.add_edge(
                        cand_nid,
                        gap_node_id,
                        category="Expected evidence",
                        label=f"Gap ({gap.severity})",
                        data={
                            "gap_id": gap.id,
                            "relationship_type": "Expected evidence",
                            "matching_method": gap.detection_method,
                            "supporting_evidence": gap.supporting_sources_json or [],
                            "similarity_score": gap.confidence_indicator,
                            "review_status": gap.resolution_status,
                            "is_placeholder_edge": True,
                            "directional": True,
                            "priority": "high",
                        },
                    )

    # Include EvidenceX findings and their source links in the exported graph.
    for finding in consistency_findings or []:
        fid = f"finding:{finding.id}"
        from app.services.claim_comparison import claims
        from decimal import Decimal
        values = []
        for rid in (finding.record_a_id, finding.record_b_id):
            rec = rec_map.get(rid)
            if rec and finding.inconsistency_type == "AMOUNT_CONTRADICTION":
                amounts = [v for k, v in claims(rec.content or "") if k == "AMOUNT"]
                if len(amounts) == 1:
                    values.append({"value": str(amounts[0]), "record_id": rid, "evidence_id": rec.evidence_id,
                                   "source_filename": rec.source_filename, "location": rec.page_or_row})
        difference = str(abs(Decimal(values[0]["value"]) - Decimal(values[1]["value"]))) if len(values) == 2 else None
        G.add_node(fid, category="Finding", label=finding.title, data={
            "finding_id": finding.id, "inconsistency_type": finding.inconsistency_type,
            "severity": finding.severity, "explanation": finding.explanation,
            "verification_status": finding.review_status, "is_core": True,
            "record_ids": [finding.record_a_id, finding.record_b_id],
            "attribute_values": values, "absolute_difference": difference,
        })
        for rid in (finding.record_a_id, finding.record_b_id):
            rec = rec_map.get(rid)
            if rec and G.has_node(f"ev:{rec.evidence_id}"):
                G.add_edge(fid, f"ev:{rec.evidence_id}", category="Supported by", label="Supported by", data={
                    "relationship_type": "Supported by", "directional": True,
                    "supporting_evidence": [{"record_id": rec.id, "evidence_id": rec.evidence_id,
                    "source_filename": rec.source_filename, "location": rec.page_or_row,
                    "excerpt": rec.content[:200]}],
                })
        for nid, attrs in list(G.nodes(data=True)):
            if (nid.startswith("ent:TRANSACTION_ID:")
                and attrs["data"].get("normalized_value", "").upper().replace("-", "").replace("_", "")
                    in finding.explanation.upper().replace("-", "").replace("_", "")
                and any(
                m["evidence_id"] in (finding.record_a_evidence_id, finding.record_b_evidence_id)
                for m in attrs["data"].get("mentions", [])
            )):
                G.add_edge(fid, nid, category="About", label="About", data={
                    "relationship_type": "About", "directional": True,
                    "supporting_evidence": attrs["data"].get("mentions", [])})

    nodes_out = [
        {
            "id": nid,
            "category": attrs.get("category", "Entity"),
            "label": attrs.get("label", nid),
            "data": attrs.get("data", {}),
        }
        for nid, attrs in G.nodes(data=True)
    ]

    edges_out = []
    for idx, (u, v, key, attrs) in enumerate(G.edges(keys=True, data=True)):
        edges_out.append(
            {
                "id": f"edge-{idx}-{u}-{v}",
                "source": u,
                "target": v,
                "category": attrs.get("category", "Associated with"),
                "label": attrs.get("label", ""),
                "data": attrs.get("data", {}),
            }
        )

    # Build category cluster summaries
    cluster_counts: Dict[str, int] = {}
    for n in nodes_out:
        cat = n["category"]
        cluster_counts[cat] = cluster_counts.get(cat, 0) + 1
    clusters = [
        {
            "id": f"cluster:{cat}",
            "category": cat,
            "label": f"{cat} ({cnt})",
            "count": cnt,
            "layer": LAYER_RANK.get(cat, 2),
        }
        for cat, cnt in cluster_counts.items()
    ]

    stats = {
        "total_nodes": len(nodes_out),
        "total_edges": len(edges_out),
        "core_nodes": sum(1 for n in nodes_out if n["data"].get("is_core")),
        "gap_nodes": sum(1 for n in nodes_out if n["category"] == "Missing evidence"),
        "evidence_files": cluster_counts.get("Evidence file", 0),
    }

    return {
        "investigation_id": investigation_id,
        "nodes": nodes_out,
        "edges": edges_out,
        "clusters": clusters,
        "stats": stats,
    }

def distinct_counts(entities):
    from collections import Counter
    return dict(Counter(kind for kind, _ in {(e.entity_type, e.normalized_value) for e in entities}))


def structured_graph(investigation_id, sa):
    """Aggregate directed observations by relation and finding, preserving citations."""
    import re
    from ipaddress import ip_network
    nodes, edges = {}, {}
    hosts = sa["header_metadata"].get("ip_to_host", {})
    leases = sa["leases"]

    def endpoint(value, time):
        if value in hosts:
            return "Host", hosts[value]
        if any(l["assigned_ip"] == value and l["start"] <= time and
               (not l["end"] or time <= l["end"]) for l in leases):
            return "VPN lease", value
        return "IP address", value

    def connect(left, relation, right, finding, event):
        if not left[1] or not right[1] or left == right:
            return
        match = re.match(r"S(\d+)", finding["stage_hint"])
        stage = int(match[1]) if match else 0
        ids = []
        for category, value in (left, right):
            key = f"{category}:{value.casefold()}"
            ids.append(key)
            data = nodes.setdefault(key, dict(id=key, label=value, category=category,
                                    data=dict(stage=stage, rank=0, attack_chain=True)))["data"]
            data["stage"] = min(stage, data["stage"])
            if category == "IP address":
                try:
                    data["subnet"] = str(ip_network(value + ("/64" if ":" in value else "/24"), strict=False))
                except ValueError:
                    pass
        key = (*ids, relation, finding["id"])
        if key not in edges:
            time = event["ts_corrected_utc"] or ""
            edges[key] = dict(id=f"link-{len(edges)}", source=ids[0], target=ids[1],
                category=relation, label=f"{relation.replace('_', ' ')} {time[5:16].replace('T', ' ')} UTC",
                data=dict(relationship_type=relation, timestamp=time, directional=True, stage=stage,
                          finding_id=finding["id"], event_ids=[], severity=finding["severity"]))
            for node in ids:
                nodes[node]["data"]["rank"] += 1 + int(finding["severity"] == "HIGH")
        edges[key]["data"]["event_ids"].append(event["event_id"])

    for f in sa["findings"]:
        if f["label"] != "malicious":
            continue
        for e in sorted(f["event_refs"], key=lambda x: x["ts_corrected_utc"] or ""):
            user, host = ("Account", e["user"]), ("Host", e["host"])
            src = endpoint(e["src_addr"], e["ts_corrected_utc"])
            dst = endpoint(e.get("dst"), e["ts_corrected_utc"])
            if e["type"] in {"AUTH_SUCCESS", "VPN_CONNECT"}:
                connect(user, "logged_in_from", src, f, e)
                connect(user, "accessed", host, f, e)
            for lease in leases:
                if lease["connect_event_id"] == e["event_id"]:
                    connect(("VPN lease", lease["assigned_ip"]), "lease_assigned_to", user, f, e)
            if f["rule"] in {"R10", "R13"} and src[0] == "VPN lease":
                connect(src, "escalated_to", user, f, e)
            if e.get("path"):
                connect(host, "accessed", ("File", e["path"].replace(chr(92), "/").split("/")[-1]), f, e)
            if f["stage_hint"].startswith("S14") and e["source"] == "NetFlow":
                connect(src, "copied_to", dst, f, e)
            if f["rule"] in {"R21", "R22"}:
                connect(src, "beacons_to" if f["rule"] == "R21" else "exfiltrated_to", dst, f, e)
            if f["rule"] == "R23":
                for domain in f["entities"].get("domains", []):
                    connect(host, "queried", ("Domain", domain), f, e)
            if f["rule"] == "R02":
                for domain in f["entities"].get("domains", []):
                    connect(user, "accessed", ("Domain", domain), f, e)
            if e["type"] == "PAYMENT_APPROVE":
                connect(user, "approved", ("Invoice", f["entities"].get("invoice")), f, e)

    ranked = sorted(nodes.values(), key=lambda n: -n["data"]["rank"])
    for i, node in enumerate(ranked):
        node["data"]["is_core"] = i < 30
    return dict(investigation_id=investigation_id, nodes=ranked, edges=list(edges.values()),
                stats=dict(total_nodes=len(nodes), total_edges=len(edges), core_nodes=min(30,len(nodes)), gap_nodes=0))
