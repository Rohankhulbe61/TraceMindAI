import type { SchemaMapping } from '../types/api';
import type {
  CdrDeviceAnalysisResult,
  CdrAnomalyKind,
  CdrAnomalyResult,
  CdrSubscriberFallback,
  CdrTowerAnalysisResult,
  CdrSource,
  CdrSummary,
  CdrRecord,
  ActivityEvent,
  AnalysisConfig,
  AnalysisJob,
  AnalysisRunSummary,
  ArchiveImportResponse,
  ArchivePreviewResponse,
  ArchiveUploadSessionResponse,
  AuthSession,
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
  IpdrAnalysis,
  IpdrGraph,
  IpdrProfile,
  Investigation,
  InvestigationNarrative,
  NLSearchResponse,
  NotificationItem,
  ProvenanceOverview,
  ReadinessAssessment,
  SearchResultItem,
  TimelineResponse,
  UsageSummary,
  UserProfile,
  VerificationOverview,
} from '../types/api';

import { applicationUrl, resolveApiBase } from './destination';

export const API_BASE = resolveApiBase(import.meta.env.VITE_API_BASE || '', import.meta.env.PROD);

export function buildApiUrl(path: string): string {
  return applicationUrl(API_BASE, path);
}

export interface ApiErrorInfo {
  status: number;
  code?: string;
  message: string;
  quotaType?: string;
  limit?: number;
  used?: number;
  retryAfterSeconds?: number;
  resetAt?: string | null;
}

export class ApiError extends Error {
  status: number;
  code?: string;
  quotaType?: string;
  limit?: number;
  used?: number;
  retryAfterSeconds?: number;
  resetAt?: string | null;

  constructor(info: ApiErrorInfo) {
    super(info.message);
    this.name = 'ApiError';
    this.status = info.status;
    this.code = info.code;
    this.quotaType = info.quotaType;
    this.limit = info.limit;
    this.used = info.used;
    this.retryAfterSeconds = info.retryAfterSeconds;
    this.resetAt = info.resetAt;
  }
}

interface AuthHandlers {
  getAccessToken: () => Promise<string | null>;
  refreshAccessToken: () => Promise<string | null>;
  onUnauthorized?: (err: ApiError) => void;
  onAccessDenied?: (err: ApiError) => void;
  onQuotaExceeded?: (err: ApiError) => void;
}

let authHandlers: AuthHandlers | null = null;
let inflightRefresh: Promise<string | null> | null = null;

export function registerApiAuthHandlers(handlers: AuthHandlers | null): void {
  authHandlers = handlers;
}

async function getDeduplicatedFreshToken(): Promise<string | null> {
  if (!authHandlers) return null;
  if (!inflightRefresh) {
    inflightRefresh = authHandlers.refreshAccessToken().finally(() => {
      inflightRefresh = null;
    });
  }
  return inflightRefresh;
}

function parseApiError(status: number, errBody: unknown, fallback: string, retryAfterHeader?: string | null): ApiError {
  const headerRetry = retryAfterHeader ? Number.parseInt(retryAfterHeader, 10) : undefined;
  if (!errBody || typeof errBody !== 'object') {
    const msg = typeof errBody === 'string' && errBody.trim() ? errBody : fallback;
    return new ApiError({
      status,
      message: msg,
      retryAfterSeconds: Number.isFinite(headerRetry) ? headerRetry : undefined,
    });
  }
  const detail = (errBody as { detail?: unknown }).detail;
  if (typeof detail === 'string' && detail.trim()) {
    return new ApiError({
      status,
      message: detail,
      retryAfterSeconds: Number.isFinite(headerRetry) ? headerRetry : undefined,
    });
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
    return new ApiError({
      status,
      message: messages.length > 0 ? messages.join('; ') : fallback,
    });
  }
  if (detail && typeof detail === 'object') {
    const d = detail as Record<string, unknown>;
    const msg =
      (typeof d.message === 'string' && d.message.trim() ? d.message : null) ||
      (typeof d.msg === 'string' && d.msg.trim() ? d.msg : null) ||
      JSON.stringify(d);
    return new ApiError({
      status,
      code: typeof d.code === 'string' ? d.code : undefined,
      message: msg,
      quotaType: typeof d.quota_type === 'string' ? d.quota_type : undefined,
      limit: typeof d.limit === 'number' ? d.limit : undefined,
      used: typeof d.used === 'number' ? d.used : undefined,
      retryAfterSeconds:
        typeof d.retry_after_seconds === 'number'
          ? d.retry_after_seconds
          : Number.isFinite(headerRetry)
            ? headerRetry
            : undefined,
      resetAt: typeof d.reset_at === 'string' ? d.reset_at : null,
    });
  }
  return new ApiError({
    status,
    message: JSON.stringify(errBody) || fallback,
  });
}

