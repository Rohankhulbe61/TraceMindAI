import { apiTime } from '../lib/apiTime';
import React, { useCallback, useEffect, useState } from 'react';
import {
  FileWarning,
  RefreshCw,
  Eye,
  History,
  CheckCircle2,
  ShieldAlert,
} from 'lucide-react';
import { api } from '../api/client';
import { useWorkspace } from '../context/WorkspaceContext';
import { PaginationBar } from '../components/PaginationBar';
import { StatusBadge } from '../components/StatusBadge';
import type { EvidenceGapOverview, ReadinessAssessment } from '../types/api';

const GAP_STATUS_OPTIONS = ['NEW', 'UNDER_REVIEW', 'EXPLAINED', 'RESOLVED', 'INCONCLUSIVE'] as const;

export const EvidenceGapAnalysisPage: React.FC = () => {
  const { activeInvestigationId, userProfile, openEvidenceViewer, notify } = useWorkspace();
  const [overview, setOverview] = useState<EvidenceGapOverview | null>(null);
  const [readiness, setReadiness] = useState<ReadinessAssessment | null>(null);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  const [categoryFilter, setCategoryFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [notesDraft, setNotesDraft] = useState<Record<string, string>>({});
  const [statusDraft, setStatusDraft] = useState<Record<string, (typeof GAP_STATUS_OPTIONS)[number]>>({});
  const [page, setPage] = useState(1);
  const pageSize = 8;

  const loadGaps = useCallback(async () => {
    if (!activeInvestigationId) {
      setOverview(null);
      setReadiness(null);
      return;
    }
    setLoading(true);
    try {
      const [gapRes, readyRes] = await Promise.all([
        api.getGaps(activeInvestigationId, {
          category: categoryFilter || undefined,
          resolution_status: statusFilter || undefined,
        }),
        api.getReadiness(activeInvestigationId),
      ]);
      setOverview(gapRes);
      setReadiness(readyRes);
      const nd: Record<string, string> = {};
      const sd: Record<string, (typeof GAP_STATUS_OPTIONS)[number]> = {};
      gapRes.gaps.forEach((g) => {
        nd[g.id] = g.reviewer_notes || '';
        sd[g.id] = g.resolution_status;
      });
      setNotesDraft(nd);
      setStatusDraft(sd);
      setPage(1);
    } catch (err) {
      notify('error', `Failed to load evidence gaps: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setLoading(false);
    }
  }, [activeInvestigationId, categoryFilter, notify, statusFilter]);

  useEffect(() => {
    void loadGaps();
  }, [loadGaps]);

  const handleRefreshDetection = async () => {
    if (!activeInvestigationId) return;
    setRefreshing(true);
    try {
      const res = await api.refreshGaps(activeInvestigationId);
      setOverview(res);
      const readyRes = await api.getReadiness(activeInvestigationId);
      setReadiness(readyRes);
      notify('success', `Re-ran reproducible Gap Detection (${res.total_gaps} gap(s) catalogued).`);
    } catch (err) {
      notify('error', `Gap refresh failed: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setRefreshing(false);
    }
  };

  const handleSaveGapDecision = async (gapId: string) => {
    const newStatus = statusDraft[gapId] || 'UNDER_REVIEW';
    try {
      await api.reviewGap(gapId, {
        resolution_status: newStatus,
        reviewer_notes: notesDraft[gapId] || '',
        reviewer: userProfile?.display_name || 'Lead Investigator',
      });
      notify('success', `Gap ${gapId} updated to ${newStatus}. Resolution history preserved.`);
      await loadGaps();
    } catch (err) {
      notify('error', `Failed to update gap: ${err instanceof Error ? err.message : 'Error'}`);
    }
  };

  const pagedGaps = overview ? overview.gaps.slice((page - 1) * pageSize, page * pageSize) : [];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Evidence Gap Analysis</h1>
          <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
            Reproducible detection of missing referenced records, unconfirmed transactions, broken event sequences, and uncorroborated items.
          </p>
        </div>

        <button
          type="button"
          onClick={handleRefreshDetection}
          disabled={!activeInvestigationId || refreshing}
          className="inline-flex items-center gap-1.5 px-3 py-2 rounded-md text-xs font-semibold cursor-pointer disabled:opacity-50 tm-btn-champagne"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? 'animate-spin' : ''}`} />
          {refreshing ? 'Analyzing Gaps...' : 'Re-run Gap Detection'}
        </button>
      </div>

      {/* Non-accusatory Forensic Notice & Readiness Summary */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div className="lg:col-span-2 self-start rounded-lg p-4 tm-surface flex items-start gap-3">
          <ShieldAlert className="w-5 h-5 shrink-0 mt-0.5" style={{ color: 'var(--accent-primary)' }} />
          <div className="text-xs space-y-1">
            <div className="font-semibold">Non-Accusatory Forensic Interpretation</div>
            <p style={{ color: 'var(--text-secondary)' }}>
              A detected gap indicates only that expected corroborating records were not found in the uploaded evidence collection or require further verification. Gaps never imply deliberate concealment, fraud, or tampering, and are never auto-resolved without investigator review.
            </p>
          </div>
        </div>

        {readiness && (
          <div className="rounded-lg p-4 tm-surface space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-semibold" style={{ color: 'var(--text-secondary)' }}>Investigation Readiness</span>
              <StatusBadge value={readiness.readiness_level} />
            </div>
            <div className="text-base font-bold">{readiness.readiness_label} ({readiness.readiness_score}/100)</div>
            {readiness.capped_by && (
              <p className="text-xs">Capped by {readiness.capped_by}. Before the cap, the rating was {readiness.uncapped_level?.toLowerCase().replaceAll('_', ' ')}.</p>
            )}
            <details className="text-xs"><summary className="cursor-pointer">Score details</summary>
              <p className="mt-2">{readiness.explanation}</p>
            </details>
          </div>
        )}
      </div>

      {/* Category & Status Filters */}
      {overview && (
        <div className="rounded-lg p-4 space-y-3 tm-surface">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap gap-1.5">
              <button
                type="button"
                onClick={() => setCategoryFilter('')}
                className="px-2.5 py-1 rounded text-[11px] font-semibold cursor-pointer"
                style={
                  !categoryFilter
                    ? { backgroundColor: 'var(--accent-secondary)', color: 'var(--accent-secondary-contrast)' }
                    : { backgroundColor: 'var(--bg-elevated)', color: 'var(--text-secondary)' }
                }
              >
                All Categories ({Object.values(overview.by_category).reduce((a, b) => a + b, 0)})
              </button>
              {Object.entries(overview.by_category).map(([cat, cnt]) => (
                <button
                  key={cat}
                  type="button"
                  onClick={() => setCategoryFilter(categoryFilter === cat ? '' : cat)}
                  className="px-2.5 py-1 rounded text-[11px] font-medium cursor-pointer"
                  style={
                    categoryFilter === cat
                      ? { backgroundColor: 'var(--accent-primary)', color: 'var(--accent-primary-contrast)' }
                      : { backgroundColor: 'var(--bg-elevated)', color: 'var(--text-secondary)' }
                  }
                >
                  {cat.replace(/_/g, ' ')} ({cnt})
                </button>
              ))}
            </div>

            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="px-2.5 py-1.5 text-xs rounded tm-input"
              aria-label="Filter gap resolution status"
            >
              <option value="">All Resolution Statuses</option>
              {GAP_STATUS_OPTIONS.map((st) => (
                <option key={st} value={st}>
                  {st.replace(/_/g, ' ')} ({overview.by_status[st] || 0})
                </option>
              ))}
            </select>
          </div>
        </div>
      )}

      {/* Gap Cards */}
      {loading ? (
        <div className="rounded-lg p-8 text-center text-sm tm-surface" style={{ color: 'var(--text-secondary)' }}>
          Evaluating evidence completeness across sources...
        </div>
      ) : !overview || pagedGaps.length === 0 ? (
        <div className="rounded-lg p-8 text-center text-sm tm-surface" style={{ color: 'var(--text-muted)' }}>
          No evidence gaps match the current filter. Upload evidence and run AI analysis to inspect completeness.
        </div>
      ) : (
        <div className="space-y-4">
          {pagedGaps.map((gap) => (
            <div key={gap.id} className="rounded-lg p-5 space-y-3 tm-surface">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs" style={{ color: 'var(--text-muted)' }}>{gap.id}</span>
                    <StatusBadge value={gap.severity} />
                    <StatusBadge value={gap.resolution_status} />
                    <span className="px-2 py-0.5 rounded text-[11px] tm-elevated">
                      {gap.gap_category.replace(/_/g, ' ')}
                    </span>
                  </div>
                  <h2 className="text-sm font-semibold flex items-center gap-2">
                    <FileWarning className="w-4 h-4 shrink-0" style={{ color: 'var(--status-warning)' }} />
                    {gap.title}
                  </h2>
                </div>
                <span className="text-[11px] font-mono px-2 py-0.5 rounded tm-elevated">
                  Conf: {gap.confidence_indicator.toFixed(2)}
                </span>
              </div>

              <p className="text-xs leading-relaxed" style={{ color: 'var(--text-primary)' }}>{gap.description}</p>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
                <div className="p-2.5 rounded tm-elevated space-y-1">
                  <div><strong>Expected Evidence:</strong> {gap.expected_evidence_type}</div>
                  <div><strong>Detection Logic:</strong> {gap.detection_method}</div>
                  <div style={{ color: 'var(--text-muted)' }}><strong>Uncertainty:</strong> {gap.uncertainty_note}</div>
                </div>
                <div className="p-2.5 rounded tm-elevated space-y-1.5">
                  <div className="font-semibold" style={{ color: 'var(--text-secondary)' }}>
                    {gap.supporting_sources_json.length ? `Supporting Source References (${gap.supporting_sources_json.length})` : 'Related records'}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {!gap.supporting_sources_json.length && (
                      <span className="break-all">{gap.related_record_ids_json?.join(', ') || 'Coverage check across all uploaded records'}</span>
                    )}
                    {gap.supporting_sources_json.map((sr, i) => (
                      <button
                        key={i}
                        type="button"
                        onClick={() => openEvidenceViewer(sr.evidence_id, sr.location, sr.record_id)}
                        className="inline-flex items-center gap-1 px-2 py-1 rounded text-[11px] tm-surface hover:underline cursor-pointer"
                        style={{ color: 'var(--accent-secondary)' }}
                      >
                        <Eye className="w-3 h-3" />
                        {sr.source_filename} ({sr.location})
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              {/* Investigator Review Action Row */}
              <div className="flex flex-wrap items-center gap-2 pt-2 border-t" style={{ borderColor: 'var(--border-subtle)' }}>
                <select
                  value={statusDraft[gap.id] || gap.resolution_status}
                  onChange={(e) =>
                    setStatusDraft((prev) => ({
                      ...prev,
                      [gap.id]: e.target.value as (typeof GAP_STATUS_OPTIONS)[number],
                    }))
                  }
                  className="px-2.5 py-1.5 text-xs rounded tm-input"
                  aria-label={`Status for ${gap.id}`}
                >
                  {GAP_STATUS_OPTIONS.map((st) => (
                    <option key={st} value={st}>{st.replace(/_/g, ' ')}</option>
                  ))}
                </select>
                <input
                  type="text"
                  value={notesDraft[gap.id] || ''}
                  onChange={(e) => setNotesDraft((prev) => ({ ...prev, [gap.id]: e.target.value }))}
                  placeholder="Document explanation, external verification ticket, or follow-up steps..."
                  className="flex-1 min-w-[200px] px-2.5 py-1.5 text-xs rounded tm-input"
                />
                <button
                  type="button"
                  onClick={() => handleSaveGapDecision(gap.id)}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded text-xs font-semibold cursor-pointer tm-btn-champagne"
                >
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  Save Gap Status
                </button>
              </div>
            </div>
          ))}

          <PaginationBar
            page={page}
            pageSize={pageSize}
            totalItems={overview.gaps.length}
            onPageChange={setPage}
          />
        </div>
      )}

      {/* Gap Resolution History */}
      {overview && overview.history.length > 0 && (
        <div className="rounded-lg p-5 space-y-2.5 tm-surface">
          <h2 className="text-sm font-semibold flex items-center gap-2">
            <History className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
            Gap Resolution History ({overview.history.length})
          </h2>
          <div className="space-y-2 max-h-60 overflow-y-auto">
            {overview.history.map((h) => (
              <div key={h.id} className="p-2.5 rounded tm-elevated text-xs flex flex-wrap justify-between gap-2">
                <div>
                  <span className="font-mono">{h.gap_id}</span>: {h.previous_status} → <strong>{h.new_status}</strong>
                  {h.notes && <span style={{ color: 'var(--text-secondary)' }}> — {h.notes}</span>}
                </div>
                <span className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                  {h.reviewer} · {apiTime(h.created_at).toLocaleString(undefined, { timeZoneName: 'short' })}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
