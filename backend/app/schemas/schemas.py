"""Pydantic request and response schemas for TraceMind AI."""

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator


# --- User Profile & Workspace ---

class UserProfileResponse(BaseModel):
    uid: str
    email: str
    display_name: str
    photo_url: str
    workspace_name: str
    role: str
    account_type: str = "investigator"
    storage_mode: str
    theme_preference: str
    onboarding_completed: bool
    weight_semantic: float
    weight_entity: float
    weight_temporal: float
    correlation_threshold: float
    default_timezone: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class UserProfileUpdate(BaseModel):
    workspace_name: Optional[str] = Field(default=None, min_length=2, max_length=255)
    role: Optional[str] = Field(default=None, min_length=2, max_length=64)
    storage_mode: Optional[Literal["LOCAL", "CLOUD"]] = None
    theme_preference: Optional[Literal["dark", "light", "system"]] = None
    onboarding_completed: Optional[bool] = None
    weight_semantic: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    weight_entity: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    weight_temporal: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    correlation_threshold: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    default_timezone: Optional[str] = Field(default=None, max_length=64)


class ActivityEventResponse(BaseModel):
    id: str
    owner_uid: str
    investigation_id: Optional[str] = None
    event_type: str
    title: str
    target_id: Optional[str] = None
    actor_email: str
    created_at: datetime

    model_config = {"from_attributes": True}


class NotificationItemResponse(BaseModel):
    id: str
    owner_uid: str
    investigation_id: Optional[str] = None
    level: str
    title: str
    message: str
    is_read: bool
    created_at: datetime

    model_config = {"from_attributes": True}


# --- Investigations ---

class InvestigationCreate(BaseModel):
    id: Optional[str] = Field(default=None, max_length=64)
    title: str = Field(..., min_length=2, max_length=255)
    description: str = Field(default="", max_length=4000)
    notes: str = Field(default="", max_length=8000)

    @field_validator("id")
    @classmethod
    def validate_id(cls, v: Optional[str]) -> Optional[str]:
        if v is None or v.strip() == "":
            return None
        import re
        cleaned = re.sub(r"\s+", "-", v.strip())
        for ch in cleaned:
            if not (ch.isalnum() or ch in "-_"):
                raise ValueError("Investigation ID may only contain letters, digits, '-' and '_'")
        return cleaned


class InvestigationUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=2, max_length=255)
    description: Optional[str] = Field(default=None, max_length=4000)
    notes: Optional[str] = Field(default=None, max_length=8000)
    status: Optional[Literal["ACTIVE", "ARCHIVED"]] = None


class InvestigationResponse(BaseModel):
    id: str
    owner_uid: str
    title: str
    description: str
    notes: str
    status: str
    is_demo: bool
    last_analyzed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    evidence_count: int = 0
    record_count: int = 0
    finding_count: int = 0
    pending_review_count: int = 0

    model_config = {"from_attributes": True}


# --- Evidence ---

class EvidenceFileResponse(BaseModel):
    id: str
    owner_uid: str
    investigation_id: str
    original_filename: str
    file_format: str
    mime_type: str
    file_size: int
    sha256_hash: str
    storage_mode: str
    cloud_storage_path: Optional[str] = None
    is_archive_container: bool = False
    parent_archive_id: Optional[str] = None
    parent_archive_sha256: Optional[str] = None
    archive_relative_path: Optional[str] = None
    extracted_at: Optional[datetime] = None
    processing_status: str
    extraction_status: str
    metadata_json: Dict[str, Any] = Field(default_factory=dict)
    error_message: Optional[str] = None
    uploaded_at: datetime
    record_count: int = 0

    model_config = {"from_attributes": True}


class ArchiveEntryPreview(BaseModel):
    archive_path: str
    filename: str
    detected_format: Optional[str] = None
    compressed_size: int = 0
    file_size: int = 0
    sha256_hash: Optional[str] = None
    validation_status: Literal["VALID", "SKIPPED", "REJECTED", "DUPLICATE"]
    reason: str
    duplicate_evidence_id: Optional[str] = None
    duplicate_filename: Optional[str] = None


