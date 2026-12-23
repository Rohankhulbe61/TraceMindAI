export interface UserProfile {
  uid: string;
  email: string;
  display_name: string;
  photo_url: string;
  workspace_name: string;
  role: string;
  account_type?: 'guest' | 'investigator';
  storage_mode: 'LOCAL' | 'CLOUD';
  theme_preference: 'dark' | 'light' | 'system';
  onboarding_completed: boolean;
  weight_semantic: number;
  weight_entity: number;
  weight_temporal: number;
  correlation_threshold: number;
  default_timezone: string;
  created_at: string;
  updated_at: string;
}

export interface ActivityEvent {
  id: string;
  owner_uid: string;
  investigation_id: string | null;
  event_type: string;
  title: string;
  target_id: string | null;
  actor_email: string;
  created_at: string;
}

export interface NotificationItem {
  id: string;
  owner_uid: string;
  investigation_id: string | null;
  level: 'info' | 'success' | 'warning' | 'error';
  title: string;
  message: string;
  is_read: boolean;
  created_at: string;
}

export interface GlobalSearchHit {
  category: 'INVESTIGATION' | 'EVIDENCE' | 'ENTITY' | 'FINDING' | 'TIMELINE_EVENT';
  id: string;
  investigation_id: string;
  title: string;
  subtitle: string;
  route: string;
}

export interface GlobalSearchResponse {
  query: string;
  hits: GlobalSearchHit[];
}

export interface Investigation {
  id: string;
  owner_uid: string;
  title: string;
  description: string;
  notes: string;
  status: 'ACTIVE' | 'ARCHIVED';
  is_demo: boolean;
  last_analyzed_at: string | null;
  created_at: string;
  updated_at: string;
  evidence_count: number;
  record_count: number;
  finding_count: number;
  pending_review_count: number;
}

export interface EvidenceFile {
  id: string;
  owner_uid: string;
  investigation_id: string;
  original_filename: string;
  file_format: 'PDF' | 'EML' | 'TXT' | 'CSV' | 'DOCX' | 'ZIP';
  mime_type: string;
  file_size: number;
  sha256_hash: string;
  storage_mode: 'LOCAL' | 'CLOUD';
  cloud_storage_path?: string | null;
  is_archive_container?: boolean;
  parent_archive_id?: string | null;
  parent_archive_sha256?: string | null;
  archive_relative_path?: string | null;
  extracted_at?: string | null;
  processing_status: string;
  extraction_status: string;
  metadata_json: Record<string, unknown>;
  error_message: string | null;
  uploaded_at: string;
  record_count: number;
}

export interface ArchiveEntryPreview {
  archive_path: string;
  filename: string;
  detected_format: string | null;
  compressed_size: number;
  file_size: number;
  sha256_hash: string | null;
  validation_status: 'VALID' | 'SKIPPED' | 'REJECTED' | 'DUPLICATE';
  reason: string;
  duplicate_evidence_id?: string | null;
  duplicate_filename?: string | null;
}

export interface ArchivePreviewResponse {
  preview_token: string;
  investigation_id: string;
  archive_filename: string;
  archive_size: number;
  archive_sha256: string;
  archive_duplicate_evidence_id?: string | null;
  detected_files: number;
  supported_files: number;
  unsupported_files: number;
  rejected_files: number;
  duplicate_files: number;
  total_uncompressed_size: number;
  has_encrypted_entries: boolean;
  can_import: boolean;
  rejection_reason?: string | null;
  entries: ArchiveEntryPreview[];
}

export interface ArchiveUploadSessionResponse {
  staging_id: string;
  investigation_id: string;
  upload_mode: 'direct_supabase' | 'multipart_fallback';
  upload_url?: string | null;
  archive_filename: string;
  expires_at: string;
  max_archive_compressed_bytes: number;
}

export interface ArchiveImportFailureItem {
  archive_path: string;
  filename: string;
  reason: string;
}