async function buildErrorFromResponse(res: Response): Promise<ApiError> {
  const fallback = `HTTP ${res.status}`;
  const retryAfterHeader = res.headers.get('Retry-After');
  try {
    const text = await res.text();
    if (!text) {
      return new ApiError({ status: res.status, message: fallback });
    }
    try {
      const parsed = JSON.parse(text);
      return parseApiError(res.status, parsed, fallback, retryAfterHeader);
    } catch {
      return new ApiError({ status: res.status, message: text });
    }
  } catch {
    return new ApiError({ status: res.status, message: fallback });
  }
}

function handleGlobalApiErrorSideEffects(err: ApiError, skipGlobalCallbacks?: boolean): void {
  if (skipGlobalCallbacks || !authHandlers) return;
  if (err.status === 401) {
    authHandlers.onUnauthorized?.(err);
  } else if (
    err.status === 403 &&
    (err.code === 'INVESTIGATOR_NOT_APPROVED' ||
      err.code === 'GUEST_WORKSPACE_EXPIRED' ||
      err.code === 'GUEST_WORKSPACE_DELETED' ||
      err.code === 'GUEST_MODE_DISABLED')
  ) {
    authHandlers.onAccessDenied?.(err);
  } else if (
    (err.status === 429 || err.status === 413 || err.status === 503) &&
    (err.code === 'QUOTA_EXCEEDED' ||
      err.code === 'GUEST_ML_DISABLED' ||
      err.code === 'GUEST_UPLOADS_DISABLED' ||
      err.code === 'GUEST_REPORTS_DISABLED' ||
      err.code === 'ANALYSIS_QUEUE_FULL' ||
      err.code === 'CONCURRENT_ANALYSIS_LIMIT')
  ) {
    authHandlers.onQuotaExceeded?.(err);
  }
}

interface RequestOptions extends RequestInit {
  skipAuth?: boolean;
  skipGlobalErrorHandling?: boolean;
}

async function executeAuthorizedFetch(path: string, opts?: RequestOptions): Promise<Response> {
  const url = buildApiUrl(path);

  const attempt = async (tokenOverride?: string | null): Promise<Response> => {
    const headers = new Headers(opts?.headers);
    if (!(opts?.body instanceof FormData) && !headers.has('Content-Type') && opts?.method && opts.method !== 'GET') {
      headers.set('Content-Type', 'application/json');
    }
    if (!opts?.skipAuth && authHandlers) {
      const token = tokenOverride !== undefined ? tokenOverride : await authHandlers.getAccessToken();
      if (token && !headers.has('Authorization')) {
        headers.set('Authorization', `Bearer ${token}`);
      }
    }
    return fetch(url, {
      ...opts,
      redirect: 'error',
      headers,
    });
  };

  let res = await attempt();
  if (res.status === 401 && !opts?.skipAuth && authHandlers) {
    const freshToken = await getDeduplicatedFreshToken();
    if (freshToken) {
      res = await attempt(freshToken);
    }
  }
  return res;
}

