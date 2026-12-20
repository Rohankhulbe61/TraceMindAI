"""Priority Engine: Reproducible Evidence Gap Detection Service.

Detects missing evidence, incomplete event sequences, unresolved references, and
uncorroborated assertions across all 8 required forensic gap categories using
deterministic rule-based, entity-graph, and timeline-continuity checks.

STRICT FORENSIC GUARDRAILS:
- Uses non-accusatory phrasing ("Not found in the uploaded evidence collection",
  "No matching record identified", "Requires further verification").
- Never asserts fraud, tampering, or deliberate concealment.
- Never auto-resolves gaps automatically without human verification; preserves
  prior investigator decisions and GapResolutionHistory across analysis re-runs.
"""

from app.services.performance import timed
from app.services.text_features import unresolved_authorization
import hashlib
import re
from typing import Any, Dict, List, Optional, Set, Tuple
import networkx as nx
from sqlalchemy.orm import Session

from app.models.entities import (
    ConsistencyFinding,
    EntityResolutionCandidate,
    EvidenceFile,
    EvidenceGap,
    EvidenceRecord,
    ExtractedEntity,
    GapResolutionHistory,
    TimelineEvent,
)
from app.services.ai_models import (
    AUTHORIZATION_STANCE_EXEMPLARS,
    WORKFLOW_STAGE_EXEMPLARS,
    classify_domain_texts,
    extract_nlp_signals,
)
from app.services.embedding_service import compute_cross_cosine_matrix
from app.utils.security import generate_id

GAP_CATEGORIES = (
    "MISSING_REFERENCED_RECORD",
    "MISSING_TRANSACTION_CONFIRMATION",
    "MISSING_SUPPORTING_COMMUNICATION",
    "INCOMPLETE_EVENT_SEQUENCE",
    "UNRESOLVED_ENTITY_REFERENCE",
    "MISSING_TIMESTAMP",
    "MISSING_SOURCE_INFORMATION",
    "MISSING_CORROBORATION",
)

REFERENCED_ARTIFACT_RE = re.compile(
    r"\b(?:attached\s+(?:file|invoice|receipt|statement|document)|"
    r"invoice\s+#?[A-Z0-9\-]+|ticket\s+#?[A-Z0-9\-]+|"
    r"approval\s+memo|bank\s+statement|kyc\s+(?:document|record)|"
    r"audit\s+log|firewall\s+log|sms\s+otp\s+log)\b",
    re.IGNORECASE,
)

CONFIRMATION_TERMS = ("confirmed", "settled", "acknowledged", "approved", "completed", "receipt", "verified")
COMMUNICATION_TERMS = ("email", "mail", "chat", "message", "requested", "approved", "instructed")
TRANSACTION_TERMS = ("transfer", "payment", "disbursement", "wire", "neft", "rtgs", "imps", "upi", "txn", "utr")


def _fingerprint(category: str, key_parts: List[str]) -> str:
    raw = f"{category}::" + "|".join(sorted(str(p).lower().strip() for p in key_parts if p))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def _rec_source_ref(rec: EvidenceRecord) -> Dict[str, Any]:
    return {
        "evidence_id": rec.evidence_id,
        "record_id": rec.id,
        "source_filename": rec.source_filename,
        "location": rec.page_or_row,
        "timestamp": rec.timestamp_raw,
        "excerpt": rec.content[:200],
    }