export interface ArchiveImportResponse {
  investigation_id: string;
  archive_evidence: EvidenceFile;
  extracted_evidence: EvidenceFile[];
  imported_count: number;
  skipped_count: number;
  failed_count: number;
  duplicate_count: number;
  rejected_count: number;
  failed_items: ArchiveImportFailureItem[];
  retryable: boolean;
}

export interface EvidenceRecord {
  id: string;
  investigation_id: string;
  evidence_id: string;
  source_filename: string;
  record_index: number;
  page_or_row: string;
  timestamp_raw: string | null;
  timestamp_normalized: string | null;
  timezone_detected: string | null;
  content: string;
  structured_json: Record<string, unknown>;
  entities_json: Array<{
    entity_type: string;
    value: string;
    normalized_value: string;
    page_or_row: string;
    extraction_method: string;
  }>;
}

export interface EvidencePreview {
  evidence: EvidenceFile;
  extracted_text: string;
  records: EvidenceRecord[];
}

export interface IntegrityCheck {
  evidence_id: string;
  original_filename: string;
  stored_sha256: string;
  original_copy_sha256: string | null;
  working_copy_sha256: string | null;
  original_exists: boolean;
  working_exists: boolean;
  integrity_verified: boolean;
  checked_at: string;
  disclaimer: string;
}

export interface SupportingRecord {
  record_id: string;
  evidence_id: string;
  source_filename: string;
  location: string;
  timestamp?: string | null;
  excerpt: string;
}

export interface ECVEFinding {
  id: string;
  investigation_id: string;
  ecve_level: 'OBSERVED_FACT' | 'CORRELATED_FINDING' | 'INVESTIGATIVE_HYPOTHESIS';
  title: string;
  extracted_information: string;
  evidence_ids_json: string[];
  source_filename: string;
  source_record_id: string;
  page_or_timestamp: string;
  matching_methodology: string;
  supporting_records_json: SupportingRecord[];
  algorithmic_score: number | null;
  score_breakdown_json: Record<string, unknown>;
  uncertainty_indicator: string;
  review_status: 'PENDING' | 'ACCEPTED' | 'REJECTED' | 'INCONCLUSIVE';
  reviewer_notes: string;
  reviewed_at: string | null;
  created_at: string;
}

export interface TimelineEvent {
  correction_s?: number;
  skew_finding_id?: string;
  id: string;
  investigation_id: string;
  evidence_id: string;
  record_id: string;
  source_filename: string;
  source_location: string;
  description: string;
  event_category: string;
  original_timestamp: string | null;
  normalized_timestamp: string | null;
  timezone_info: string;
  timestamp_status: 'VALID' | 'CORRECTED' | 'MISSING_TIMESTAMP' | 'DISCREPANCY_FLAGGED';
  discrepancy_note: string | null;
  uncertainty_note: string;
  confidence_indicator: number;
  review_status: string;
}

export interface TimelineResponse {
  investigation_id: string;
  total_events: number;
  valid_count: number;
  corrected_count?: number;
  missing_timestamp_count: number;
  discrepancy_count: number;
  events: TimelineEvent[];
  insights?: {
    cluster_window_minutes: number;
    clusters: Array<{
      cluster_id: string;
      start_time: string;
      end_time: string;
      event_count: number;
      categories: string[];
      sources: string[];
      event_ids: string[];
    }>;
    timezone_counts: Record<string, number>;
    timezone_samples: Array<{
      timezone: string;
      source_filename: string;
      original_timestamp: string | null;
      normalized_utc: string;
    }>;
    missing_timestamp_groups: Array<{
      source_filename: string;
      count: number;
      events: Array<{
        event_id: string;
        location: string;
        category: string;
        description: string;
      }>;
    }>;
    sequence_completeness: {
      present_stages: string[];
      missing_stages: string[];
      completeness_ratio: number;
      stage_coverage_ratio?: number;
      timestamp_completeness_ratio?: number;
      total_events?: number;
      dated_events?: number;
      missing_timestamp_count?: number;
      discrepancy_count?: number;
      formula?: string;
    };
  };
}

