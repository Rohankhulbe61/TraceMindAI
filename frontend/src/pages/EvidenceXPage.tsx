import { SourceReplay } from '../components/SourceReplay';
import React, { useCallback, useEffect, useState } from 'react';
import { Scale, Eye, Check, X, HelpCircle } from 'lucide-react';
import { api, ApiError } from '../api/client';
import { IpdrAnalysisViews } from '../components/IpdrAnalysisViews';
import { useWorkspace } from '../context/WorkspaceContext';
import { ContradictionReplay } from '../components/ContradictionReplay';
import { PaginationBar } from '../components/PaginationBar';
import { StatusBadge } from '../components/StatusBadge';
import type { ConsistencyResponse, IpdrAnalysis } from '../types/api';

export const EvidenceXPage: React.FC = () => {
  const { activeInvestigationId, userProfile, openEvidenceViewer, notify } = useWorkspace();
  const [data, setData] = useState<ConsistencyResponse | null>(null);
  const [ipdr, setIpdr] = useState<{ investigationId: string; analysis: IpdrAnalysis } | null>(null);
  const [loading, setLoading] = useState(false);
  const [typeFilter, setTypeFilter] = useState('');
  const [severityFilter, setSeverityFilter] = useState('');
  const [notesDraft, setNotesDraft] = useState<Record<string, string>>({});
  const [page, setPage] = useState(1);
  const pageSize = 10;

  const loadConsistency = useCallback(async () => {
    if (!activeInvestigationId) {
      setData(null);
      setIpdr(null);
      return;
    }
    setLoading(true);
    try {
      try {
        setIpdr({ investigationId: activeInvestigationId, analysis: await api.getIpdr(activeInvestigationId) });
        return;
      } catch (err) {
        if (!(err instanceof ApiError) || err.status !== 404) throw err;
        setIpdr(null);
      }
      const res = await api.getConsistency(activeInvestigationId, {
        inconsistency_type: typeFilter || undefined,
        severity: severityFilter || undefined,
      });
      setData(res);
      setPage(1);
      const initialNotes: Record<string, string> = {};
      res.findings.forEach((f) => {
        initialNotes[f.id] = f.reviewer_notes || '';
      });
      setNotesDraft(initialNotes);
    } catch (err) {
      notify('error', `Failed to load consistency findings: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setLoading(false);
    }
  }, [activeInvestigationId, notify, severityFilter, typeFilter]);

  useEffect(() => {
    void loadConsistency();
  }, [loadConsistency]);

  const [saving, setSaving] = useState<Set<string>>(new Set());

  const handleQuickReview = async (
    findingId: string,
    status: 'ACCEPTED' | 'REJECTED' | 'INCONCLUSIVE'
  ) => {
    if (saving.has(findingId)) return;
    setSaving(previous => new Set(previous).add(findingId));
    const reviewerIdentity =
      (userProfile?.display_name && userProfile.display_name !== 'Lead Investigator'
        ? userProfile.display_name
        : userProfile?.email) || 'Local Investigator';
    try {
      await api.reviewFinding(findingId, {
        review_status: status,
        reviewer_notes: (notesDraft[findingId] || '').trim() || `Reviewed from EvidenceX comparison view as ${status}`,
        reviewer: reviewerIdentity,
        target_type: 'CONSISTENCY_FINDING',
      });
      notify('success', `Marked inconsistency ${findingId} as ${status}.`);
      await loadConsistency();
    } catch (err) {
      notify('error', `Review update failed: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setSaving(previous => {
        const next = new Set(previous);
        next.delete(findingId);
        return next;
      });
    }
  };

  if (ipdr?.investigationId === activeInvestigationId) return <IpdrAnalysisViews investigationId={activeInvestigationId} analysis={ipdr.analysis} view="consistency" />;

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">EvidenceX — Consistency Analysis</h1>
        <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
          Side-by-side comparison of conflicting transaction details, timestamps, entities, metadata, and missing records.
          Flags require human investigation and never assert fraud or tampering.
        </p>
      </div>

      <div className="rounded-lg p-3.5 flex flex-wrap items-center justify-between gap-3 tm-surface">
        <div className="flex flex-wrap gap-2 text-xs">
          {data &&
            Object.entries(data.by_type).map(([k, count]) => (
              <span key={k} className="px-2.5 py-1 rounded tm-elevated font-medium">
                {k.replace(/_/g, ' ')}: <strong>{count}</strong>
              </span>
            ))}
        </div>

        <div className="flex flex-wrap gap-2">
          <select
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value)}
            className="px-3 py-1.5 text-sm rounded-md tm-input"
            aria-label="Filter inconsistency category"
          >
            <option value="">All Categories</option>
            <option value="TRANSACTION_MISMATCH">Transaction Mismatch</option>
            <option value="TIMESTAMP_MISMATCH">Timestamp Mismatch</option>
            <option value="ENTITY_MISMATCH">Entity Mismatch</option>
            <option value="METADATA_DISCREPANCY">Metadata Discrepancy</option>
            <option value="MISSING_INFORMATION">Missing Information</option>
            <option value="CONFLICTING_STATEMENTS">Conflicting Statements</option>
          </select>

          <select
            value={severityFilter}
            onChange={(e) => setSeverityFilter(e.target.value)}
            className="px-3 py-1.5 text-sm rounded-md tm-input"
            aria-label="Filter review priority"
          >
            <option value="">All Review Priorities</option>
            <option value="HIGH">High Priority</option>
            <option value="MEDIUM">Medium Priority</option>
            <option value="LOW">Low Priority</option>
          </select>
        </div>
      </div>

      <div className="space-y-4">
        {loading && <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>Comparing cross-source records...</p>}
        {!loading &&
          data?.findings.slice((page - 1) * pageSize, page * pageSize).map((cf) => (
            <div key={cf.id} className="rounded-lg p-5 space-y-4 tm-surface">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs" style={{ color: 'var(--text-muted)' }}>{cf.id}</span>
                    <StatusBadge value={cf.inconsistency_type} />
                    <StatusBadge value={cf.severity} label={`${cf.severity} PRIORITY`} />
                    <StatusBadge value={cf.resolution_status === 'RESOLVED_BY_CORRECTION' ? 'RESOLVED_BY_CORRECTION' : cf.review_status} />
                  </div>
                  <h2 className="text-base font-semibold mt-1.5 flex flex-wrap items-center gap-2">
                    <Scale
                      className="w-4 h-4 shrink-0"
                      style={{
                        color:
                          cf.severity === 'HIGH'
                            ? 'var(--status-critical)'
                            : cf.severity === 'MEDIUM'
                              ? 'var(--status-warning)'
                              : 'var(--status-verified)',
                      }}
                    />
                    <span className="min-w-0 flex-1">{cf.title.replace(/^RESOLVED_BY_CORRECTION: /, '')}</span>
                    {cf.skew_finding_id && <span className="font-mono text-xs">{cf.skew_finding_id}</span>}
                  </h2>
                </div>

                {cf.resolution_status !== 'RESOLVED_BY_CORRECTION' && <div className="flex flex-wrap gap-1.5">
                  <button
                    disabled={saving.has(cf.id)}
                    onClick={() => void handleQuickReview(cf.id, 'ACCEPTED')}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded text-xs font-medium cursor-pointer"
                    style={{
                      backgroundColor: 'var(--status-verified-bg)',
                      color: 'var(--status-verified)',
                      border: '1px solid var(--status-verified-border)',
                    }}
                  >
                    <Check className="w-3.5 h-3.5" /> Confirm Flag
                  </button>
                  <button
                    disabled={saving.has(cf.id)}
                    onClick={() => void handleQuickReview(cf.id, 'INCONCLUSIVE')}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded text-xs font-medium tm-elevated cursor-pointer"
                  >
                    <HelpCircle className="w-3.5 h-3.5" /> Inconclusive
                  </button>
                  <button
                    disabled={saving.has(cf.id)}
                    onClick={() => void handleQuickReview(cf.id, 'REJECTED')}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded text-xs font-medium cursor-pointer"
                    style={{
                      backgroundColor: 'var(--status-critical-bg)',
                      color: 'var(--status-critical)',
                      border: '1px solid var(--status-critical-border)',
                    }}
                  >
                    <X className="w-3.5 h-3.5" /> Dismiss
                  </button>
                </div>}
              </div>

              {cf.record_a_id && cf.record_a_evidence_id && cf.record_b_id !== cf.record_a_id && (
                <ContradictionReplay key={`${cf.investigation_id}:${cf.id}`} finding={cf} openSource={openEvidenceViewer}
                  review={cf.resolution_status === 'RESOLVED_BY_CORRECTION' ? undefined : {
                    saving: saving.has(cf.id),
                    notes: notesDraft[cf.id] ?? '',
                    edit: notes => setNotesDraft(previous => ({ ...previous, [cf.id]: notes })),
                    submit: status => void handleQuickReview(cf.id, status),
                  }} />
              )}

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="p-3.5 rounded-md tm-elevated space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-1 text-xs [overflow-wrap:anywhere]">
                    <span className="font-semibold">
                      Record A: {cf.record_a_source} ({cf.record_a_location})
                    </span>
                    <button
                      onClick={() =>
                        openEvidenceViewer(cf.record_a_evidence_id, cf.record_a_location, cf.record_a_id)
                      }
                      className="inline-flex items-center gap-1 hover:underline font-medium cursor-pointer"
                      style={{ color: 'var(--accent-secondary)' }}
                    >
                      <Eye className="w-3.5 h-3.5" /> Open Source
                    </button>
                  </div>
                  <p className="text-xs font-mono whitespace-pre-wrap [overflow-wrap:anywhere]" style={{ color: 'var(--text-secondary)' }}>
                    {cf.record_a_summary}
                  </p>
                </div>

                {cf.record_b_source ? (
                  <div className="p-3.5 rounded-md tm-elevated space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-1 text-xs [overflow-wrap:anywhere]">
                      <span className="font-semibold">
                        Record B: {cf.record_b_source} ({cf.record_b_location})
                      </span>
                      {cf.record_b_evidence_id && (
                        <button
                          onClick={() =>
                            openEvidenceViewer(
                              cf.record_b_evidence_id!,
                              cf.record_b_location || undefined,
                              cf.record_b_id || undefined
                            )
                          }
                          className="inline-flex items-center gap-1 hover:underline font-medium cursor-pointer"
                          style={{ color: 'var(--accent-secondary)' }}
                        >
                          <Eye className="w-3.5 h-3.5" /> Open Source
                        </button>
                      )}
                    </div>
                    <p className="text-xs font-mono whitespace-pre-wrap [overflow-wrap:anywhere]" style={{ color: 'var(--text-secondary)' }}>
                      {cf.record_b_summary}
                    </p>
                  </div>
                ) : (
                  <div
                    className="p-3.5 rounded-md border border-dashed flex items-center justify-center text-xs"
                    style={{ borderColor: 'var(--border-strong)', color: 'var(--text-muted)' }}
                  >
                    No corresponding corroborating record found (Missing Information).
                  </div>
                )}
              </div>

              <div
                className="p-3 rounded text-xs space-y-1"
                style={{
                  backgroundColor: 'var(--status-warning-bg)',
                  border: '1px solid var(--status-warning-border)',
                }}
              >
                <div><strong>Explainable Analysis:</strong> {cf.explanation}</div>
                <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                  Methodology: {cf.matching_methodology} | Uncertainty: {cf.uncertainty_indicator}
                </div>
              </div>

              {cf.resolution_status !== 'RESOLVED_BY_CORRECTION' && <div className="pt-1">
                <input
                  type="text"
                  value={notesDraft[cf.id] ?? ''}
                  onChange={(e) => setNotesDraft((prev) => ({ ...prev, [cf.id]: e.target.value }))}
                  placeholder="Add investigator verification notes..."
                  className="w-full px-3 py-1.5 text-xs rounded-md tm-input"
                  aria-label={`Verification notes for ${cf.id}`}
                />
              </div>}
            </div>
          ))}

        {!loading && (!data || data.findings.length === 0) && (
          <div className="rounded-lg p-10 text-center text-sm tm-surface" style={{ color: 'var(--text-muted)' }}>
            No consistency discrepancies detected for the current selection.
            {data && data.investigation_id === activeInvestigationId && !typeFilter && !severityFilter &&
              <SourceReplay key={data.investigation_id} investigationId={data.investigation_id} openSource={openEvidenceViewer} />}
          </div>
        )}
        <PaginationBar
          page={page}
          pageSize={pageSize}
          totalItems={data?.findings.length || 0}
          onPageChange={setPage}
        />
      </div>
    </div>
  );
};