class ArchivePreviewResponse(BaseModel):
    preview_token: str
    investigation_id: str
    archive_filename: str
    archive_size: int
    archive_sha256: str
    archive_duplicate_evidence_id: Optional[str] = None
    detected_files: int
    supported_files: int
    unsupported_files: int
    rejected_files: int
    duplicate_files: int
    total_uncompressed_size: int
    has_encrypted_entries: bool = False
    can_import: bool
    rejection_reason: Optional[str] = None
    entries: List[ArchiveEntryPreview] = Field(default_factory=list)


class ArchiveImportRequest(BaseModel):
    investigation_id: str
    preview_token: str
    selected_paths: Optional[List[str]] = None
    storage_mode: Literal["LOCAL", "CLOUD"] = "LOCAL"


class ArchiveUploadSessionRequest(BaseModel):
    investigation_id: str
    filename: str = Field(..., min_length=1, max_length=255)
    file_size: int = Field(..., ge=1)
    content_type: str = Field(default="application/zip", max_length=128)


class ArchiveUploadSessionResponse(BaseModel):
    staging_id: str
    investigation_id: str
    upload_mode: Literal["direct_supabase", "multipart_fallback"]
    upload_url: Optional[str] = None
    archive_filename: str
    expires_at: datetime
    max_archive_compressed_bytes: int


class ArchivePreviewStagedRequest(BaseModel):
    investigation_id: str
    staging_id: str


class ArchiveCleanupResponse(BaseModel):
    checked: int
    cleaned: int
    errors: int


class ArchiveImportFailureItem(BaseModel):
    archive_path: str
    filename: str
    reason: str


class ArchiveImportResponse(BaseModel):
    investigation_id: str
    archive_evidence: EvidenceFileResponse
    extracted_evidence: List[EvidenceFileResponse] = Field(default_factory=list)
    imported_count: int
    skipped_count: int
    failed_count: int
    duplicate_count: int
    rejected_count: int
    failed_items: List[ArchiveImportFailureItem] = Field(default_factory=list)
    retryable: bool = False


class EvidenceRecordResponse(BaseModel):
    id: str
    investigation_id: str
    evidence_id: str
    source_filename: str
    record_index: int
    page_or_row: str
    timestamp_raw: Optional[str] = None
    timestamp_normalized: Optional[datetime] = None
    timezone_detected: Optional[str] = None
    content: str
    structured_json: Dict[str, Any] = Field(default_factory=dict)
    entities_json: List[Dict[str, Any]] = Field(default_factory=list)

    model_config = {"from_attributes": True}


class EvidencePreviewResponse(BaseModel):
    evidence: EvidenceFileResponse
    extracted_text: str
    records: List[EvidenceRecordResponse]


class IntegrityCheckResponse(BaseModel):
    evidence_id: str
    original_filename: str
    stored_sha256: str
    original_copy_sha256: Optional[str] = None
    working_copy_sha256: Optional[str] = None
    original_exists: bool
    working_exists: bool
    integrity_verified: bool
    checked_at: datetime
    disclaimer: str


# --- Analysis & Graph ---

class AnalysisRunRequest(BaseModel):
    weight_semantic: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    weight_entity: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    weight_temporal: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    correlation_threshold: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    idempotency_key: Optional[str] = Field(default=None, max_length=128)


class AnalysisJobResponse(BaseModel):
    job_id: str
    investigation_id: str
    owner_uid: str
    account_type: str
    status: str
    stage: str
    queue_position: Optional[int] = None
    elapsed_seconds: float = 0.0
    queue_wait_seconds: float = 0.0
    result: Optional[Dict[str, Any]] = None
    error_message: Optional[str] = None
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None


class GuestControlsStatus(BaseModel):
    guest_mode_enabled: bool
    guest_ml_enabled: bool
    guest_uploads_enabled: bool
    guest_reports_enabled: bool