export interface ConsistencyFinding {
  resolution_status?: string;
  skew_finding_id?: string;
  id: string;
  investigation_id: string;
  inconsistency_type:
    | 'TIMESTAMP_MISMATCH'
    | 'TRANSACTION_MISMATCH'
    | 'ENTITY_MISMATCH'
    | 'METADATA_DISCREPANCY'
    | 'MISSING_INFORMATION'
    | 'CONFLICTING_STATEMENTS';
  title: string;
  explanation: string;
  severity: 'HIGH' | 'MEDIUM' | 'LOW';
  uncertainty_indicator: string;
  record_a_id: string;
  record_a_evidence_id: string;
  record_a_source: string;
  record_a_location: string;
  record_a_summary: string;
  record_b_id: string | null;
  record_b_evidence_id: string | null;
  record_b_source: string | null;
  record_b_location: string | null;
  record_b_summary: string | null;
  matching_methodology: string;
  review_status: 'PENDING' | 'ACCEPTED' | 'REJECTED' | 'INCONCLUSIVE';
  reviewer_notes: string;
  created_at: string;
}

export interface ConsistencyResponse {
  investigation_id: string;
  total_findings: number;
  by_type: Record<string, number>;
  findings: ConsistencyFinding[];
}

export interface GraphNodeData {
  id: string;
  category: string;
  label: string;
  data: Record<string, unknown>;
}

export interface IpdrLead {
  dest_ip?: string | null;
  id: string; rank: number; score: number; kind: string; msisdn: string; title: string;
  what_happened: string; compared_with: string; why_it_matters: string;
  innocent_explanation: string; ipdr_limit: string; next_record: string;
  source_rows: number[]; source_row_count: number; ranking_reason: string;
}

export interface IpdrAnalysis {
  kind: 'ipdr'; quality: Record<string, unknown>;
  totals: { sessions: number; subscribers: number; uplink_bytes: number; downlink_bytes: number };
  overview: Record<string, Array<{ value: string; sessions: number; uplink_bytes: number; downlink_bytes: number }>>;
  leads: IpdrLead[]; method: string; source_files: Array<{ id: string; filename: string }>;
  attribution_summary?: { ambiguous_interval_events: number; examples: Array<{
    public_ip: string; public_port: string; protocol: string; at_ist: string;
    subscribers: string[]; source_rows: number[] }> };
  gaps?: Array<{ lead_id: string; reason: string; request: string }>;
}

export interface IpdrProfile {
  msisdn: string; sessions: number; uplink_bytes: number; downlink_bytes: number;
  median_session_upload_bytes: number; median_session_downlink_bytes: number;
  median_session_duration_sec: number; median_daily_upload_bytes: number;
  distinct_destinations: number; distinct_cells: number; distinct_handsets: number;
  active_hours: number[]; destinations: Array<{ value: string; sessions: number }>;
  cells: Array<{ value: string; sessions: number }>;
  handsets: Array<{ value: string; sessions: number }>;
}

export interface IpdrGraph {
  msisdn: string; shown: number; total: number;
  edges: Array<{ kind: string; value: string; sessions: number; uplink_bytes: number;
    downlink_bytes: number; first_seen_ist: string; last_seen_ist: string; source_rows: number[] }>;
}

export interface GraphEdgeData {
  id: string;
  source: string;
  target: string;
  category: string;
  label: string;
  data: {
    finding_id?: string;
    event_ids?: string[];
    stage?: number;
    timestamp?: string;
    candidate_id?: string;
    gap_id?: string;
    relationship_type?: string;
    matching_method?: string;
    supporting_evidence?: SupportingRecord[];
    similarity_score?: number | null;
    score_breakdown?: Record<string, unknown>;
    review_status?: string;
    uncertainty?: string;
    match_count?: number;
    directional?: boolean;
    priority?: 'high' | 'medium' | 'low';
    is_placeholder_edge?: boolean;
  };
}

export interface GraphClusterInfo {
  id: string;
  category: string;
  label: string;
  count: number;
  layer: number;
}