export async function request<T>(path: string, opts?: RequestOptions): Promise<T> {
  const res = await executeAuthorizedFetch(path, opts);
  if (!res.ok) {
    const err = await buildErrorFromResponse(res);
    handleGlobalApiErrorSideEffects(err, opts?.skipGlobalErrorHandling);
    throw err;
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return res.json() as Promise<T>;
}

export async function fetchBlob(path: string, method = 'GET'): Promise<Blob> {
  const res = await executeAuthorizedFetch(path, { method });
  if (!res.ok) {
    const err = await buildErrorFromResponse(res);
    handleGlobalApiErrorSideEffects(err);
    throw err;
  }
  return res.blob();
}

export const sarvamTools = {
  translate: (text: string, language: string) => request<{ text: string }>('/api/sarvam/translate', {
    method: 'POST', body: JSON.stringify({ text, language }), skipGlobalErrorHandling: true }),
  speak: (text: string, language: string) => request<{ audio: string }>('/api/sarvam/speak', {
    method: 'POST', body: JSON.stringify({ text, language }), skipGlobalErrorHandling: true }),
  search: (id: string, query: string) => request<{ considered: number; sent: number;
    results: { record_id: string; evidence_id: string; source: string; location: string; text: string; score: number }[] }>(
    '/api/sarvam/search', { method: 'POST', body: JSON.stringify({ investigation_id: id, query }), skipGlobalErrorHandling: true }),
  document: (id: string, mode: 'parse' | 'extract') => request<{ ticket: string; status: string }>(
    '/api/sarvam/document', { method: 'POST', body: JSON.stringify({ evidence_id: id, mode }), skipGlobalErrorHandling: true }),
  audio: (file: File) => {
    const form = new FormData(); form.append('file', file);
    return request<{ ticket: string; status: string }>('/api/sarvam/audio', {
      method: 'POST', body: form, skipGlobalErrorHandling: true });
  },
  job: (ticket: string) => request<{ status: string; result: unknown }>('/api/sarvam/job', {
    method: 'POST', body: JSON.stringify({ ticket }), skipGlobalErrorHandling: true }),
};

export type InvestigatorBriefItem = {
  id: string; kind: 'gap' | 'conflict' | 'link' | 'finding' | 'event'; title: string; detail: string;
  status: string; route: string; check: string;
};
export type InvestigatorSuggestion = {
  kind: 'clue' | 'possibility' | 'gap'; title: string; explanation: string;
  next_check: string; source_ids: string[]; routes: string[];
};
export const investigatorBrief = (id: string) =>
  request<{ title: string; items: InvestigatorBriefItem[] }>(
    `/api/assistant/brief/${encodeURIComponent(id)}`, { skipGlobalErrorHandling: true });
export const investigatorSuggestions = (id: string) =>
  request<{ suggestions: InvestigatorSuggestion[] }>('/api/assistant/suggestions', {
    method: 'POST', body: JSON.stringify({ investigation_id: id }), skipGlobalErrorHandling: true,
  });

export async function assistantChat(
  messages: { role: 'user' | 'assistant'; content: string }[], investigationId?: string
): Promise<string> {
  const result = await request<{ reply: string }>('/api/assistant/chat', {
    method: 'POST',
    body: JSON.stringify({ messages, investigation_id: investigationId }),
    skipGlobalErrorHandling: true,
  });
  return result.reply;
}

export const api = {
  health: () =>
    request<{
      status: string;
      service: string;
      workspace_mode?: string;
      auth_configured?: boolean;
      guest_mode_enabled?: boolean;
      database_backend?: string;
      object_storage_backend?: string;
      durable_persistence?: boolean;
      ephemeral_fallback_active?: boolean;
      disclaimer: string;
    }>('/api/health', { skipAuth: true, skipGlobalErrorHandling: true }),

  // Authentication & Usage
  getAuthSession: () =>
    request<AuthSession>('/api/auth/session', { skipGlobalErrorHandling: true }),
  acknowledgeGuestPrivacy: () =>
    request<{ privacy_acknowledged: boolean; privacy_acknowledged_at?: string; account_type: string }>(
      '/api/auth/guest/acknowledge',
      { method: 'POST' }
    ),
  deleteGuestWorkspace: () =>
    request<{ uid: string; status: string }>('/api/auth/guest/workspace', { method: 'DELETE' }),
  getUsage: () => request<UsageSummary>('/api/usage'),

  // Workspace Profile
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
    options?: { storageMode?: 'LOCAL' | 'CLOUD'; cloudPaths?: Record<string, string>; requireCdr?: boolean }
  ) => {
    const fd = new FormData();
    fd.append('investigation_id', investigationId);
    fd.append('storage_mode', options?.storageMode || 'LOCAL');
    if (options?.requireCdr) fd.append('require_cdr', 'true');
    if (options?.cloudPaths) {
      fd.append('cloud_paths_json', JSON.stringify(options.cloudPaths));
    }
    files.forEach((f) => fd.append('files', f));
    return request<EvidenceFile[]>('/api/evidence/upload', {
      method: 'POST',
      body: fd,
    });
  },
  listCdrSources: (id: string) =>
    request<CdrSource[]>(`/api/analysis/${encodeURIComponent(id)}/cdr`),
  getCdrAnomalies: (id: string, source: string, party: string, kind: CdrAnomalyKind | 'all', page: number) =>
    request<CdrAnomalyResult>(
      `/api/analysis/${encodeURIComponent(id)}/cdr/${encodeURIComponent(source)}/anomalies?${new URLSearchParams({
        party, kind, page: String(page),
      })}`
    ),
  getCdrDevices: (id: string, fallback: CdrSubscriberFallback) =>
    request<CdrDeviceAnalysisResult>(`/api/analysis/${encodeURIComponent(id)}/cdr/devices?fallback_party=${fallback}`),
  getCdrTowers: (id: string, source: string, subscriber: string, fallback: CdrSubscriberFallback) =>
    request<CdrTowerAnalysisResult>(
      `/api/analysis/${encodeURIComponent(id)}/cdr/${encodeURIComponent(source)}/towers?${new URLSearchParams({
        subscriber, fallback_party: fallback,
      })}`
    ),
  getCdrSummary: (id: string, source: string) =>
    request<CdrSummary>(`/api/analysis/${encodeURIComponent(id)}/cdr/${encodeURIComponent(source)}/summary`),
  getCdrRecords: (id: string, source: string, page: number, party: string) =>
    request<{ total: number; records: CdrRecord[] }>(
      `/api/analysis/${encodeURIComponent(id)}/cdr/${encodeURIComponent(source)}/records?${new URLSearchParams({ page: String(page), party })}`
    ),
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
  // Direct signed storage upload: intentionally NEVER attaches Supabase user JWT
  uploadArchiveToSignedUrl: async (uploadUrl: string, file: File) => {
    const res = await fetch(uploadUrl, {
      method: 'PUT',
      credentials: 'omit',
      redirect: 'error',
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

  // Analysis & TraceMind Core (Sync + Queued Jobs)
  getSchemaMapping: (investigationId: string, evidenceId: string) =>
    request<{ suggestions: SchemaMapping[]; confirmed: SchemaMapping[] | null }>(
      `/api/analysis/${encodeURIComponent(investigationId)}/schema-mapping/${encodeURIComponent(evidenceId)}`,
    ),
  confirmSchemaMapping: (investigationId: string, evidenceId: string, mappings: SchemaMapping[]) =>
    request<{ confirmed: SchemaMapping[] }>(
      `/api/analysis/${encodeURIComponent(investigationId)}/schema-mapping/${encodeURIComponent(evidenceId)}`,
      { method: 'PUT', body: JSON.stringify({ mappings }) },
    ),
  runAnalysis: (investigationId: string, weights?: Partial<AnalysisConfig>) =>
    request<AnalysisRunSummary>(`/api/analysis/${encodeURIComponent(investigationId)}/run`, {
      method: 'POST',
      body: JSON.stringify(weights || {}),
    }),
  submitAnalysisJob: (
    investigationId: string,
    payload?: Partial<AnalysisConfig> & { idempotency_key?: string }
  ) =>
    request<AnalysisJob>(`/api/analysis/${encodeURIComponent(investigationId)}/jobs`, {
      method: 'POST',
      body: JSON.stringify(payload || {}),
    }),
  getActiveAnalysisJob: (investigationId: string) =>
    request<AnalysisJob | null>(`/api/analysis/${encodeURIComponent(investigationId)}/jobs/active`),
  getAnalysisJob: (jobId: string) =>
    request<AnalysisJob>(`/api/analysis/jobs/${encodeURIComponent(jobId)}`),
  cancelAnalysisJob: (jobId: string) =>
    request<AnalysisJob>(`/api/analysis/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' }),

  getAnalysisResults: (investigationId: string) =>
    request<{
      investigation_id: string;
      last_analyzed_at: string | null;
      entity_counts_distinct?: Record<string, number>;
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
  getIpdr: (investigationId: string) =>
    request<IpdrAnalysis>(`/api/analysis/${encodeURIComponent(investigationId)}/ipdr`),
  getIpdrDestinations: (id: string) => request<{
    destinations: Array<{ ip: string; country: string | null; city: string | null; latitude: number | null;
      longitude: number | null; accuracy_radius_km?: number | null; asn?: number | null;
      organization: string | null; sessions: number; application: string; address_type: string }>;
    external_enabled: boolean
  }>(`/api/analysis/${encodeURIComponent(id)}/ipdr/destinations`),
  getIpdrDns: (id: string, ip: string) => request<{ hostname: string | null; source: string }>(
    `/api/analysis/${encodeURIComponent(id)}/ipdr/dns?ip=${encodeURIComponent(ip)}`, { method: 'POST' }),
  getIpdrReputation: (id: string, ip: string) => request<{
    risk: { level: 'High' | 'Medium' | 'Low' | 'Unassessed'; reasons: string[] };
    providers: Record<string, Record<string, unknown>>
  }>(
    `/api/analysis/${encodeURIComponent(id)}/ipdr/reputation?ip=${encodeURIComponent(ip)}`, { method: 'POST' }),
  getIpdrSubscriber: (investigationId: string, msisdn: string) =>
    request<{ profile: IpdrProfile; graph: IpdrGraph }>(
      `/api/analysis/${encodeURIComponent(investigationId)}/ipdr/subscriber/${encodeURIComponent(msisdn)}`),
  getIpdrAttribution: (investigationId: string, publicIp: string, port: number, protocol: string, atIst: string) =>
    request<{ subscribers: string[]; ambiguous: boolean; status: string;
      matches: Array<{ msisdn: string; source_row: number; start_ist: string; end_ist: string }> }>(
      `/api/analysis/${encodeURIComponent(investigationId)}/ipdr/attribution?public_ip=${encodeURIComponent(publicIp)}&public_port=${port}&protocol=${encodeURIComponent(protocol)}&at_ist=${encodeURIComponent(atIst)}`),
  getIpdrRows: (investigationId: string, numbers: number[]) =>
    request<{ rows: Array<{ source_file: string; source_row: number; fields: Record<string, string> }> }>(
      `/api/analysis/${encodeURIComponent(investigationId)}/ipdr/rows?numbers=${numbers.join(',')}`),
  downloadIpdrSource: (investigationId: string, evidenceId: string) =>
    fetchBlob(`/api/reports/${encodeURIComponent(investigationId)}/ipdr-source/${encodeURIComponent(evidenceId)}.csv`),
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
  getReportOutline: (id: string) =>
    request<{ sections: string[] }>(`/api/reports/${encodeURIComponent(id)}/outline`),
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
export const localFaceSearch = ['localhost', '127.0.0.1', '[::1]'].includes(
  API_BASE ? new URL(API_BASE).hostname : globalThis.location?.hostname ?? "",
);
