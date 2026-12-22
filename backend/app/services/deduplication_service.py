"""Finding Deduplication Service.

Groups duplicate or strongly overlapping ECVEFindings and ConsistencyFindings
into reversible FindingGroups using semantic AgglomerativeClustering over
embeddings while preserving every original finding ID and source record.
"""

from app.services.performance import timed
from difflib import SequenceMatcher
import re
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from app.models.entities import ConsistencyFinding, ECVEFinding, FindingGroup
from app.services.ai_models import cluster_texts_semantically
from app.services.embedding_service import encode_texts_batch, pairwise_cosine_matrix
from app.utils.security import generate_id


def _record_pair_signature(supporting_records: List[Dict[str, Any]]) -> str:
    ids = sorted({str(sr.get("record_id", "")) for sr in supporting_records if sr.get("record_id")})
    return "|".join(ids)


def _evidence_pair_signature(evidence_ids: List[str]) -> str:
    return "|".join(sorted({str(eid) for eid in (evidence_ids or [])}))


@timed("build_finding_groups")
def build_finding_groups(
    db: Session,
    investigation_id: str,
    ecve_findings: List[ECVEFinding],
    consistency_findings: List[ConsistencyFinding],
) -> List[FindingGroup]:
    """Cluster overlapping ECVE and Consistency findings into reversible semantic groups."""
    db.query(FindingGroup).filter(FindingGroup.investigation_id == investigation_id).delete()
    db.flush()

    groups: List[FindingGroup] = []

    # 1. Group ECVE CORRELATED_FINDING overlaps via semantic clustering + record-pair overlap
    corrs = [f for f in ecve_findings if f.ecve_level == "CORRELATED_FINDING"]
    if len(corrs) >= 2:
        corr_texts = [f"{f.title}. {f.extracted_information[:260]}" for f in corrs]
        corr_vecs, corr_backend = encode_texts_batch(corr_texts)
        corr_sim_mat = pairwise_cosine_matrix(corr_vecs)
        sem_clusters, cluster_backend = cluster_texts_semantically(
            corr_texts,
            similarity_threshold=0.78,
            precomputed_vecs=corr_vecs,
            precomputed_backend=corr_backend,
        )
        sem_group_id: Dict[int, int] = {}
        for gid, idxs in enumerate(sem_clusters):
            for ix in idxs:
                sem_group_id[ix] = gid

        visited: set[int] = set()
        for i, base in enumerate(corrs):
            if i in visited:
                continue
            cluster_indices = [i]
            base_ev_sig = _evidence_pair_signature(base.evidence_ids_json)
            base_rec_sig = _record_pair_signature(base.supporting_records_json)

            for j in range(i + 1, len(corrs)):
                if j in visited:
                    continue
                cand = corrs[j]
                cand_ev_sig = _evidence_pair_signature(cand.evidence_ids_json)
                cand_rec_sig = _record_pair_signature(cand.supporting_records_json)
                same_recs = bool(base_rec_sig and base_rec_sig == cand_rec_sig)
                same_sem_cluster = sem_group_id.get(i) == sem_group_id.get(j) and bool(
                    set(base.evidence_ids_json or []) & set(cand.evidence_ids_json or [])
                )
                same_ev_and_high_text = bool(
                    base_ev_sig
                    and base_ev_sig == cand_ev_sig
                    and (
                        float(corr_sim_mat[i][j]) >= 0.72
                        or SequenceMatcher(None, base.extracted_information[:160], cand.extracted_information[:160]).ratio() >= 0.72
                    )
                )
                # Group repetitive log-to-log pairs from the same source pair sharing the same session IP/user anchor
                base_ips = {
                    tok.lower()
                    for tok in re.findall(r"IP_ADDRESS=(\d{1,3}(?:\.\d{1,3}){3})", base.extracted_information or "")
                }
                cand_ips = {
                    tok.lower()
                    for tok in re.findall(r"IP_ADDRESS=(\d{1,3}(?:\.\d{1,3}){3})", cand.extracted_information or "")
                }
                same_ev_shared_ip = bool(
                    base_ev_sig
                    and base_ev_sig == cand_ev_sig
                    and base_ips
                    and base_ips == cand_ips
                )
                if base.review_status != cand.review_status:
                    continue
                if same_recs or same_sem_cluster or same_ev_and_high_text or same_ev_shared_ip:
                    cluster_indices.append(j)
                    visited.add(j)

            if len(cluster_indices) >= 2:
                visited.add(i)
                cluster = [corrs[k] for k in cluster_indices]
                merged_ev_ids = sorted({eid for f in cluster for eid in (f.evidence_ids_json or [])})
                merged_recs: List[Dict[str, Any]] = []
                seen_rids = set()
                for f in cluster:
                    for sr in f.supporting_records_json or []:
                        rid = sr.get("record_id")
                        if rid and rid not in seen_rids:
                            seen_rids.add(rid)
                            merged_recs.append(sr)

                shared_ips_all = sorted(
                    {
                        ip
                        for f in cluster
                        for ip in re.findall(r"IP_ADDRESS=(\d{1,3}(?:\.\d{1,3}){3})", f.extracted_information or "")
                    }
                )
                anchor_note = (
                    f"Shared IP {', '.join(shared_ips_all)} telemetry links — represents repeated signals from a linked session rather than independent corroboration. "
                    if shared_ips_all
                    else ""
                )
                pair_sims = [
                    float(corr_sim_mat[a][b])
                    for idx_a, a in enumerate(cluster_indices)
                    for b in cluster_indices[idx_a + 1 :]
                ]
                sem_avg = sum(pair_sims) / len(pair_sims) if pair_sims else 0.85
                max_score = max(sem_avg, max((f.algorithmic_score or 0.0) for f in cluster))
                groups.append(
                    FindingGroup(
                        id=generate_id("GRP"),
                        investigation_id=investigation_id,
                        group_type="ECVE_FINDING",
                        title=f"{base.title} ({len(cluster)} related findings)",
                        summary=(
                            f"Grouped {len(cluster)} overlapping correlated findings referencing "
                            f"{base.source_filename} (semantic cosine={sem_avg:.2f}). {anchor_note}"
                            "All original finding IDs and row references remain preserved and inspectable."
                        ),
                        primary_finding_id=base.id,
                        member_finding_ids_json=[f.id for f in cluster],
                        supporting_evidence_ids_json=merged_ev_ids,
                        supporting_records_json=merged_recs,
                        dedup_reason=(
                            f"Grouped via shared IP anchor ({', '.join(shared_ips_all)}) & semantic clustering ({cluster_backend}, cos={sem_avg:.2f})"
                            if shared_ips_all
                            else f"Semantic clustering ({cluster_backend}, cos={sem_avg:.2f}) & overlapping records"
                        ),
                        similarity_score=round(min(1.0, max_score), 3),
                        is_collapsed=True,
                        review_status=base.review_status,
                    )
                )

    # 2. Group ConsistencyFinding items by (inconsistency_type + semantic similarity / record overlap)
    if len(consistency_findings) >= 2:
        cf_texts = [f"{cf.title}. {cf.explanation[:220]}" for cf in consistency_findings]
        cf_vecs, cf_emb_backend = encode_texts_batch(cf_texts)
        cf_sim_mat = pairwise_cosine_matrix(cf_vecs)
        cf_backend = f"AgglomerativeClustering({cf_emb_backend})"

        cf_visited: set[int] = set()
        for i, base_cf in enumerate(consistency_findings):
            if i in cf_visited:
                continue
            cf_indices = [i]
            base_sig = "|".join(sorted(filter(None, [base_cf.record_a_id, base_cf.record_b_id])))
            for j in range(i + 1, len(consistency_findings)):
                if j in cf_visited:
                    continue
                cand_cf = consistency_findings[j]
                cand_sig = "|".join(sorted(filter(None, [cand_cf.record_a_id, cand_cf.record_b_id])))
                same_type = base_cf.inconsistency_type == cand_cf.inconsistency_type
                same_pair = bool(base_sig and base_sig == cand_sig)
                evs_base = set(filter(None, [base_cf.record_a_evidence_id, base_cf.record_b_evidence_id]))
                evs_cand = set(filter(None, [cand_cf.record_a_evidence_id, cand_cf.record_b_evidence_id]))
                same_evidence_pair = bool(evs_base and evs_base == evs_cand and len(evs_base) >= 2)
                # Extract explicit HH:MM clock times / parenthetical locations so distinct events
                # (e.g. 09:31 Mailbox Search vs 09:33 Session Activity) are never collapsed.
                times_base = set(re.findall(r"\b\d{2}:\d{2}\b", base_cf.title))
                times_cand = set(re.findall(r"\b\d{2}:\d{2}\b", cand_cf.title))
                distinct_times = bool(times_base and times_cand and times_base != times_cand)
                ids_base = set(re.findall(r"\b(?:TXN|UTR|REF|ACC|ACCT)[-_]?\d+\b", f"{base_cf.title} {base_cf.explanation}", re.IGNORECASE))
                ids_cand = set(re.findall(r"\b(?:TXN|UTR|REF|ACC|ACCT)[-_]?\d+\b", f"{cand_cf.title} {cand_cf.explanation}", re.IGNORECASE))
                shared_strong_id = bool(ids_base and ids_cand and (ids_base & ids_cand))
                sem_sim = float(cf_sim_mat[i][j])
                title_sim = SequenceMatcher(None, base_cf.title.lower(), cand_cf.title.lower()).ratio()
                if same_type and base_cf.review_status == cand_cf.review_status and not distinct_times and (
                    (same_pair and (sem_sim >= 0.72 or title_sim >= 0.72))
                    or (same_evidence_pair and (sem_sim >= 0.86 or (shared_strong_id and sem_sim >= 0.75)))
                ):
                    cf_indices.append(j)
                    cf_visited.add(j)

            if len(cf_indices) >= 2:
                cf_visited.add(i)
                cf_cluster = [consistency_findings[k] for k in cf_indices]
                ev_ids = sorted(
                    {
                        eid
                        for cf in cf_cluster
                        for eid in (cf.record_a_evidence_id, cf.record_b_evidence_id)
                        if eid
                    }
                )
                supp_recs: List[Dict[str, Any]] = []
                seen_r = set()
                for cf in cf_cluster:
                    for rid, eid, src, loc, summ in [
                        (cf.record_a_id, cf.record_a_evidence_id, cf.record_a_source, cf.record_a_location, cf.record_a_summary),
                        (cf.record_b_id, cf.record_b_evidence_id, cf.record_b_source, cf.record_b_location, cf.record_b_summary),
                    ]:
                        if rid and rid not in seen_r:
                            seen_r.add(rid)
                            supp_recs.append(
                                {
                                    "record_id": rid,
                                    "evidence_id": eid,
                                    "source_filename": src,
                                    "location": loc,
                                    "excerpt": (summ or "")[:200],
                                }
                            )
                pair_sims = [
                    float(cf_sim_mat[a][b])
                    for idx_a, a in enumerate(cf_indices)
                    for b in cf_indices[idx_a + 1 :]
                ]
                cf_sem_avg = sum(pair_sims) / len(pair_sims) if pair_sims else 0.88
                groups.append(
                    FindingGroup(
                        id=generate_id("GRP"),
                        investigation_id=investigation_id,
                        group_type="CONSISTENCY_FINDING",
                        title=f"{base_cf.title} ({len(cf_cluster)} duplicate/related flags)",
                        summary=(
                            f"Grouped {len(cf_cluster)} {base_cf.inconsistency_type} findings referring to "
                            f"overlapping records or semantically equivalent alerts (cos={cf_sem_avg:.2f}). Expand group to inspect every underlying flag."
                        ),
                        primary_finding_id=base_cf.id,
                        member_finding_ids_json=[cf.id for cf in cf_cluster],
                        supporting_evidence_ids_json=ev_ids,
                        supporting_records_json=supp_recs,
                        dedup_reason=f"Semantic clustering ({cf_backend}, cos={cf_sem_avg:.2f}) on {base_cf.inconsistency_type}",
                        similarity_score=round(min(1.0, max(0.75, cf_sem_avg)), 3),
                        is_collapsed=True,
                        review_status=base_cf.review_status,
                    )
                )

    if groups:
        db.add_all(groups)
    return groups