export interface GraphResponse {
  investigation_id: string;
  nodes: GraphNodeData[];
  edges: GraphEdgeData[];
  clusters?: GraphClusterInfo[];
  stats?: {
    total_nodes: number;
    entity_counts_distinct?: Record<string, number>;
    total_edges: number;
    core_nodes: number;
    gap_nodes: number;
    evidence_files: number;
  };
  synthetic_notice?: string;
}

export interface SearchResultItem {
  record_id: string;
  evidence_id: string;
  source_filename: string;
  page_or_row: string;
  timestamp_raw: string | null;
  content: string;
  similarity_score: number;
  match_reason: string;
  entities: Array<{ entity_type: string; value: string }>;
}

export interface AnalysisRunSummary {
  investigation_id: string;
  evidence_files_processed: number;
  records_analyzed: number;
  entities_extracted: number;
  timeline_events_created: number;
  consistency_findings_created: number;
  ecve_findings_created: number;
  ipdr_leads_created?: number;
  entity_candidates_created?: number;
  finding_groups_created?: number;
  evidence_gaps_detected?: number;
  readiness_label?: string;
  embedding_backend: string;
  nlp_backend: string;
  weights_used: Record<string, number>;
  ran_at: string;
}

export interface AuditLog {
  id: string;
  investigation_id: string;
  target_type: string;
  target_id: string;
  previous_status: string;
  new_status: string;
  notes: string;
  reviewer: string;
  created_at: string;
}

export interface VerificationOverview {
  investigation_id: string;
  observed_facts: ECVEFinding[];
  correlated_findings: ECVEFinding[];
  investigative_hypotheses: ECVEFinding[];
  audit_logs: AuditLog[];
}

export interface DashboardMetrics {
  total_investigations: number;
  uploaded_evidence_files: number;
  processed_evidence_records: number;
  potentially_correlated_records: number;
  timeline_events: number;
  inconsistencies_requiring_review: number;
  verified_findings: number;
  pending_reviews: number;
  recent_investigations: Investigation[];
  recent_evidence: EvidenceFile[];
  findings_requiring_attention: ECVEFinding[];
  activity_timeline: Array<{
    name: string;
    title: string;
    evidence_files: number;
    timeline_events: number;
    inconsistencies: number;
  }>;
  finding_distribution: Array<{ name: string; value: number }>;
  review_status_breakdown: Array<{ name: string; value: number }>;
  recent_activity: ActivityEvent[];
}

export interface AnalysisConfig {
  weight_semantic: number;
  weight_entity: number;
  weight_temporal: number;
  correlation_threshold: number;
  default_timezone: string;
  local_auth_enabled: boolean;
}

// --- Advanced Intelligence Types ---

export interface EntityResolutionCandidate {
  id: string;
  investigation_id: string;
  candidate_key: string;
  entity_a_value: string;
  entity_a_type: string;
  entity_a_norm: string;
  entity_b_value: string;
  entity_b_type: string;
  entity_b_norm: string;
  source_records_json: SupportingRecord[];
  matching_attributes_json: string[];
  matching_methodology: string;
  similarity_score: number;
  uncertainty: string;
  verification_status: 'PENDING' | 'CONFIRMED' | 'REJECTED';
  reviewer_notes: string;
  reviewed_at: string | null;
  created_at: string;
}

export interface EvidenceProvenanceEvent {
  id: string;
  investigation_id: string;
  evidence_id: string | null;
  action_type: string;
  title: string;
  integrity_status: string;
  sha256_hash: string | null;
  actor: string;
  details_json: Record<string, unknown>;
  created_at: string;
}

export interface ProvenanceOverview {
  investigation_id: string;
  disclaimer: string;
  events: EvidenceProvenanceEvent[];
  integrity_summary: IntegrityCheck[];
}

export interface FindingGroup {
  id: string;
  investigation_id: string;
  group_type: 'ECVE_FINDING' | 'CONSISTENCY_FINDING';
  title: string;
  summary: string;
  primary_finding_id: string;
  member_finding_ids_json: string[];
  supporting_evidence_ids_json: string[];
  supporting_records_json: SupportingRecord[];
  dedup_reason: string;
  similarity_score: number;
  is_collapsed: boolean;
  review_status: string;
  created_at: string;
}