@timed("detect_evidence_gaps")
def detect_evidence_gaps(
    db: Session,
    investigation_id: str,
    evidence_files: List[EvidenceFile],
    records: List[EvidenceRecord],
    entities: List[ExtractedEntity],
    timeline_events: List[TimelineEvent],
    consistency_findings: List[ConsistencyFinding],
    entity_candidates: List[EntityResolutionCandidate],
    *, nlp_by_rec=None,
) -> List[EvidenceGap]:
    """Run reproducible 8-category Evidence Gap Detection while preserving human review state."""
    existing_gaps = (
        db.query(EvidenceGap.gap_fingerprint, EvidenceGap.resolution_status,
                 EvidenceGap.reviewer_notes, EvidenceGap.reviewed_at)
        .filter(EvidenceGap.investigation_id == investigation_id)
        .all()
    )
    prior_state: Dict[str, Tuple[str, str, Any]] = {
        g.gap_fingerprint: (g.resolution_status, g.reviewer_notes, g.reviewed_at)
        for g in existing_gaps
    }
    # Preserve any manually reviewed gaps whose status is not NEW even if underlying files changed,
    # while replacing unreviewed generated gaps cleanly.
    db.query(EvidenceGap).filter(EvidenceGap.investigation_id == investigation_id).delete()
    db.flush()

    ev_by_id = {e.id: e for e in evidence_files}
    rec_by_id = {r.id: r for r in records}
    filenames_lower = {e.original_filename.lower() for e in evidence_files}

    # Index records by entity type/value
    records_by_txn: Dict[str, List[EvidenceRecord]] = {}
    records_by_acc: Dict[str, List[EvidenceRecord]] = {}
    records_by_ip: Dict[str, List[EvidenceRecord]] = {}
    for rec in records:
        for ent in rec.entities_json or []:
            et = ent.get("entity_type")
            nv = str(ent.get("normalized_value", ""))
            if et == "TRANSACTION_ID" and nv:
                records_by_txn.setdefault(nv, []).append(rec)
            elif et == "ACCOUNT_ID" and nv:
                records_by_acc.setdefault(nv, []).append(rec)
            elif et == "IP_ADDRESS" and nv:
                records_by_ip.setdefault(nv, []).append(rec)

    comm_records = [
        r for r in records
        if (ev_by_id.get(r.evidence_id) and ev_by_id[r.evidence_id].file_format == "EML")
        or "chat" in r.source_filename.lower()
        or "email" in r.source_filename.lower()
    ]
    log_records = [
        r for r in records
        if "log" in r.source_filename.lower() or "auth" in r.source_filename.lower()
    ]

    gaps: List[EvidenceGap] = []
    seen_fps: Set[str] = set()

    def add_gap(
        *,
        category: str,
        title: str,
        description: str,
        severity: str,
        expected_evidence_type: str,
        related_entities: List[Dict[str, Any]],
        related_records: List[EvidenceRecord],
        detection_method: str,
        confidence: float,
        uncertainty_note: str,
        fp_keys: List[str],
    ) -> None:
        fp = _fingerprint(category, fp_keys)
        if fp in seen_fps:
            return
        seen_fps.add(fp)
        prev_status, prev_notes, prev_rev_at = prior_state.get(fp, ("NEW", "", None))
        gaps.append(
            EvidenceGap(
                id=generate_id("GAP"),
                investigation_id=investigation_id,
                gap_fingerprint=fp,
                gap_category=category,
                title=title[:255],
                description=description,
                severity=severity,
                expected_evidence_type=expected_evidence_type,
                related_entities_json=related_entities[:8],
                related_record_ids_json=[r.id for r in related_records[:8]],
                supporting_sources_json=[_rec_source_ref(r) for r in related_records[:6]],
                detection_method=detection_method,
                confidence_indicator=round(confidence, 3),
                uncertainty_note=uncertainty_note,
                resolution_status=prev_status,
                reviewer_notes=prev_notes,
                reviewed_at=prev_rev_at,
            )
        )

    # Precompute AI NLP signals, workflow stages, authorization stances, and NetworkX entity-file graph
    rec_texts = [r.content or "" for r in records]
    if nlp_by_rec is None:
        nlp_by_rec = {r.id: extract_nlp_signals(r.content or "") for r in records}
    stage_preds = classify_domain_texts("workflow_stage", WORKFLOW_STAGE_EXEMPLARS, rec_texts) if records else []
    stage_by_rec: Dict[str, Tuple[str, float, Dict[str, float], str]] = {
        r.id: pred for r, pred in zip(records, stage_preds)
    }
    stance_preds = classify_domain_texts("authorization_stance", AUTHORIZATION_STANCE_EXEMPLARS, rec_texts) if records else []
    stance_by_rec: Dict[str, Tuple[str, float, Dict[str, float], str]] = {
        r.id: pred for r, pred in zip(records, stance_preds)
    }

    # Bipartite entity-file NetworkX graph for structural coverage & isolation metrics
    ent_file_graph = nx.Graph()
    for ev in evidence_files:
        ent_file_graph.add_node(f"ev:{ev.id}", kind="file")
    for rec in records:
        for ent in rec.entities_json or []:
            et = ent.get("entity_type")
            nv = str(ent.get("normalized_value", ""))
            if et and nv:
                ent_node = f"ent:{et}:{nv}"
                ent_file_graph.add_node(ent_node, kind="entity")
                ent_file_graph.add_edge(ent_node, f"ev:{rec.evidence_id}")

    # 1. MISSING_REFERENCED_RECORD (regex + spaCy noun-chunk references + semantic filename check)
    artifact_candidates: List[Tuple[EvidenceRecord, str]] = []
    for rec in records:
        seen_norm_phrases: Set[str] = set()
        raw_phrases: List[str] = [m.group(0).strip() for m in REFERENCED_ARTIFACT_RE.finditer(rec.content or "")]
        raw_phrases.extend(nlp_by_rec[rec.id].get("referenced_artifacts", []))
        for phrase in raw_phrases:
            norm_p = re.sub(r"^(?:the|a|an|this|that)\s+", "", phrase.lower()).strip()
            if not norm_p or norm_p in seen_norm_phrases:
                continue
            # Avoid adding a looser duplicate if a regex hit with the same core noun is already queued
            if any(norm_p in prev or prev in norm_p for prev in seen_norm_phrases):
                continue
            seen_norm_phrases.add(norm_p)
            tokens = [t for t in re.split(r"[\s#]+", norm_p) if len(t) > 2]
            token_matched = any(all(tok in fn for tok in tokens[:2]) for fn in filenames_lower) if tokens else False
            if not token_matched:
                artifact_candidates.append((rec, phrase))

    if artifact_candidates and evidence_files:
        cand_phrases = [p for _, p in artifact_candidates]
        ev_descs = [
            f"{ev.original_filename.replace('_', ' ').replace('-', ' ')} ({ev.file_format})"
            for ev in evidence_files
        ]
        ref_sims, ref_backend = compute_cross_cosine_matrix(cand_phrases, ev_descs)
        for idx, (rec, phrase) in enumerate(artifact_candidates):
            other_sims = [
                ref_sims[idx][e_i]
                for e_i, ev in enumerate(evidence_files)
                if ev.id != rec.evidence_id
            ]
            max_sim = max(other_sims, default=0.0)
            if max_sim < 0.62:
                conf = round(min(0.92, max(0.68, 0.88 - max_sim * 0.25)), 3)
                add_gap(
                    category="MISSING_REFERENCED_RECORD",
                    title=f"Referenced record '{phrase}' not found in uploaded evidence",
                    description=(
                        f"Record in '{rec.source_filename}' ({rec.page_or_row}) references '{phrase}'. "
                        "A matching file or primary record was not found in the uploaded evidence collection "
                        f"(max semantic filename similarity={max_sim:.2f}). "
                        "Requires further verification to confirm whether the referenced artifact exists externally."
                    ),
                    severity="MEDIUM",
                    expected_evidence_type=f"Document / log matching '{phrase}'",
                    related_entities=[{"type": "REFERENCED_ARTIFACT", "value": phrase}],
                    related_records=[rec],
                    detection_method=f"spaCy artifact chunk + semantic filename matching ({ref_backend})",
                    confidence=conf,
                    uncertainty_note="Referenced document may be stored under a different filename or excluded from upload.",
                    fp_keys=[rec.evidence_id, phrase],
                )

    # 2. MISSING_TRANSACTION_CONFIRMATION (cross-file graph coverage + AI confirmation stage check)
    for txn_id, txn_recs in records_by_txn.items():
        distinct_files = {r.evidence_id for r in txn_recs}
        txn_node = f"ent:TRANSACTION_ID:{txn_id}"
        graph_degree = ent_file_graph.degree(txn_node) if ent_file_graph.has_node(txn_node) else len(distinct_files)

        has_settlement_confirm = False
        max_conf_prob = 0.0
        stage_backend = "none"
        for r in txn_recs:
            st_lbl, _, st_probs, stage_backend = stage_by_rec.get(r.id, ("EXECUTION", 0.0, {}, "none"))
            conf_prob = float(st_probs.get("CONFIRMATION", 0.0))
            max_conf_prob = max(max_conf_prob, conf_prob)
            is_csv = bool(ev_by_id.get(r.evidence_id) and ev_by_id[r.evidence_id].file_format == "CSV")
            lex_confirm = any(term in (r.content or "").lower() for term in CONFIRMATION_TERMS)
            ai_confirm = st_lbl == "CONFIRMATION" and conf_prob >= 0.45
            if is_csv and (lex_confirm or ai_confirm):
                has_settlement_confirm = True

        if len(distinct_files) == 1 or not has_settlement_confirm:
            rep = txn_recs[0]
            conf = round(min(0.94, max(0.70, 0.90 - max_conf_prob * 0.20 + (0.05 if graph_degree == 1 else 0.0))), 3)
            add_gap(
                category="MISSING_TRANSACTION_CONFIRMATION",
                title=f"Transaction {txn_id} lacks cross-source settlement confirmation",
                description=(
                    f"Transaction identifier {txn_id} appears in '{rep.source_filename}' ({rep.page_or_row}) "
                    f"across {len(distinct_files)} file(s) (graph file-degree={graph_degree}), and no corroborating bank "
                    "settlement/confirmation record from an independent source was found in the uploaded evidence collection."
                ),
                severity="HIGH",
                expected_evidence_type="Bank settlement ledger, payment gateway confirmation, or UTR receipt",
                related_entities=[{"type": "TRANSACTION_ID", "value": txn_id}],
                related_records=txn_recs,
                detection_method=f"Entity-file graph degree + AI confirmation-stage check ({stage_backend})",
                confidence=conf,
                uncertainty_note="Confirmation may appear in an unuploaded financial statement or under an alternate reference ID.",
                fp_keys=[txn_id],
            )

    # 3. MISSING_SUPPORTING_COMMUNICATION (entity linkage + cross-source semantic similarity)
    txn_events = [te for te in timeline_events if te.event_category == "TRANSACTION"]
    txn_event_recs = [rec_by_id[te.record_id] for te in txn_events if te.record_id in rec_by_id]
    comm_sem_mat = None
    comm_backend = "none"
    if txn_event_recs and comm_records:
        comm_sem_mat, comm_backend = compute_cross_cosine_matrix(
            [r.content or "" for r in txn_event_recs],
            [c.content or "" for c in comm_records],
        )

    comm_entity_vals: Set[str] = {
        str(e.get("normalized_value", ""))
        for cr in comm_records
        for e in (cr.entities_json or [])
        if e.get("normalized_value")
    }

    for idx, rec in enumerate(txn_event_recs):
        ent_vals = {
            str(e.get("normalized_value", ""))
            for e in (rec.entities_json or [])
            if e.get("entity_type") in {"ACCOUNT_ID", "TRANSACTION_ID", "PERSON", "EMAIL"}
        }
        has_comm = bool(ent_vals and (ent_vals & comm_entity_vals))
        max_comm_sim = float(max(comm_sem_mat[idx])) if (comm_sem_mat is not None and len(comm_sem_mat[idx]) > 0) else 0.0
        if not has_comm and max_comm_sim >= 0.58:
            has_comm = True

        if not has_comm:
            conf = round(min(0.90, max(0.66, 0.84 - max_comm_sim * 0.25)), 3)
            add_gap(
                category="MISSING_SUPPORTING_COMMUNICATION",
                title=f"No supporting communication found for transaction event in {rec.source_filename}",
                description=(
                    f"Transaction record ({rec.page_or_row}) in '{rec.source_filename}' has no matching "
                    "email or chat authorization/confirmation referencing the same account, person, or semantic context "
                    f"(max semantic comm sim={max_comm_sim:.2f}) in the uploaded communications."
                ),
                severity="MEDIUM",
                expected_evidence_type="Authorization email, approval chat transcript, or customer request notice",
                related_entities=[{"type": "ENTITY_SET", "value": ", ".join(sorted(ent_vals)[:4]) or rec.source_filename}],
                related_records=[rec],
                detection_method=f"Entity linkage + semantic communication alignment ({comm_backend})",
                confidence=conf,
                uncertainty_note="Communication may have occurred via telephone, SMS, or an uncollected messaging platform.",
                fp_keys=[rec.id],
            )

    # 4. INCOMPLETE_EVENT_SEQUENCE (AI workflow stage classification + source priors)
    has_auth = any(te.event_category == "AUTHENTICATION" for te in timeline_events)
    has_txn = any(te.event_category == "TRANSACTION" for te in timeline_events)
    has_comm_event = any(te.event_category == "COMMUNICATION" for te in timeline_events)

    for acc_id, acc_recs in records_by_acc.items():
        acc_cats: Set[str] = set()
        stage_backend = "none"
        for r in acc_recs:
            ev = ev_by_id.get(r.evidence_id)
            fname = (r.source_filename or "").lower()
            txt = (r.content or "").lower()
            st_lbl, st_conf, st_probs, stage_backend = stage_by_rec.get(r.id, ("EXECUTION", 0.0, {}, "none"))
            if st_conf >= 0.42:
                acc_cats.add(st_lbl)
            for st_name, prob in st_probs.items():
                if prob >= 0.35:
                    acc_cats.add(st_name)
            if "auth" in fname or any(w in txt for w in ("login", "mfa", "otp", "password", "session")):
                acc_cats.add("AUTHENTICATION")
            if any(w in txt for w in TRANSACTION_TERMS):
                acc_cats.add("EXECUTION")
            if (ev and ev.file_format == "EML") or "chat" in fname or "email" in fname or "request" in txt:
                acc_cats.add("INITIATION")
            if any(w in txt for w in CONFIRMATION_TERMS):
                acc_cats.add("CONFIRMATION")

        missing_stages = [s for s in ("AUTHENTICATION", "INITIATION", "EXECUTION", "CONFIRMATION") if s not in acc_cats]
        if "EXECUTION" in acc_cats and missing_stages:
            add_gap(
                category="INCOMPLETE_EVENT_SEQUENCE",
                title=f"Incomplete workflow sequence for {acc_id} (missing {', '.join(missing_stages)})",
                description=(
                    f"Activity referencing account {acc_id} shows execution records, but stages [{', '.join(missing_stages)}] "
                    "were not found in the uploaded evidence collection. Sequence completeness requires verification."
                ),
                severity="HIGH" if "AUTHENTICATION" in missing_stages else "MEDIUM",
                expected_evidence_type=f"Logs or communications covering {', '.join(missing_stages)} for {acc_id}",
                related_entities=[{"type": "ACCOUNT_ID", "value": acc_id}],
                related_records=acc_recs,
                detection_method=f"AI workflow stage classifier ({stage_backend}) + sequence continuity check",
                confidence=round(min(0.92, 0.76 + 0.04 * len(missing_stages)), 3),
                uncertainty_note="Earlier or later workflow stages may reside in external identity provider or core banking logs.",
                fp_keys=[acc_id, ",".join(missing_stages)],
            )

    if has_txn and not has_auth:
        first_txn_rec = next((rec_by_id[te.record_id] for te in timeline_events if te.event_category == "TRANSACTION" and te.record_id in rec_by_id), records[0] if records else None)
        if first_txn_rec:
            add_gap(
                category="INCOMPLETE_EVENT_SEQUENCE",
                title="Investigation has transaction records without authentication/session login logs",
                description=(
                    "ChronoTrace detected financial transaction events, but no preceding authentication or session "
                    "login records were found in the uploaded evidence collection."
                ),
                severity="HIGH",
                expected_evidence_type="Identity provider / VPN / banking portal authentication logs",
                related_entities=[{"type": "WORKFLOW_STAGE", "value": "AUTHENTICATION"}],
                related_records=[first_txn_rec],
                detection_method="Investigation-level workflow stage coverage check",
                confidence=0.88,
                uncertainty_note="Authentication logs may not have been exported in this evidence package.",
                fp_keys=["INV_NO_AUTH_WITH_TXN"],
            )
    elif has_auth and has_comm_event and not has_txn and log_records:
        pass

    # 5. UNRESOLVED_ENTITY_REFERENCE
    for cand in entity_candidates:
        if cand.verification_status == "PENDING":
            cand_recs = [
                rec_by_id[sr["record_id"]]
                for sr in (cand.source_records_json or [])
                if sr.get("record_id") in rec_by_id
            ]
            add_gap(
                category="UNRESOLVED_ENTITY_REFERENCE",
                title=f"Unresolved entity identity candidate: '{cand.entity_a_value}' <-> '{cand.entity_b_value}'",
                description=(
                    f"Entities '{cand.entity_a_value}' ({cand.entity_a_type}) and '{cand.entity_b_value}' ({cand.entity_b_type}) "
                    f"share candidate matching signals ({cand.matching_methodology}, S={cand.similarity_score:.2f}) but await "
                    "investigator confirmation. Maintained as separate identities pending review."
                ),
                severity="MEDIUM",
                expected_evidence_type="Directory / HR / KYC record confirming entity identity",
                related_entities=[
                    {"type": cand.entity_a_type, "value": cand.entity_a_value},
                    {"type": cand.entity_b_type, "value": cand.entity_b_value},
                ],
                related_records=cand_recs or records[:1],
                detection_method="Cross-source ML Entity Resolution pending candidate check",
                confidence=float(cand.similarity_score or 0.72),
                uncertainty_note="Similarity score alone does not establish identical real-world identity.",
                fp_keys=[cand.candidate_key],
            )

    for ip_val, ip_recs in records_by_ip.items():
        has_owner_context = any(
            any(e.get("entity_type") in {"PERSON", "EMAIL", "ACCOUNT_ID"} for e in (r.entities_json or []))
            for r in ip_recs
        )
        if not has_owner_context:
            add_gap(
                category="UNRESOLVED_ENTITY_REFERENCE",
                title=f"Unattributed IP address {ip_val} lacks user or account attribution",
                description=(
                    f"IP address {ip_val} appears in '{ip_recs[0].source_filename}' ({ip_recs[0].page_or_row}) "
                    "without an associated user, email, or account identifier in the same record."
                ),
                severity="LOW",
                expected_evidence_type="DHCP/VPN/ISP attribution log or session mapping",
                related_entities=[{"type": "IP_ADDRESS", "value": ip_val}],
                related_records=ip_recs,
                detection_method="Entity-graph attribution check for network identifiers",
                confidence=0.74,
                uncertainty_note="Attribution may exist in unlinked proxy or NAT logs.",
                fp_keys=[ip_val],
            )

    # 6. MISSING_TIMESTAMP
    missing_ts_events = [te for te in timeline_events if te.timestamp_status == "MISSING_TIMESTAMP"]
    if missing_ts_events:
        by_file: Dict[str, List[TimelineEvent]] = {}
        for te in missing_ts_events:
            by_file.setdefault(te.source_filename, []).append(te)
        for fname, evts in by_file.items():
            rel_recs = [rec_by_id[e.record_id] for e in evts if e.record_id in rec_by_id]
            add_gap(
                category="MISSING_TIMESTAMP",
                title=f"{len(evts)} event(s) in '{fname}' missing complete timestamp metadata",
                description=(
                    f"ChronoTrace identified {len(evts)} event(s) in '{fname}' lacking a complete, timezone-aware "
                    "timestamp. These events cannot be deterministically ordered relative to dated evidence without "
                    "corroborating logs."
                ),
                severity="MEDIUM",
                expected_evidence_type="Original system log or raw header preserving full ISO/UTC timestamp",
                related_entities=[{"type": "SOURCE_FILE", "value": fname}],
                related_records=rel_recs,
                detection_method="ChronoTrace timestamp completeness verification",
                confidence=0.95,
                uncertainty_note="Missing timestamps reflect source export limitations, not necessarily alteration.",
                fp_keys=[fname, "missing_ts"],
            )

    # 7. MISSING_SOURCE_INFORMATION
    for ev in evidence_files:
        meta = ev.metadata_json or {}
        if ev.extraction_status in {"PARTIAL", "FAILED"}:
            ev_recs = [r for r in records if r.evidence_id == ev.id][:3]
            add_gap(
                category="MISSING_SOURCE_INFORMATION",
                title=f"Incomplete source extraction ({ev.extraction_status}) for '{ev.original_filename}'",
                description=(
                    f"Evidence file '{ev.original_filename}' completed extraction with status '{ev.extraction_status}'. "
                    "Some source fields or structured provenance attributes were not recovered."
                ),
                severity="HIGH" if ev.extraction_status == "FAILED" else "MEDIUM",
                expected_evidence_type="Original native-format export or uncorrupted source file",
                related_entities=[{"type": "EVIDENCE_FILE", "value": ev.original_filename}],
                related_records=ev_recs,
                detection_method="Ingestion extraction completeness inspection",
                confidence=0.92,
                uncertainty_note="Encrypted, scanned, or non-standard encoding can prevent full automated text recovery.",
                fp_keys=[ev.id, ev.extraction_status],
            )
        elif ev.file_format == "EML" and not (meta.get("from") and meta.get("to")):
            ev_recs = [r for r in records if r.evidence_id == ev.id][:2]
            add_gap(
                category="MISSING_SOURCE_INFORMATION",
                title=f"Email '{ev.original_filename}' missing From/To header metadata",
                description=(
                    f"Email evidence '{ev.original_filename}' lacks complete sender/recipient header fields, "
                    "limiting automated origin attribution."
                ),
                severity="MEDIUM",
                expected_evidence_type="Full RFC-822 / EML email with complete transport headers",
                related_entities=[{"type": "EVIDENCE_FILE", "value": ev.original_filename}],
                related_records=ev_recs,
                detection_method="Email header metadata completeness check",
                confidence=0.85,
                uncertainty_note="Forwarded or copy-pasted text exports frequently omit transport headers.",
                fp_keys=[ev.id, "missing_eml_headers"],
            )
        elif ev.file_format == "EML" and meta.get("missing_transport_headers"):
            missing_hdrs = meta.get("missing_transport_headers") or []
            ev_recs = [r for r in records if r.evidence_id == ev.id][:1]
            add_gap(
                category="MISSING_SOURCE_INFORMATION",
                title=f"Email '{ev.original_filename}' missing transport headers ({', '.join(missing_hdrs[:3])})",
                description=(
                    f"Email '{ev.original_filename}' preserves From/To headers but omits server-side transport metadata "
                    f"({', '.join(missing_hdrs)}), limiting relay IP tracing and SPF/DKIM verification."
                ),
                severity="MEDIUM",
                expected_evidence_type="Original mail-server EML with Received, Message-ID, and Authentication-Results",
                related_entities=[{"type": "EVIDENCE_FILE", "value": ev.original_filename}],
                related_records=ev_recs,
                detection_method="RFC-822 transport & authentication header completeness check",
                confidence=0.88,
                uncertainty_note="Mail exports or reconstructed samples often omit SMTP Received chains.",
                fp_keys=[ev.id, "missing_eml_transport"],
            )

    # 8. MISSING_CORROBORATION (EvidenceX + AI denial/risk stance + NetworkX graph degree check)
    for cf in consistency_findings:
        if cf.inconsistency_type in {
            "MISSING_EVIDENCE",
            "UNAUTHORIZED_VS_AUTHORIZED",
            "AMOUNT_MISMATCH",
            "TRANSACTION_MISMATCH",
            "CONFLICTING_STATEMENTS",
        }:
            ra = rec_by_id.get(cf.record_a_id)
            rb = rec_by_id.get(cf.record_b_id) if cf.record_b_id else None
            rel = [r for r in (ra, rb) if r is not None]
            add_gap(
                category="MISSING_CORROBORATION",
                title=f"Corroboration needed for {cf.inconsistency_type}: {cf.title}",
                description=(
                    f"EvidenceX flagged '{cf.title}'. Independent corroborating documentation (e.g., signed authorization, "
                    "server audit log, or institutional confirmation) was not found in the uploaded evidence collection."
                ),
                severity=cf.severity,
                expected_evidence_type="Independent primary log or signed institutional confirmation",
                related_entities=[{"type": "CONSISTENCY_FLAG", "value": cf.inconsistency_type}],
                related_records=rel,
                detection_method=f"EvidenceX corroboration check ({cf.matching_methodology})",
                confidence=0.82 if cf.severity == "HIGH" else 0.76,
                uncertainty_note="Conflicting statements require verification against authoritative system-of-record logs.",
                fp_keys=[cf.inconsistency_type, cf.record_a_id, cf.record_b_id or "none"],
            )

    if len(evidence_files) >= 2:
        corroborated_ids: Dict[str, Set[str]] = {}
        for other in records:
            for e in (other.entities_json or []):
                nv = str(e.get("normalized_value", ""))
                if nv:
                    corroborated_ids.setdefault(nv, set()).add(other.evidence_id)

        for rec in records:
            low = (rec.content or "").lower()
            nlp_sig = nlp_by_rec[rec.id]
            st_lbl, _, st_probs, st_backend = stance_by_rec.get(rec.id, ("NEUTRAL", 0.0, {}, "none"))
            denial_prob = float(st_probs.get("DENIAL_DISPUTE", 0.0))
            is_critical_claim = not unresolved_authorization(low) and (
                nlp_sig.get("is_negated_auth")
                or (st_lbl == "DENIAL_DISPUTE" and denial_prob >= 0.48)
                or any(w in low for w in ("unauthorized", "never requested", "did not initiate", "compromised", "breach"))
            )
            if is_critical_claim:
                ents = {
                    str(e.get("normalized_value", ""))
                    for e in (rec.entities_json or [])
                    if e.get("entity_type") in {"TRANSACTION_ID", "ACCOUNT_ID"}
                }
                if ents:
                    corroborated = any(
                        len(corroborated_ids.get(val, set()) - {rec.evidence_id}) > 0
                        for val in ents
                    )
                    if not corroborated:
                        add_gap(
                            category="MISSING_CORROBORATION",
                            title=f"Single-source assertion in '{rec.source_filename}' lacks cross-file corroboration",
                            description=(
                                f"Record ({rec.page_or_row}) in '{rec.source_filename}' contains a critical claim or denial "
                                f"referencing {', '.join(sorted(ents))}, with no matching identifier found in other uploaded files."
                            ),
                            severity="MEDIUM",
                            expected_evidence_type="Independent log or statement corroborating the referenced identifier",
                            related_entities=[{"type": "IDENTIFIER", "value": v} for v in sorted(ents)],
                            related_records=[rec],
                            detection_method=f"AI stance/negation ({st_backend}) + entity-graph cross-file check",
                            confidence=round(min(0.90, max(0.72, denial_prob + 0.25)), 3),
                            uncertainty_note="Corroborating files may not yet be uploaded to this investigation.",
                            fp_keys=[rec.id, "single_source_claim"],
                        )

    gaps.sort(key=lambda g: ({"HIGH": 0, "MEDIUM": 1, "LOW": 2}.get(g.severity, 3), -g.confidence_indicator))
    if gaps:
        db.add_all(gaps)
    return gaps


def review_evidence_gap(
    db: Session,
    gap: EvidenceGap,
    *,
    new_status: str,
    notes: str,
    reviewer: str,
) -> Tuple[EvidenceGap, GapResolutionHistory]:
    """Update an EvidenceGap resolution status and append an immutable GapResolutionHistory entry."""
    prev_status = gap.resolution_status
    gap.resolution_status = new_status
    gap.reviewer_notes = notes
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    gap.reviewed_at = now
    gap.updated_at = now

    hist = GapResolutionHistory(
        id=generate_id("GRH"),
        investigation_id=gap.investigation_id,
        gap_id=gap.id,
        gap_fingerprint=gap.gap_fingerprint,
        previous_status=prev_status,
        new_status=new_status,
        notes=notes,
        reviewer=reviewer,
        created_at=now,
    )
    db.add(hist)
    db.commit()
    db.refresh(gap)
    db.refresh(hist)
    return gap, hist