class UsageSummaryResponse(BaseModel):
    uid: str
    account_type: str
    is_anonymous: bool
    investigations_used: int
    investigations_limit: Optional[int] = None
    files_per_investigation_limit: int
    max_file_size_mb: int
    storage_used_bytes: int
    storage_limit_bytes: Optional[int] = None
    storage_limit_mb: Optional[int] = None
    analyses_hour_used: int
    analyses_hour_limit: int
    analyses_day_used: int
    analyses_day_limit: int
    reports_hour_used: int
    reports_hour_limit: int
    max_records_per_analysis: Optional[int] = None
    max_archive_extracted_size_mb: int
    max_archive_files: int
    workspace_expires_at: Optional[datetime] = None
    remaining_seconds: Optional[int] = None
    next_analysis_reset_at: Optional[datetime] = None
    next_report_reset_at: Optional[datetime] = None
    privacy_acknowledged: bool = False
    guest_controls: GuestControlsStatus


class AuthSessionResponse(BaseModel):
    uid: str
    email: str
    name: str
    account_type: str
    is_anonymous: bool
    workspace_expires_at: Optional[datetime] = None
    privacy_acknowledged: bool
    profile: UserProfileResponse
    usage: UsageSummaryResponse


class AnalysisRunSummary(BaseModel):
    investigation_id: str
    evidence_files_processed: int
    records_analyzed: int
    entities_extracted: int
    timeline_events_created: int
    consistency_findings_created: int
    ecve_findings_created: int
    ipdr_leads_created: int = 0
    entity_candidates_created: int = 0
    finding_groups_created: int = 0
    evidence_gaps_detected: int = 0
    readiness_label: str = "Review recommended"
    embedding_backend: str
    nlp_backend: str
    weights_used: Dict[str, float]
    ran_at: datetime


class GraphNode(BaseModel):
    id: str
    category: str
    label: str
    data: Dict[str, Any] = Field(default_factory=dict)


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    category: str
    label: str
    data: Dict[str, Any] = Field(default_factory=dict)


class GraphResponse(BaseModel):
    investigation_id: str
    nodes: List[GraphNode]
    edges: List[GraphEdge]
    clusters: List[Dict[str, Any]] = Field(default_factory=list)
    stats: Dict[str, Any] = Field(default_factory=dict)
    synthetic_notice: str = (
        "Investigative visualization of extracted entities, correlations, and flagged gaps; "
        "not a legal conclusion."
    )


class SearchResultItem(BaseModel):
    record_id: str
    evidence_id: str
    source_filename: str
    page_or_row: str
    timestamp_raw: Optional[str] = None
    content: str
    similarity_score: float
    match_reason: str
    entities: List[Dict[str, Any]] = Field(default_factory=list)


class SearchResponse(BaseModel):
    investigation_id: str
    query: str
    search_mode: str
    results: List[SearchResultItem]


class GlobalSearchHit(BaseModel):
    category: Literal["INVESTIGATION", "EVIDENCE", "ENTITY", "FINDING", "TIMELINE_EVENT"]
    id: str
    investigation_id: str
    title: str
    subtitle: str
    route: str


class GlobalSearchResponse(BaseModel):
    query: str
    hits: List[GlobalSearchHit]


# --- Timeline ---

class TimelineEventResponse(BaseModel):
    correction_s: Optional[float] = None
    skew_finding_id: Optional[str] = None
    id: str
    investigation_id: str
    evidence_id: str
    record_id: str
    source_filename: str
    source_location: str
    description: str
    event_category: str
    original_timestamp: Optional[str] = None
    normalized_timestamp: Optional[datetime] = None
    timezone_info: str
    timestamp_status: str
    discrepancy_note: Optional[str] = None
    uncertainty_note: str
    confidence_indicator: float
    review_status: str

    model_config = {"from_attributes": True}


class TimelineResponse(BaseModel):
    corrected_count: int = 0
    investigation_id: str
    total_events: int
    valid_count: int
    missing_timestamp_count: int
    discrepancy_count: int
    events: List[TimelineEventResponse]
    insights: Dict[str, Any] = Field(default_factory=dict)


# --- Consistency (EvidenceX) ---