export interface EvidenceGap {
  id: string;
  investigation_id: string;
  gap_fingerprint: string;
  gap_category: string;
  title: string;
  description: string;
  severity: 'HIGH' | 'MEDIUM' | 'LOW';
  expected_evidence_type: string;
  related_entities_json: Array<{ type: string; value: string }>;
  related_record_ids_json: string[];
  supporting_sources_json: SupportingRecord[];
  detection_method: string;
  confidence_indicator: number;
  uncertainty_note: string;
  resolution_status: 'NEW' | 'UNDER_REVIEW' | 'EXPLAINED' | 'RESOLVED' | 'INCONCLUSIVE';
  reviewer_notes: string;
  reviewed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface GapResolutionHistory {
  id: string;
  investigation_id: string;
  gap_id: string;
  gap_fingerprint: string;
  previous_status: string;
  new_status: string;
  notes: string;
  reviewer: string;
  created_at: string;
}

export interface EvidenceGapOverview {
  investigation_id: string;
  total_gaps: number;
  by_category: Record<string, number>;
  by_status: Record<string, number>;
  gaps: EvidenceGap[];
  history: GapResolutionHistory[];
}

export interface InvestigationNarrative {
  id: string;
  investigation_id: string;
  sections_json: {
    event_totals?: Record<string, number>;
    stages?: string[];
    key_cited_records?: Array<{ event_id: string; excerpt: string }>;
    communications?: Array<Record<string, string>>;
    entities?: Array<{ entity_type: string; value: string; occurrences: number; evidence_ids: string[] }>;
    system_activities?: Array<Record<string, string>>;
    transactions?: Array<Record<string, string>>;
    chronological_relationships?: Array<Record<string, string>>;
    inconsistencies?: Array<Record<string, string>>;
    missing_information?: Array<Record<string, string>>;
    unresolved_questions?: Array<{ type: string; id: string; question: string }>;
  };
  facts_vs_correlations_json: {
    observed_facts?: Array<Record<string, unknown>>;
    algorithmic_correlations?: Array<Record<string, unknown>>;
    investigative_hypotheses?: Array<Record<string, unknown>>;
    unresolved_gaps?: Array<Record<string, unknown>>;
  };
  edited_summary: string;
  reviewer_notes: string;
  generated_at: string;
  updated_at: string;
}

export interface NLSearchHit {
  result_type: 'EVIDENCE_GAP' | 'CONSISTENCY_FINDING' | 'ENTITY_CANDIDATE' | 'EVIDENCE_RECORD' | 'TIMELINE_EVENT';
  id: string;
  title: string;
  excerpt: string;
  source_filename: string;
  location: string;
  timestamp: string | null;
  evidence_id: string;
  record_id: string;
  relevance_score: number;
  match_reason: string;
}

export interface NLSearchResponse {
  investigation_id: string;
  natural_query: string;
  interpreted_intent: string;
  applied_filters: Record<string, unknown>;
  results: NLSearchHit[];
}

export interface ReadinessAssessment {
  capped_by?: string;
  uncapped_level?: string;
  id: string;
  investigation_id: string;
  readiness_level: 'READY_FOR_REVIEW' | 'REVIEW_RECOMMENDED' | 'SIGNIFICANT_EVIDENCE_GAPS';
  readiness_label: string;
  readiness_score: number;
  factors_json: Record<string, number>;
  explanation: string;
  computed_at: string;
}

export interface GuestControlsStatus {
  guest_mode_enabled: boolean;
  guest_ml_enabled: boolean;
  guest_uploads_enabled: boolean;
  guest_reports_enabled: boolean;
}

export interface UsageSummary {
  uid: string;
  account_type: 'guest' | 'investigator' | string;
  is_anonymous: boolean;
  investigations_used: number;
  investigations_limit: number | null;
  files_per_investigation_limit: number;
  max_file_size_mb: number;
  storage_used_bytes: number;
  storage_limit_bytes: number | null;
  storage_limit_mb: number | null;
  analyses_hour_used: number;
  analyses_hour_limit: number;
  analyses_day_used: number;
  analyses_day_limit: number;
  reports_hour_used: number;
  reports_hour_limit: number;
  max_records_per_analysis: number | null;
  max_archive_extracted_size_mb: number;
  max_archive_files: number;
  workspace_expires_at: string | null;
  remaining_seconds: number | null;
  next_analysis_reset_at: string | null;
  next_report_reset_at: string | null;
  privacy_acknowledged: boolean;
  guest_controls: GuestControlsStatus;
}

export interface AuthSession {
  uid: string;
  email: string;
  name: string;
  account_type: 'guest' | 'investigator';
  is_anonymous: boolean;
  workspace_expires_at: string | null;
  privacy_acknowledged: boolean;
  profile: UserProfile;
  usage: UsageSummary;
}

export interface AnalysisJob {
  job_id: string;
  investigation_id: string;
  owner_uid: string;
  account_type: string;
  status: 'QUEUED' | 'RUNNING' | 'COMPLETED' | 'FAILED' | 'CANCELLED';
  stage: string;
  queue_position: number | null;
  elapsed_seconds: number;
  queue_wait_seconds: number;
  result: AnalysisRunSummary | null;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}


export interface SchemaMapping {
  source: string;
  type: string;
  canonical_source: string;
  canonical_type: string;
  sample_count: number;
}
export interface CdrSource {
  id: string;
  filename: string;
  quality: {
    rows_read: number;
    rows_accepted: number;
    rows_rejected: number;
    duplicates: number;
    rejection_reasons: Record<string, number>;
  };
}

export interface CdrSummary {
  unique_parties: number;
  hours_utc: number[];
  activity_utc: number[][];
  total_duration_seconds: number;
  duration_count: number;
  event_types: Record<string, number>;
  pair_count: number;
  top_pairs: { party_a: string; party_b: string; count: number }[];
}

export interface CdrRecord {
  id: string;
  source_location: string;
  timestamp_utc: string;
  caller: string;
  callee: string;
  event_type: string;
  direction?: string;
  subscriber_number?: string;
  duration_seconds: number | null;
  imei?: string;
  imsi?: string;
  cell_id?: string;
}

export type CdrSubscriberFallback = 'none' | 'caller' | 'callee';

export type CdrAnomalyKind = 'spike' | 'short_calls' | 'new_contact';

export interface CdrAnomalyResult {
  counts: Record<CdrAnomalyKind, number>;
  calls: number;
  excluded: number;
  total: number;
  findings: {
    kind: CdrAnomalyKind;
    contact?: string;
    prior_calls?: number;
    rows: (CdrTowerCitation & {
      caller: string;
      callee: string;
      timestamp_utc: string;
      seconds: number | null;
    })[];
  }[];
}

export interface CdrTowerCitation {
  record_id: string;
  source_location: string;
}

export interface CdrTower {
  cell_id: string;
  operator: string;
  plmn: string;
  lac: string;
  tac: string;
  coordinate_status: 'mapped' | 'missing' | 'conflicting';
  latitude?: number;
  longitude?: number;
  coordinate_source?: CdrTowerCitation;
}

export interface CdrTowerAnalysisResult {
  observation_count: number;
  total_steps: number;
  towers: CdrTower[];
  steps: {
    timestamp_utc: string;
    tower_count: number;
    observations: (CdrTowerCitation & { tower_index: number })[];
  }[];
}

export interface CdrIdentifierObservation {
  number: string | null;
  imei: string | null;
  imsi: string | null;
  timestamp_utc: string;
  evidence_id: string;
  filename: string;
  source_location: string;
  record_id: string;
}

export interface CdrDeviceAnalysisResult {
  source_count: number;
  identifier_rows: number;
  unassigned_rows: number;
  ambiguous_times: number;
  shared_device_count: number;
  shared_devices: {
    imei: string;
    number_count: number;
    imsi_count: number;
    source_count: number;
    observations: CdrIdentifierObservation[];
  }[];
  sim_change_count: number;
  sim_changes: { number: string; before: CdrIdentifierObservation; after: CdrIdentifierObservation }[];
}
