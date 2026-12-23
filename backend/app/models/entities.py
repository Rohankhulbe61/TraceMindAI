"""Database models for TraceMind AI."""

from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    DDL,
    event,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
)
from sqlalchemy.orm import relationship
from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TranscriptionJob(Base):
    __tablename__ = "transcription_jobs"

    id = Column(String(64), primary_key=True)
    investigation_id = Column(String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True)
    owner_uid = Column(String(128), nullable=False, index=True)
    filename = Column(String(180), nullable=False)
    extension = Column(String(12), nullable=False)
    media_type = Column(String(16), nullable=False)
    size_bytes = Column(Integer, nullable=False)
    sha256 = Column(String(64), nullable=False)
    storage_ref = Column(Text, nullable=True)
    preview_ref = Column(Text, nullable=True)
    has_preview = Column(Boolean, nullable=False, default=False)
    preview_size = Column(Integer, nullable=False, default=0)
    preview_error = Column(String(255), nullable=True)
    status = Column(String(24), nullable=False, default="QUEUED", index=True)
    progress = Column(Integer, nullable=False, default=0)
    language = Column(String(16), nullable=True)
    requested_language = Column(String(16), nullable=True)
    word_timestamps = Column(Boolean, nullable=False, default=False)
    diarize = Column(Boolean, nullable=False, default=False)
    duration = Column(Float, nullable=True)
    segments = Column(JSON, nullable=False, default=list)
    error = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=True)
    heartbeat_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)


