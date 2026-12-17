import type {
  ActivityEvent,
  AnalysisConfig,
  AnalysisRunSummary,
  ArchiveImportResponse,
  ArchivePreviewResponse,
  ArchiveUploadSessionResponse,
  ConsistencyResponse,
  DashboardMetrics,
  ECVEFinding,
  EntityResolutionCandidate,
  EvidenceFile,
  EvidenceGap,
  EvidenceGapOverview,
  EvidencePreview,
  FindingGroup,
  GlobalSearchResponse,
  GraphResponse,
  IntegrityCheck,
  Investigation,
  InvestigationNarrative,
  NLSearchResponse,
  NotificationItem,
  ProvenanceOverview,
  ReadinessAssessment,
  SearchResultItem,
  TimelineResponse,
  UserProfile,
  VerificationOverview,
} from '../types/api';

const API_BASE = import.meta.env.VITE_API_BASE || '';

function extractErrorDetail(errBody: unknown, fallback: string): string {
  if (!errBody || typeof errBody !== 'object') {
    return typeof errBody === 'string' && errBody.trim() ? errBody : fallback;
  }
  const detail = (errBody as { detail?: unknown }).detail;
  if (typeof detail === 'string' && detail.trim()) {
    return detail;
  }
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => {
        if (typeof item === 'string') return item;
        if (item && typeof item === 'object') {
          const msg = (item as { msg?: unknown }).msg;
          const loc = (item as { loc?: unknown[] }).loc;
          if (typeof msg === 'string') {
            const cleanMsg = msg.replace(/^Value error,\s*/i, '');
            const field = Array.isArray(loc) && loc.length > 0 ? String(loc[loc.length - 1]) : '';
            return field && field !== 'body' ? `${field}: ${cleanMsg}` : cleanMsg;
          }
        }
        return JSON.stringify(item);
      })
      .filter(Boolean);
    if (messages.length > 0) return messages.join('; ');
  }
  if (detail && typeof detail === 'object') {
    const msg = (detail as { message?: unknown; msg?: unknown }).message ?? (detail as { msg?: unknown }).msg;
    if (typeof msg === 'string' && msg.trim()) return msg;
    return JSON.stringify(detail);
  }
  return JSON.stringify(errBody) || fallback;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);

  if (!(init?.body instanceof FormData) && !headers.has('Content-Type') && init?.method && init.method !== 'GET') {
    headers.set('Content-Type', 'application/json');
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
  });

  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const errBody = await res.json();
      detail = extractErrorDetail(errBody, detail);
    } catch {
      detail = await res.text().catch(() => detail);
    }
    throw new Error(detail);
  }

  if (res.status === 204) {
    return undefined as T;
  }
  return res.json() as Promise<T>;
}

async function fetchBlob(path: string, method = 'GET'): Promise<Blob> {
  const res = await fetch(`${API_BASE}${path}`, { method });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const errBody = await res.json();
      detail = extractErrorDetail(errBody, detail);
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return res.blob();
}