class ConsistencyFindingResponse(BaseModel):
    resolution_status: Optional[str] = None
    skew_finding_id: Optional[str] = None
    id: str
    investigation_id: str
    inconsistency_type: str
    title: str
    explanation: str
    severity: str
    uncertainty_indicator: str
    record_a_id: str
    record_a_evidence_id: str
    record_a_source: str
    record_a_location: str
    record_a_summary: str
    record_b_id: Optional[str] = None
    record_b_evidence_id: Optional[str] = None
    record_b_source: Optional[str] = None
    record_b_location: Optional[str] = None
    record_b_summary: Optional[str] = None
    matching_methodology: str
    review_status: str
    reviewer_notes: str
    created_at: datetime

    model_config = {"from_attributes": True}


class ConsistencyResponse(BaseModel):
    investigation_id: str
    total_findings: int
    by_type: Dict[str, int]
    findings: List[ConsistencyFindingResponse]


# --- Verification (ECVE) ---

class ECVEFindingResponse(BaseModel):
    id: str
    investigation_id: str
    ecve_level: str
    title: str
    extracted_information: str
    evidence_ids_json: List[str]
    source_filename: str
    source_record_id: str
    page_or_timestamp: str
    matching_methodology: str
    supporting_records_json: List[Dict[str, Any]]
    algorithmic_score: Optional[float] = None
    score_breakdown_json: Dict[str, Any] = Field(default_factory=dict)
    uncertainty_indicator: str
    review_status: str
    reviewer_notes: str
    reviewed_at: Optional[datetime] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class ReviewActionRequest(BaseModel):
    review_status: Literal["ACCEPTED", "REJECTED", "INCONCLUSIVE", "PENDING"]
    reviewer_notes: str = Field(default="", max_length=4000)
    reviewer: str = Field(default="Lead Investigator", max_length=128)
    target_type: Literal["ECVE_FINDING", "CONSISTENCY_FINDING", "TIMELINE_EVENT"] = "ECVE_FINDING"


class AuditLogResponse(BaseModel):
    id: str
    investigation_id: str
    target_type: str
    target_id: str
    previous_status: str
    new_status: str
    notes: str
    reviewer: str
    created_at: datetime

    model_config = {"from_attributes": True}


class VerificationOverviewResponse(BaseModel):
    investigation_id: str
    observed_facts: List[ECVEFindingResponse]
    correlated_findings: List[ECVEFindingResponse]
    investigative_hypotheses: List[ECVEFindingResponse]
    audit_logs: List[AuditLogResponse]


# --- Dashboard & Settings ---

class DashboardMetricsResponse(BaseModel):
    total_investigations: int
    uploaded_evidence_files: int
    processed_evidence_records: int
    potentially_correlated_records: int
    timeline_events: int
    inconsistencies_requiring_review: int
    verified_findings: int
    pending_reviews: int
    recent_investigations: List[InvestigationResponse]
    recent_evidence: List[EvidenceFileResponse]
    findings_requiring_attention: List[ECVEFindingResponse]
    activity_timeline: List[Dict[str, Any]]
    finding_distribution: List[Dict[str, Any]]
    review_status_breakdown: List[Dict[str, Any]]
    recent_activity: List[ActivityEventResponse]


class AnalysisConfigResponse(BaseModel):
    weight_semantic: float
    weight_entity: float
    weight_temporal: float
    correlation_threshold: float
    default_timezone: str
    local_auth_enabled: bool

    model_config = {"from_attributes": True}


class AnalysisConfigUpdate(BaseModel):
    weight_semantic: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    weight_entity: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    weight_temporal: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    correlation_threshold: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    default_timezone: Optional[str] = Field(default=None, max_length=64)
    local_auth_enabled: Optional[bool] = None


# --- Entity Resolution ---