class UserProfile(Base):
    __tablename__ = "user_profiles"

    uid = Column(String(128), primary_key=True, index=True)
    email = Column(String(255), default="", nullable=False)
    display_name = Column(String(255), default="", nullable=False)
    photo_url = Column(String(1024), default="", nullable=False)
    workspace_name = Column(String(255), default="Digital Forensics Workspace", nullable=False)
    role = Column(String(64), default="Cybercrime Investigator", nullable=False)
    account_type = Column(String(32), default="investigator", nullable=False)
    storage_mode = Column(String(16), default="LOCAL", nullable=False)
    theme_preference = Column(String(16), default="dark", nullable=False)
    onboarding_completed = Column(Boolean, default=False, nullable=False)
    weight_semantic = Column(Float, default=0.45, nullable=False)
    weight_entity = Column(Float, default=0.35, nullable=False)
    weight_temporal = Column(Float, default=0.20, nullable=False)
    correlation_threshold = Column(Float, default=0.38, nullable=False)
    default_timezone = Column(String(64), default="Asia/Kolkata", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class Investigation(Base):
    __tablename__ = "investigations"

    id = Column(String(64), primary_key=True, index=True)
    owner_uid = Column(String(128), default="local-default", nullable=False, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, default="", nullable=False)
    notes = Column(Text, default="", nullable=False)
    status = Column(String(32), default="ACTIVE", nullable=False, index=True)
    is_demo = Column(Boolean, default=False, nullable=False)
    last_analyzed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    evidence_files = relationship(
        "EvidenceFile", back_populates="investigation", cascade="all, delete-orphan"
    )
    records = relationship(
        "EvidenceRecord", back_populates="investigation", cascade="all, delete-orphan"
    )
    entities = relationship(
        "ExtractedEntity", back_populates="investigation", cascade="all, delete-orphan"
    )
    timeline_events = relationship(
        "TimelineEvent", back_populates="investigation", cascade="all, delete-orphan"
    )
    consistency_findings = relationship(
        "ConsistencyFinding", back_populates="investigation", cascade="all, delete-orphan"
    )
    ecve_findings = relationship(
        "ECVEFinding", back_populates="investigation", cascade="all, delete-orphan"
    )
    audit_logs = relationship(
        "ReviewAuditLog", back_populates="investigation", cascade="all, delete-orphan"
    )
    entity_candidates = relationship(
        "EntityResolutionCandidate", back_populates="investigation", cascade="all, delete-orphan"
    )
    provenance_events = relationship(
        "EvidenceProvenanceEvent", back_populates="investigation", cascade="all, delete-orphan"
    )
    finding_groups = relationship(
        "FindingGroup", back_populates="investigation", cascade="all, delete-orphan"
    )
    evidence_gaps = relationship(
        "EvidenceGap", back_populates="investigation", cascade="all, delete-orphan"
    )
    gap_histories = relationship(
        "GapResolutionHistory", back_populates="investigation", cascade="all, delete-orphan"
    )
    narrative_record = relationship(
        "InvestigationNarrative", back_populates="investigation", uselist=False, cascade="all, delete-orphan"
    )
    readiness_record = relationship(
        "ReadinessAssessment", back_populates="investigation", uselist=False, cascade="all, delete-orphan"
    )


class EvidenceFile(Base):
    __tablename__ = "evidence_files"

    id = Column(String(64), primary_key=True, index=True)
    owner_uid = Column(String(128), default="local-default", nullable=False, index=True)
    investigation_id = Column(
        String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    original_filename = Column(String(255), nullable=False)
    file_format = Column(String(16), nullable=False)
    mime_type = Column(String(128), nullable=False)
    file_size = Column(Integer, nullable=False)
    sha256_hash = Column(String(64), nullable=False, index=True)
    original_path = Column(String(512), nullable=False)
    working_path = Column(String(512), nullable=False)
    storage_mode = Column(String(16), default="LOCAL", nullable=False)
    cloud_storage_path = Column(String(512), nullable=True)
    is_archive_container = Column(Boolean, default=False, nullable=False)
    parent_archive_id = Column(String(64), nullable=True, index=True)
    parent_archive_sha256 = Column(String(64), nullable=True)
    archive_relative_path = Column(String(512), nullable=True)
    extracted_at = Column(DateTime(timezone=True), nullable=True)
    processing_status = Column(String(32), default="UPLOADED", nullable=False)
    extraction_status = Column(String(32), default="PENDING", nullable=False)
    extracted_text = Column(Text, default="", nullable=False)
    metadata_json = Column(JSON, default=dict, nullable=False)
    error_message = Column(Text, nullable=True)
    uploaded_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    investigation = relationship("Investigation", back_populates="evidence_files")
    records = relationship(
        "EvidenceRecord", back_populates="evidence_file", cascade="all, delete-orphan"
    )
    entities = relationship(
        "ExtractedEntity", back_populates="evidence_file", cascade="all, delete-orphan"
    )


class EvidenceRecord(Base):
    __tablename__ = "evidence_records"
    __table_args__ = (
        Index("ix_evidence_records_inv_ev_idx", "investigation_id", "evidence_id", "record_index"),
    )

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_id = Column(
        String(64), ForeignKey("evidence_files.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_filename = Column(String(255), nullable=False)
    record_index = Column(Integer, nullable=False)
    page_or_row = Column(String(64), nullable=False)
    timestamp_raw = Column(String(128), nullable=True)
    timestamp_normalized = Column(DateTime(timezone=True), nullable=True, index=True)
    timezone_detected = Column(String(64), nullable=True)
    content = Column(Text, nullable=False)
    structured_json = Column(JSON, default=dict, nullable=False)
    entities_json = Column(JSON, default=list, nullable=False)
    embedding_json = Column(JSON, nullable=True)
    embedding_model = Column(String(128), nullable=True)

    investigation = relationship("Investigation", back_populates="records")
    evidence_file = relationship("EvidenceFile", back_populates="records")


class ExtractedEntity(Base):
    __tablename__ = "extracted_entities"

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_id = Column(
        String(64), ForeignKey("evidence_files.id", ondelete="CASCADE"), nullable=False, index=True
    )
    record_id = Column(
        String(64), ForeignKey("evidence_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entity_type = Column(String(64), nullable=False, index=True)
    value = Column(String(255), nullable=False)
    normalized_value = Column(String(255), nullable=False, index=True)
    page_or_row = Column(String(64), nullable=False)
    extraction_method = Column(String(64), nullable=False)

    investigation = relationship("Investigation", back_populates="entities")
    evidence_file = relationship("EvidenceFile", back_populates="entities")


class TimelineEvent(Base):
    __tablename__ = "timeline_events"
    __table_args__ = (
        Index("ix_timeline_events_inv_status", "investigation_id", "timestamp_status"),
    )

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_id = Column(
        String(64), ForeignKey("evidence_files.id", ondelete="CASCADE"), nullable=False, index=True
    )
    record_id = Column(
        String(64), ForeignKey("evidence_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_filename = Column(String(255), nullable=False)
    source_location = Column(String(64), nullable=False)
    description = Column(Text, nullable=False)
    event_category = Column(String(64), nullable=False)
    original_timestamp = Column(String(128), nullable=True)
    normalized_timestamp = Column(DateTime(timezone=True), nullable=True, index=True)
    timezone_info = Column(String(64), nullable=False, default="UNKNOWN")
    timestamp_status = Column(String(32), nullable=False, default="VALID")
    discrepancy_note = Column(Text, nullable=True)
    uncertainty_note = Column(String(255), nullable=False, default="Extracted from source record")
    confidence_indicator = Column(Float, nullable=False, default=0.75)
    review_status = Column(String(32), nullable=False, default="PENDING")

    investigation = relationship("Investigation", back_populates="timeline_events")


class ConsistencyFinding(Base):
    __tablename__ = "consistency_findings"

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    inconsistency_type = Column(String(64), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    explanation = Column(Text, nullable=False)
    severity = Column(String(16), nullable=False, default="MEDIUM")
    uncertainty_indicator = Column(String(128), nullable=False)
    record_a_id = Column(String(64), nullable=False)
    record_a_evidence_id = Column(String(64), nullable=False)
    record_a_source = Column(String(255), nullable=False)
    record_a_location = Column(String(64), nullable=False)
    record_a_summary = Column(Text, nullable=False)
    record_b_id = Column(String(64), nullable=True)
    record_b_evidence_id = Column(String(64), nullable=True)
    record_b_source = Column(String(255), nullable=True)
    record_b_location = Column(String(64), nullable=True)
    record_b_summary = Column(Text, nullable=True)
    matching_methodology = Column(String(255), nullable=False)
    review_status = Column(String(32), nullable=False, default="PENDING")
    reviewer_notes = Column(Text, default="", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    investigation = relationship("Investigation", back_populates="consistency_findings")


class ECVEFinding(Base):
    __tablename__ = "ecve_findings"
    __table_args__ = (
        Index("ix_ecve_findings_inv_level_status", "investigation_id", "ecve_level", "review_status"),
    )

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ecve_level = Column(String(64), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    extracted_information = Column(Text, nullable=False)
    evidence_ids_json = Column(JSON, default=list, nullable=False)
    source_filename = Column(String(255), nullable=False)
    source_record_id = Column(String(64), nullable=False)
    page_or_timestamp = Column(String(128), nullable=False)
    matching_methodology = Column(String(255), nullable=False)
    supporting_records_json = Column(JSON, default=list, nullable=False)
    algorithmic_score = Column(Float, nullable=True)
    score_breakdown_json = Column(JSON, default=dict, nullable=False)
    uncertainty_indicator = Column(String(64), nullable=False)
    review_status = Column(String(32), nullable=False, default="PENDING", index=True)
    reviewer_notes = Column(Text, default="", nullable=False)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    investigation = relationship("Investigation", back_populates="ecve_findings")


class ReviewAuditLog(Base):
    __tablename__ = "review_audit_logs"

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    target_type = Column(String(64), nullable=False)
    target_id = Column(String(64), nullable=False, index=True)
    previous_status = Column(String(32), nullable=False)
    new_status = Column(String(32), nullable=False)
    notes = Column(Text, default="", nullable=False)
    reviewer = Column(String(128), default="Lead Investigator", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    investigation = relationship("Investigation", back_populates="audit_logs")


class FaceSearchAudit(Base):
    """Server-only audit metadata. Never store images or embeddings."""
    __tablename__ = "face_search_audits"

    id = Column(String(64), primary_key=True)
    investigation_id = Column(String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True)
    owner_uid = Column(String(128), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    photo_sha256 = Column(String(64), nullable=False)
    candidates = Column(JSON, nullable=False)
    succeeded = Column(Boolean, nullable=False)


# Prevent direct access through the hosted PostgreSQL REST API.
event.listen(
    FaceSearchAudit.__table__, "after_create",
    DDL("ALTER TABLE face_search_audits ENABLE ROW LEVEL SECURITY").execute_if(dialect="postgresql"),
)


class ActivityEvent(Base):
    __tablename__ = "activity_events"

    id = Column(String(64), primary_key=True, index=True)
    owner_uid = Column(String(128), nullable=False, index=True)
    investigation_id = Column(String(64), nullable=True, index=True)
    event_type = Column(String(64), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    target_id = Column(String(64), nullable=True)
    actor_email = Column(String(255), default="", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class NotificationItem(Base):
    __tablename__ = "notifications"

    id = Column(String(64), primary_key=True, index=True)
    owner_uid = Column(String(128), nullable=False, index=True)
    investigation_id = Column(String(64), nullable=True)
    level = Column(String(16), default="info", nullable=False)
    title = Column(String(255), nullable=False)
    message = Column(Text, default="", nullable=False)
    is_read = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class AnalysisConfig(Base):
    __tablename__ = "analysis_configs"

    id = Column(Integer, primary_key=True, default=1)
    weight_semantic = Column(Float, default=0.45, nullable=False)
    weight_entity = Column(Float, default=0.35, nullable=False)
    weight_temporal = Column(Float, default=0.20, nullable=False)
    correlation_threshold = Column(Float, default=0.38, nullable=False)
    default_timezone = Column(String(64), default="Asia/Kolkata", nullable=False)
    local_auth_enabled = Column(Boolean, default=False, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class EntityResolutionCandidate(Base):
    """Proposed cross-source entity link requiring human verification before any merge."""

    __tablename__ = "entity_resolution_candidates"
    __table_args__ = (
        Index("ix_entity_candidates_inv_status", "investigation_id", "verification_status"),
    )

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    candidate_key = Column(String(255), nullable=False, index=True)
    entity_a_value = Column(String(255), nullable=False)
    entity_a_type = Column(String(64), nullable=False)
    entity_a_norm = Column(String(255), nullable=False)
    entity_b_value = Column(String(255), nullable=False)
    entity_b_type = Column(String(64), nullable=False)
    entity_b_norm = Column(String(255), nullable=False)
    source_records_json = Column(JSON, default=list, nullable=False)
    matching_attributes_json = Column(JSON, default=list, nullable=False)
    matching_methodology = Column(String(255), nullable=False)
    similarity_score = Column(Float, nullable=False, default=0.0)
    uncertainty = Column(String(64), nullable=False, default="MODERATE_UNCERTAINTY")
    verification_status = Column(String(32), nullable=False, default="PENDING", index=True)
    reviewer_notes = Column(Text, default="", nullable=False)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    investigation = relationship("Investigation", back_populates="entity_candidates")


class EvidenceProvenanceEvent(Base):
    """Application-level working history log for evidence items (not legal chain-of-custody)."""

    __tablename__ = "evidence_provenance_events"

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_id = Column(
        String(64), ForeignKey("evidence_files.id", ondelete="CASCADE"), nullable=True, index=True
    )
    owner_uid = Column(String(128), default="local-default", nullable=False)
    action_type = Column(String(64), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    integrity_status = Column(String(32), default="N/A", nullable=False)
    sha256_hash = Column(String(64), nullable=True)
    actor = Column(String(128), default="TraceMind System", nullable=False)
    details_json = Column(JSON, default=dict, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    investigation = relationship("Investigation", back_populates="provenance_events")


class FindingGroup(Base):
    """Reversible deduplication grouping of overlapping ECVE or Consistency findings."""

    __tablename__ = "finding_groups"

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    group_type = Column(String(32), nullable=False, default="ECVE_FINDING", index=True)
    title = Column(String(255), nullable=False)
    summary = Column(Text, nullable=False)
    primary_finding_id = Column(String(64), nullable=False)
    member_finding_ids_json = Column(JSON, default=list, nullable=False)
    supporting_evidence_ids_json = Column(JSON, default=list, nullable=False)
    supporting_records_json = Column(JSON, default=list, nullable=False)
    dedup_reason = Column(String(255), nullable=False)
    similarity_score = Column(Float, nullable=False, default=1.0)
    is_collapsed = Column(Boolean, default=True, nullable=False)
    review_status = Column(String(32), nullable=False, default="PENDING")
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    investigation = relationship("Investigation", back_populates="finding_groups")


class EvidenceGap(Base):
    """Detected missing evidence, incomplete sequence, or uncorroborated investigative reference."""

    __tablename__ = "evidence_gaps"
    __table_args__ = (
        Index("ix_evidence_gaps_inv_cat_status", "investigation_id", "gap_category", "resolution_status"),
    )

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    gap_fingerprint = Column(String(128), nullable=False, index=True)
    gap_category = Column(String(64), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    severity = Column(String(16), nullable=False, default="MEDIUM")
    expected_evidence_type = Column(String(128), nullable=False)
    related_entities_json = Column(JSON, default=list, nullable=False)
    related_record_ids_json = Column(JSON, default=list, nullable=False)
    supporting_sources_json = Column(JSON, default=list, nullable=False)
    detection_method = Column(String(255), nullable=False)
    confidence_indicator = Column(Float, nullable=False, default=0.75)
    uncertainty_note = Column(String(255), nullable=False)
    resolution_status = Column(String(32), nullable=False, default="NEW", index=True)
    reviewer_notes = Column(Text, default="", nullable=False)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    investigation = relationship("Investigation", back_populates="evidence_gaps")


class GapResolutionHistory(Base):
    """Audit trail of investigator status changes for an EvidenceGap."""

    __tablename__ = "gap_resolution_history"

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    gap_id = Column(String(64), nullable=False, index=True)
    gap_fingerprint = Column(String(128), nullable=False, index=True)
    previous_status = Column(String(32), nullable=False)
    new_status = Column(String(32), nullable=False)
    notes = Column(Text, default="", nullable=False)
    reviewer = Column(String(128), default="Lead Investigator", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    investigation = relationship("Investigation", back_populates="gap_histories")


class InvestigationNarrative(Base):
    """Evidence-linked structured investigative narrative with editable investigator summary."""

    __tablename__ = "investigation_narratives"

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    sections_json = Column(JSON, default=dict, nullable=False)
    facts_vs_correlations_json = Column(JSON, default=dict, nullable=False)
    edited_summary = Column(Text, default="", nullable=False)
    reviewer_notes = Column(Text, default="", nullable=False)
    generated_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    investigation = relationship("Investigation", back_populates="narrative_record")


class ReadinessAssessment(Base):
    @property
    def capped_by(self):
        if self.uncapped_level == self.readiness_level:
            return None
        factors = self.factors_json or {}
        if factors.get("incomplete_schema"):
            return "incomplete schema coverage"
        if not factors.get("evidence_files_count"):
            return "no evidence files"
        if factors.get("high_severity_open_gaps", 0) >= 2:
            return f"{factors['high_severity_open_gaps']} HIGH gaps"
        if factors.get("open_gaps_count", 0) >= 5:
            return f"{factors['open_gaps_count']} open gaps"
        return "score below 55" if self.readiness_score < 55 else "outstanding review requirements"

    @property
    def uncapped_level(self):
        index = (self.factors_json or {}).get("uncapped_level_index")
        return ("READY_FOR_REVIEW", "REVIEW_RECOMMENDED", "SIGNIFICANT_EVIDENCE_GAPS")[index] if index is not None else self.readiness_level

    __tablename__ = "readiness_assessments"

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    readiness_level = Column(String(64), nullable=False)
    readiness_label = Column(String(128), nullable=False)
    readiness_score = Column(Float, nullable=False, default=0.0)
    factors_json = Column(JSON, default=dict, nullable=False)
    explanation = Column(Text, nullable=False)
    computed_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    investigation = relationship("Investigation", back_populates="readiness_record")


class ArchiveStagingSession(Base):
    """Server-controlled staging session tracking direct/multipart archive uploads and TTL cleanup."""

    __tablename__ = "archive_staging_sessions"

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    owner_uid = Column(String(128), default="local-default", nullable=False, index=True)
    archive_filename = Column(String(255), nullable=False)
    expected_size = Column(Integer, nullable=False, default=0)
    archive_sha256 = Column(String(64), nullable=True)
    storage_backend = Column(String(32), nullable=False, default="local")
    storage_ref = Column(String(512), nullable=True)
    local_stage_dir = Column(String(512), nullable=True)
    status = Column(String(32), nullable=False, default="AUTHORIZED", index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
    cleaned_at = Column(DateTime(timezone=True), nullable=True)


class WorkspaceMember(Base):
    """Approved permanent investigator allowlist entries."""

    __tablename__ = "workspace_members"

    uid = Column(String(128), primary_key=True, index=True)
    email = Column(String(255), default="", nullable=False)
    display_name = Column(String(255), default="", nullable=False)
    member_role = Column(String(32), default="INVESTIGATOR", nullable=False)
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    approved_by = Column(String(128), default="system", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class GuestWorkspace(Base):
    """Tracks temporary guest workspace lifetimes, privacy acknowledgement, and expiration."""

    __tablename__ = "guest_workspaces"

    uid = Column(String(128), primary_key=True, index=True)
    status = Column(String(32), default="ACTIVE", nullable=False, index=True)
    privacy_acknowledged = Column(Boolean, default=False, nullable=False)
    privacy_acknowledged_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    last_activity_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    deleted_at = Column(DateTime(timezone=True), nullable=True)


class QuotaReservation(Base):
    """Atomic usage tracking and reservation ledger for ML analyses and PDF report exports."""

    __tablename__ = "quota_reservations"
    __table_args__ = (
        Index("ix_quota_res_owner_res_created", "owner_uid", "resource_type", "created_at"),
        Index("ix_quota_res_type_res_created", "account_type", "resource_type", "created_at"),
    )

    id = Column(String(64), primary_key=True, index=True)
    owner_uid = Column(String(128), nullable=False, index=True)
    account_type = Column(String(32), nullable=False, default="guest", index=True)
    resource_type = Column(String(32), nullable=False, index=True)
    status = Column(String(32), nullable=False, default="RESERVED", index=True)
    investigation_id = Column(String(64), nullable=True, index=True)
    job_id = Column(String(64), nullable=True, index=True)
    units = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class AnalysisJob(Base):
    """Persistent analysis queue and execution lifecycle state across workers and page refreshes."""

    __tablename__ = "analysis_jobs"
    __table_args__ = (
        Index("ix_analysis_jobs_inv_status", "investigation_id", "status"),
        Index("ix_analysis_jobs_owner_status", "owner_uid", "status"),
    )

    id = Column(String(64), primary_key=True, index=True)
    investigation_id = Column(
        String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    owner_uid = Column(String(128), nullable=False, index=True)
    account_type = Column(String(32), nullable=False, default="guest")
    status = Column(String(32), nullable=False, default="QUEUED", index=True)
    stage = Column(String(64), nullable=False, default="QUEUED")
    idempotency_key = Column(String(128), nullable=True, index=True)
    params_json = Column(JSON, default=dict, nullable=False)
    result_json = Column(JSON, nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    heartbeat_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class CleanupAuditLog(Base):
    """Audit trail of expired or user-deleted guest workspace cleanup runs."""

    __tablename__ = "cleanup_audit_logs"

    id = Column(String(64), primary_key=True, index=True)
    target_uid = Column(String(128), nullable=False, index=True)
    action = Column(String(64), nullable=False)
    dry_run = Column(Boolean, default=False, nullable=False)
    status = Column(String(32), nullable=False)
    items_removed_json = Column(JSON, default=dict, nullable=False)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class WorkspaceOperation(Base):
    """Cross-replica lease recording active uploads, imports, reports, or mutations for cleanup fencing."""

    __tablename__ = "workspace_operations"
    __table_args__ = (
        Index("ix_workspace_ops_owner_expires", "owner_uid", "expires_at"),
        Index("ix_workspace_ops_inv_expires", "investigation_id", "expires_at"),
    )

    id = Column(String(64), primary_key=True, index=True)
    owner_uid = Column(String(128), nullable=False, index=True)
    investigation_id = Column(String(64), nullable=True, index=True)
    op_type = Column(String(32), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)


class InteractiveCache(Base):
    """Workspace-owned cached results for interactive ML read endpoints (invalidated on data change)."""

    __tablename__ = "interactive_caches"
    __table_args__ = (
        Index("ix_interactive_cache_lookup", "owner_uid", "investigation_id", "cache_key", unique=True),
    )

    id = Column(String(64), primary_key=True, index=True)
    owner_uid = Column(String(128), nullable=False, index=True)
    investigation_id = Column(
        String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    cache_key = Column(String(128), nullable=False)
    data_version = Column(String(128), nullable=False)
    payload_json = Column(JSON, default=dict, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
class OcrWork(Base):
    """Durable, leased OCR work. Originals remain in evidence storage."""
    __tablename__ = "ocr_work"
    id = Column(String(64), primary_key=True)
    evidence_id = Column(String(64), ForeignKey("evidence_files.id", ondelete="CASCADE"), unique=True, nullable=False)
    investigation_id = Column(String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False)
    status = Column(String(24), default="PENDING", nullable=False, index=True)
    attempts = Column(Integer, default=0, nullable=False)
    lease_until = Column(DateTime(timezone=True), nullable=True)
    lease_token = Column(String(64), nullable=True)
    error = Column(Text, default="", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class OcrObservation(Base):
    __tablename__ = "ocr_observations"
    id = Column(String(64), primary_key=True)
    work_id = Column(String(64), ForeignKey("ocr_work.id", ondelete="CASCADE"), nullable=False, index=True)
    evidence_id = Column(String(64), ForeignKey("evidence_files.id", ondelete="CASCADE"), nullable=False, index=True)
    investigation_id = Column(String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False)
    record_id = Column(String(64), ForeignKey("evidence_records.id", ondelete="CASCADE"), nullable=False)
    original_text = Column(Text, nullable=False)
    normalized_value = Column(Text, nullable=False)
    observation_type = Column(String(32), default="DISPLAYED_TEXT", nullable=False)
    confidence = Column(Float, nullable=True)
    provenance = Column(JSON, default=dict, nullable=False)
    review_history = Column(JSON, default=list, nullable=False)
    corrected_text = Column(Text, nullable=True)


class IdentifierObservation(Base):
    __tablename__ = "identifier_observations"
    __table_args__ = (Index("ix_identifier_lookup", "owner_uid", "kind", "normalized"),)
    id = Column(String(64), primary_key=True)
    owner_uid = Column(String(128), nullable=False)
    investigation_id = Column(String(64), ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True)
    evidence_id = Column(String(64), ForeignKey("evidence_files.id", ondelete="CASCADE"), nullable=False, index=True)
    record_id = Column(String(64), ForeignKey("evidence_records.id", ondelete="CASCADE"), nullable=True)
    kind = Column(String(32), nullable=False)
    original = Column(String(255), nullable=False)
    normalized = Column(String(255), nullable=False)
    version = Column(String(32), default="identifiers-v1", nullable=False)
    active = Column(Boolean, default=True, nullable=False)
    suppressed = Column(Boolean, default=False, nullable=False)
    review_history = Column(JSON, default=list, nullable=False)


class HistoricalLink(Base):
    __tablename__ = "historical_links"
    id = Column(String(64), primary_key=True)
    owner_uid = Column(String(128), nullable=False, index=True)
    left_observation_id = Column(String(64), ForeignKey("identifier_observations.id", ondelete="CASCADE"), nullable=False)
    right_observation_id = Column(String(64), ForeignKey("identifier_observations.id", ondelete="CASCADE"), nullable=False)
    status = Column(String(24), default="PENDING", nullable=False)
    history = Column(JSON, default=list, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
class OcrCache(Base):
    __tablename__ = "ocr_cache"
    __table_args__ = (Index("ix_ocr_cache_owner_key", "owner_uid", "cache_key", unique=True),)
    id = Column(String(64), primary_key=True)
    owner_uid = Column(String(128), nullable=False, index=True)
    cache_key = Column(String(64), nullable=False)
    result = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