export const api = {
  health: () =>
    request<{
      status: string;
      service: string;
      workspace_mode?: string;
      database_backend?: string;
      object_storage_backend?: string;
      durable_persistence?: boolean;
      ephemeral_fallback_active?: boolean;
      disclaimer: string;
    }>('/api/health'),

  // Local Workspace Profile
  getProfile: () => request<UserProfile>('/api/profile'),
  updateProfile: (payload: Partial<UserProfile>) =>
    request<UserProfile>('/api/profile', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  // Dashboard, Activity, Notifications & Global Search
  dashboard: () => request<DashboardMetrics>('/api/dashboard'),
  globalSearch: (q: string) =>
    request<GlobalSearchResponse>(`/api/search?q=${encodeURIComponent(q)}`),
  listActivity: (limit = 40) => request<ActivityEvent[]>(`/api/activity?limit=${limit}`),
  listNotifications: () => request<NotificationItem[]>('/api/notifications'),
  markNotificationsRead: () => request<{ status: string }>('/api/notifications/read', { method: 'POST' }),

  loadDemo: () =>
    request<{
      investigation_id: string;
      title: string;
      is_demo: boolean;
      ingested_evidence_ids: string[];
      analysis: AnalysisRunSummary;
    }>('/api/demo/load', { method: 'POST' }),

  // Investigations
  listInvestigations: (status?: string) =>
    request<Investigation[]>(`/api/investigations${status ? `?status=${encodeURIComponent(status)}` : ''}`),
  createInvestigation: (data: { id?: string; title: string; description: string; notes: string }) =>
    request<Investigation>('/api/investigations', {
      method: 'POST',
      body: JSON.stringify(data),
    }),
  updateInvestigation: (id: string, data: Partial<Pick<Investigation, 'title' | 'description' | 'notes' | 'status'>>) =>
    request<Investigation>(`/api/investigations/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(data),
    }),
  deleteInvestigation: (id: string) =>
    request<void>(`/api/investigations/${encodeURIComponent(id)}`, { method: 'DELETE' }),

  // Evidence
  listEvidence: (params?: { investigation_id?: string; file_format?: string; q?: string }) => {
    const sp = new URLSearchParams();
    if (params?.investigation_id) sp.set('investigation_id', params.investigation_id);
    if (params?.file_format) sp.set('file_format', params.file_format);
    if (params?.q) sp.set('q', params.q);
    const qs = sp.toString();
    return request<EvidenceFile[]>(`/api/evidence${qs ? `?${qs}` : ''}`);
  },
  uploadEvidence: (
    investigationId: string,
    files: File[],
    options?: { storageMode?: 'LOCAL' | 'CLOUD'; cloudPaths?: Record<string, string> }
  ) => {
    const fd = new FormData();
    fd.append('investigation_id', investigationId);
    fd.append('storage_mode', options?.storageMode || 'LOCAL');
    if (options?.cloudPaths) {
      fd.append('cloud_paths_json', JSON.stringify(options.cloudPaths));
    }
    files.forEach((f) => fd.append('files', f));
    return request<EvidenceFile[]>('/api/evidence/upload', {
      method: 'POST',
      body: fd,
    });
  },
  createArchiveUploadSession: (investigationId: string, file: File) =>
    request<ArchiveUploadSessionResponse>('/api/evidence/archive/upload-session', {
      method: 'POST',
      body: JSON.stringify({
        investigation_id: investigationId,
        filename: file.name,
        file_size: file.size,
        content_type: file.type || 'application/zip',
      }),
    }),
  uploadArchiveToSignedUrl: async (uploadUrl: string, file: File) => {
    const res = await fetch(uploadUrl, {
      method: 'PUT',
      headers: {
        'Content-Type': file.type || 'application/zip',
      },
      body: file,
    });
    if (!res.ok) {
      throw new Error(`Direct cloud archive upload failed (HTTP ${res.status})`);
    }
  },
  previewStagedArchive: (investigationId: string, stagingId: string) =>
    request<ArchivePreviewResponse>('/api/evidence/archive/preview-staged', {
      method: 'POST',
      body: JSON.stringify({
        investigation_id: investigationId,
        staging_id: stagingId,
      }),
    }),
  previewArchive: (investigationId: string, file: File) => {
    const fd = new FormData();
    fd.append('investigation_id', investigationId);
    fd.append('file', file);
    return request<ArchivePreviewResponse>('/api/evidence/archive/preview', {
      method: 'POST',
      body: fd,
    });
  },
  uploadAndPreviewArchive: async (
    investigationId: string,
    file: File,
    onSessionAuthorized?: (stagingId: string, uploadMode: 'direct_supabase' | 'multipart_fallback') => void
  ): Promise<ArchivePreviewResponse> => {
    const session = await api.createArchiveUploadSession(investigationId, file);
    onSessionAuthorized?.(session.staging_id, session.upload_mode);
    if (session.upload_mode === 'direct_supabase' && session.upload_url) {
      await api.uploadArchiveToSignedUrl(session.upload_url, file);
      return api.previewStagedArchive(investigationId, session.staging_id);
    }
    return api.previewArchive(investigationId, file);
  },
  importArchive: (payload: {
    investigation_id: string;
    preview_token: string;
    selected_paths?: string[];
    storage_mode?: 'LOCAL' | 'CLOUD';
  }) =>
    request<ArchiveImportResponse>('/api/evidence/archive/import', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  cancelArchivePreview: (investigationId: string, previewToken: string) =>
    request<void>(
      `/api/evidence/archive/preview/${encodeURIComponent(investigationId)}/${encodeURIComponent(previewToken)}`,
      { method: 'DELETE' }
    ),
  deleteEvidence: (evidenceId: string) =>
    request<void>(`/api/evidence/${encodeURIComponent(evidenceId)}`, { method: 'DELETE' }),
  previewEvidence: (evidenceId: string) =>
    request<EvidencePreview>(`/api/evidence/${encodeURIComponent(evidenceId)}/preview`),
  checkIntegrity: (evidenceId: string) =>
    request<IntegrityCheck>(`/api/evidence/${encodeURIComponent(evidenceId)}/integrity`),
  downloadOriginalEvidence: async (evidenceId: string, filename: string) => {
    const blob = await fetchBlob(`/api/evidence/${encodeURIComponent(evidenceId)}/download`, 'GET');
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },

  // Analysis & TraceMind Core
  runAnalysis: (investigationId: string, weights?: Partial<AnalysisConfig>) =>
    request<AnalysisRunSummary>(`/api/analysis/${encodeURIComponent(investigationId)}/run`, {
      method: 'POST',
      body: JSON.stringify(weights || {}),
    }),
  getAnalysisResults: (investigationId: string) =>
    request<{
      investigation_id: string;
      last_analyzed_at: string | null;
      entity_counts: Record<string, number>;
      unique_entities: Array<{
        entity_type: string;
        value: string;
        normalized_value: string;
        occurrences: number;
      }>;
      correlated_findings: ECVEFinding[];
      hypotheses: ECVEFinding[];
    }>(`/api/analysis/${encodeURIComponent(investigationId)}/results`),
  getGraph: (investigationId: string) =>
    request<GraphResponse>(`/api/analysis/${encodeURIComponent(investigationId)}/graph`),
  searchEvidence: (investigationId: string, q: string, mode = 'hybrid') =>
    request<{ investigation_id: string; query: string; search_mode: string; results: SearchResultItem[] }>(
      `/api/analysis/${encodeURIComponent(investigationId)}/search?q=${encodeURIComponent(q)}&mode=${encodeURIComponent(mode)}`
    ),

  // ChronoTrace
  getTimeline: (
    investigationId: string,
    filters?: {
      source_filename?: string;
      category?: string;
      timestamp_status?: string;
      entity?: string;
      transaction_only?: boolean;
      q?: string;
    }
  ) => {
    const sp = new URLSearchParams();
    if (filters?.source_filename) sp.set('source_filename', filters.source_filename);
    if (filters?.category) sp.set('category', filters.category);
    if (filters?.timestamp_status) sp.set('timestamp_status', filters.timestamp_status);
    if (filters?.entity) sp.set('entity', filters.entity);
    if (filters?.transaction_only) sp.set('transaction_only', 'true');
    if (filters?.q) sp.set('q', filters.q);
    const qs = sp.toString();
    return request<TimelineResponse>(`/api/timeline/${encodeURIComponent(investigationId)}${qs ? `?${qs}` : ''}`);
  },

  // EvidenceX
  getConsistency: (
    investigationId: string,
    filters?: { inconsistency_type?: string; severity?: string }
  ) => {
    const sp = new URLSearchParams();
    if (filters?.inconsistency_type) sp.set('inconsistency_type', filters.inconsistency_type);
    if (filters?.severity) sp.set('severity', filters.severity);
    const qs = sp.toString();
    return request<ConsistencyResponse>(`/api/consistency/${encodeURIComponent(investigationId)}${qs ? `?${qs}` : ''}`);
  },

  // Verification Centre
  getVerification: (investigationId: string, reviewStatus?: string) =>
    request<VerificationOverview>(
      `/api/verification/${encodeURIComponent(investigationId)}${reviewStatus ? `?review_status=${encodeURIComponent(reviewStatus)}` : ''}`
    ),
  reviewFinding: (
    findingId: string,
    payload: {
      review_status: 'ACCEPTED' | 'REJECTED' | 'INCONCLUSIVE' | 'PENDING';
      reviewer_notes: string;
      reviewer: string;
      target_type: 'ECVE_FINDING' | 'CONSISTENCY_FINDING' | 'TIMELINE_EVENT';
    }
  ) =>
    request<{ updated_id: string; review_status: string; audit_id: string }>(
      `/api/verification/${encodeURIComponent(findingId)}/review`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    ),

  // Reports
  downloadReportPdf: (investigationId: string) =>
    fetchBlob(`/api/reports/${encodeURIComponent(investigationId)}/generate`, 'POST'),

  // Settings
  getSettings: () => request<AnalysisConfig>('/api/settings'),
  updateSettings: (payload: Partial<AnalysisConfig>) =>
    request<AnalysisConfig>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  // Evidence Gap Detection
  getGaps: (investigationId: string, filters?: { category?: string; resolution_status?: string }) => {
    const sp = new URLSearchParams();
    if (filters?.category) sp.set('category', filters.category);
    if (filters?.resolution_status) sp.set('resolution_status', filters.resolution_status);
    const qs = sp.toString();
    return request<EvidenceGapOverview>(`/api/gaps/${encodeURIComponent(investigationId)}${qs ? `?${qs}` : ''}`);
  },
  refreshGaps: (investigationId: string) =>
    request<EvidenceGapOverview>(`/api/gaps/${encodeURIComponent(investigationId)}/refresh`, { method: 'POST' }),
  reviewGap: (
    gapId: string,
    payload: {
      resolution_status: 'NEW' | 'UNDER_REVIEW' | 'EXPLAINED' | 'RESOLVED' | 'INCONCLUSIVE';
      reviewer_notes: string;
      reviewer: string;
    }
  ) =>
    request<EvidenceGap>(`/api/gaps/${encodeURIComponent(gapId)}/review`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // Entity Resolution
  getEntityResolution: (investigationId: string, verificationStatus?: string) =>
    request<EntityResolutionCandidate[]>(
      `/api/entity-resolution/${encodeURIComponent(investigationId)}${verificationStatus ? `?verification_status=${encodeURIComponent(verificationStatus)}` : ''}`
    ),
  reviewEntityResolution: (
    candidateId: string,
    payload: {
      verification_status: 'CONFIRMED' | 'REJECTED' | 'PENDING';
      reviewer_notes: string;
      reviewer: string;
    }
  ) =>
    request<EntityResolutionCandidate>(`/api/entity-resolution/${encodeURIComponent(candidateId)}/review`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // Evidence Provenance & History
  getProvenance: (investigationId: string, evidenceId?: string) =>
    request<ProvenanceOverview>(
      `/api/provenance/${encodeURIComponent(investigationId)}${evidenceId ? `?evidence_id=${encodeURIComponent(evidenceId)}` : ''}`
    ),
  reverifyProvenance: (evidenceId: string) =>
    request<IntegrityCheck>(`/api/provenance/${encodeURIComponent(evidenceId)}/reverify`, { method: 'POST' }),

  // Narrative Builder
  getNarrative: (investigationId: string) =>
    request<InvestigationNarrative>(`/api/narrative/${encodeURIComponent(investigationId)}`),
  updateNarrative: (investigationId: string, payload: { edited_summary?: string; reviewer_notes?: string }) =>
    request<InvestigationNarrative>(`/api/narrative/${encodeURIComponent(investigationId)}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  regenerateNarrative: (investigationId: string) =>
    request<InvestigationNarrative>(`/api/narrative/${encodeURIComponent(investigationId)}/regenerate`, {
      method: 'POST',
    }),

  // Readiness & Natural Language Search
  getReadiness: (investigationId: string) =>
    request<ReadinessAssessment>(`/api/readiness/${encodeURIComponent(investigationId)}`),
  nlSearch: (investigationId: string, q: string) =>
    request<NLSearchResponse>(`/api/search/${encodeURIComponent(investigationId)}/nl?q=${encodeURIComponent(q)}`),

  // Deduplication Groups
  getFindingGroups: (investigationId: string) =>
    request<FindingGroup[]>(`/api/verification/${encodeURIComponent(investigationId)}/groups`),
  toggleFindingGroup: (groupId: string) =>
    request<FindingGroup>(`/api/verification/groups/${encodeURIComponent(groupId)}/toggle`, { method: 'POST' }),
};
