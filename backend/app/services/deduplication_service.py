"""Finding Deduplication Service.

Groups duplicate or strongly overlapping ECVEFindings and ConsistencyFindings
into reversible FindingGroups while preserving every original finding ID and
supporting source record.
"""

from difflib import SequenceMatcher
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from app.models.entities import ConsistencyFinding, ECVEFinding, FindingGroup
from app.utils.security import generate_id


def _record_pair_signature(supporting_records: List[Dict[str, Any]]) -> str:
    ids = sorted({str(sr.get("record_id", "")) for sr in supporting_records if sr.get("record_id")})
    return "|".join(ids)


def _evidence_pair_signature(evidence_ids: List[str]) -> str:
    return "|".join(sorted({str(eid) for eid in (evidence_ids or [])}))


def build_finding_groups(
    db: Session,
    investigation_id: str,
    ecve_findings: List[ECVEFinding],
    consistency_findings: List[ConsistencyFinding],
) -> List[FindingGroup]:
    """Cluster overlapping ECVE and Consistency findings into reversible groups."""
    db.query(FindingGroup).filter(FindingGroup.investigation_id == investigation_id).delete()
    db.flush()

    groups: List[FindingGroup] = []

    # 1. Group ECVE CORRELATED_FINDING & OBSERVED_FACT overlaps by evidence pair / record similarity
    corrs = [f for f in ecve_findings if f.ecve_level == "CORRELATED_FINDING"]
    visited: set[str] = set()
    for i, base in enumerate(corrs):
        if base.id in visited:
            continue
        cluster = [base]
        base_ev_sig = _evidence_pair_signature(base.evidence_ids_json)
        base_rec_sig = _record_pair_signature(base.supporting_records_json)

        for cand in corrs[i + 1 :]:
            if cand.id in visited:
                continue
            cand_ev_sig = _evidence_pair_signature(cand.evidence_ids_json)
            cand_rec_sig = _record_pair_signature(cand.supporting_records_json)
            same_recs = bool(base_rec_sig and base_rec_sig == cand_rec_sig)
            same_ev_and_high_text = bool(
                base_ev_sig
                and base_ev_sig == cand_ev_sig
                and SequenceMatcher(None, base.extracted_information[:160], cand.extracted_information[:160]).ratio() >= 0.72
            )
            if same_recs or same_ev_and_high_text:
                cluster.append(cand)
                visited.add(cand.id)

        if len(cluster) >= 2:
            visited.add(base.id)
            merged_ev_ids = sorted({eid for f in cluster for eid in (f.evidence_ids_json or [])})
            merged_recs: List[Dict[str, Any]] = []
            seen_rids = set()
            for f in cluster:
                for sr in f.supporting_records_json or []:
                    rid = sr.get("record_id")
                    if rid and rid not in seen_rids:
                        seen_rids.add(rid)
                        merged_recs.append(sr)

            max_score = max((f.algorithmic_score or 0.0) for f in cluster)
            groups.append(
                FindingGroup(
                    id=generate_id("GRP"),
                    investigation_id=investigation_id,
                    group_type="ECVE_FINDING",
                    title=f"{base.title} ({len(cluster)} related findings)",
                    summary=(
                        f"Grouped {len(cluster)} overlapping correlated findings referencing "
                        f"{base.source_filename}. Original finding IDs remain preserved and inspectable."
                    ),
                    primary_finding_id=base.id,
                    member_finding_ids_json=[f.id for f in cluster],
                    supporting_evidence_ids_json=merged_ev_ids,
                    supporting_records_json=merged_recs,
                    dedup_reason="Overlapping source record pairs and shared algorithmic signals",
                    similarity_score=round(max_score, 3),
                    is_collapsed=True,
                    review_status=base.review_status,
                )
            )

    # 2. Group ConsistencyFinding items by (inconsistency_type + normalized record/value overlap)
    cf_visited: set[str] = set()
    for i, base_cf in enumerate(consistency_findings):
        if base_cf.id in cf_visited:
            continue
        cf_cluster = [base_cf]
        base_sig = "|".join(sorted(filter(None, [base_cf.record_a_id, base_cf.record_b_id])))
        for cand_cf in consistency_findings[i + 1 :]:
            if cand_cf.id in cf_visited:
                continue
            cand_sig = "|".join(sorted(filter(None, [cand_cf.record_a_id, cand_cf.record_b_id])))
            same_type = base_cf.inconsistency_type == cand_cf.inconsistency_type
            same_pair = bool(base_sig and base_sig == cand_sig)
            title_sim = SequenceMatcher(None, base_cf.title.lower(), cand_cf.title.lower()).ratio()
            if same_type and (same_pair or title_sim >= 0.82):
                cf_cluster.append(cand_cf)
                cf_visited.add(cand_cf.id)

        if len(cf_cluster) >= 2:
            cf_visited.add(base_cf.id)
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
            groups.append(
                FindingGroup(
                    id=generate_id("GRP"),
                    investigation_id=investigation_id,
                    group_type="CONSISTENCY_FINDING",
                    title=f"{base_cf.title} ({len(cf_cluster)} duplicate/related flags)",
                    summary=(
                        f"Grouped {len(cf_cluster)} {base_cf.inconsistency_type} findings referring to "
                        "overlapping records or descriptions. Expand group to inspect every underlying flag."
                    ),
                    primary_finding_id=base_cf.id,
                    member_finding_ids_json=[cf.id for cf in cf_cluster],
                    supporting_evidence_ids_json=ev_ids,
                    supporting_records_json=supp_recs,
                    dedup_reason=f"Duplicate/similar {base_cf.inconsistency_type} flag across overlapping evidence records",
                    similarity_score=0.9,
                    is_collapsed=True,
                    review_status=base_cf.review_status,
                )
            )

    for g in groups:
        db.add(g)
    db.flush()
    return groups