class EntityResolutionCandidateResponse(BaseModel):
    id: str
    investigation_id: str
    candidate_key: str
    entity_a_value: str
    entity_a_type: str
    entity_a_norm: str
    entity_b_value: str
    entity_b_type: str
    entity_b_norm: str
    source_records_json: List[Dict[str, Any]]
    matching_attributes_json: List[str]
    matching_methodology: str
    similarity_score: float
    uncertainty: str
    verification_status: str
    reviewer_notes: str
    reviewed_at: Optional[datetime] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class EntityResolutionReviewRequest(BaseModel):
    verification_status: Literal["CONFIRMED", "REJECTED", "PENDING"]
    reviewer_notes: str = Field(default="", max_length=4000)
    reviewer: str = Field(default="Lead Investigator", max_length=128)


# --- Evidence Provenance & History ---

class EvidenceProvenanceEventResponse(BaseModel):
    id: str
    investigation_id: str
    evidence_id: Optional[str] = None
    action_type: str
    title: str
    integrity_status: str
    sha256_hash: Optional[str] = None
    actor: str
    details_json: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

    model_config = {"from_attributes": True}


class ProvenanceOverviewResponse(BaseModel):
    investigation_id: str
    disclaimer: str
    events: List[EvidenceProvenanceEventResponse]
    integrity_summary: List[Dict[str, Any]] = Field(default_factory=list)


# --- Finding Deduplication Groups ---

class FindingGroupResponse(BaseModel):
    id: str
    investigation_id: str
    group_type: str
    title: str
    summary: str
    primary_finding_id: str
    member_finding_ids_json: List[str]
    supporting_evidence_ids_json: List[str]
    supporting_records_json: List[Dict[str, Any]]
    dedup_reason: str
    similarity_score: float
    is_collapsed: bool
    review_status: str
    created_at: datetime

    model_config = {"from_attributes": True}


# --- Evidence Gap Detection ---

class EvidenceGapResponse(BaseModel):
    id: str
    investigation_id: str
    gap_fingerprint: str
    gap_category: str
    title: str
    description: str
    severity: str
    expected_evidence_type: str
    related_entities_json: List[Dict[str, Any]]
    related_record_ids_json: List[str]
    supporting_sources_json: List[Dict[str, Any]]
    detection_method: str
    confidence_indicator: float
    uncertainty_note: str
    resolution_status: str
    reviewer_notes: str
    reviewed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class GapResolutionHistoryResponse(BaseModel):
    id: str
    investigation_id: str
    gap_id: str
    gap_fingerprint: str
    previous_status: str
    new_status: str
    notes: str
    reviewer: str
    created_at: datetime

    model_config = {"from_attributes": True}


class EvidenceGapReviewRequest(BaseModel):
    resolution_status: Literal["NEW", "UNDER_REVIEW", "EXPLAINED", "RESOLVED", "INCONCLUSIVE"]
    reviewer_notes: str = Field(default="", max_length=4000)
    reviewer: str = Field(default="Lead Investigator", max_length=128)


class EvidenceGapOverviewResponse(BaseModel):
    investigation_id: str
    total_gaps: int
    by_category: Dict[str, int]
    by_status: Dict[str, int]
    gaps: List[EvidenceGapResponse]
    history: List[GapResolutionHistoryResponse]


# --- Narrative Builder ---

class InvestigationNarrativeResponse(BaseModel):
    id: str
    investigation_id: str
    sections_json: Dict[str, Any]
    facts_vs_correlations_json: Dict[str, Any]
    edited_summary: str
    reviewer_notes: str
    generated_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class NarrativeUpdateRequest(BaseModel):
    edited_summary: Optional[str] = Field(default=None, max_length=32000)
    reviewer_notes: Optional[str] = Field(default=None, max_length=8000)


# --- Natural Language Search ---

class NLSearchResponse(BaseModel):
    investigation_id: str
    natural_query: str
    interpreted_intent: str
    applied_filters: Dict[str, Any]
    results: List[Dict[str, Any]]


# --- Investigation Readiness ---

class ReadinessAssessmentResponse(BaseModel):
    capped_by: Optional[str] = None
    uncapped_level: Optional[str] = None
    id: str
    investigation_id: str
    readiness_level: str
    readiness_label: str
    readiness_score: float
    factors_json: Dict[str, Any]
    explanation: str
    computed_at: datetime

    model_config = {"from_attributes": True}
