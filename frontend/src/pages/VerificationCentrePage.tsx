import { apiTime } from '../lib/apiTime';
import React, { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { CheckCircle2, XCircle, HelpCircle, Eye, History, ShieldCheck, Layers } from 'lucide-react';
import { api, ApiError } from '../api/client';
import { IpdrAnalysisViews } from '../components/IpdrAnalysisViews';
import { useWorkspace } from '../context/WorkspaceContext';
import { PaginationBar } from '../components/PaginationBar';
import { StatusBadge } from '../components/StatusBadge';
import type { ECVEFinding, FindingGroup, VerificationOverview, IpdrAnalysis } from '../types/api';

export const VerificationCentrePage: React.FC = () => {
  const { userProfile, activeInvestigationId, refreshInvestigations, openEvidenceViewer, notify } = useWorkspace();
  const [searchParams] = useSearchParams();
  const [data, setData] = useState<VerificationOverview | null>(null);
  const [ipdr, setIpdr] = useState<{ investigationId: string; analysis: IpdrAnalysis } | null>(null);
  const [groups, setGroups] = useState<FindingGroup[]>([]);
  const [loading, setLoading] = useState(false);
  const [activeTab, setActiveTab] = useState<'EXPLAINED' | 'OBSERVED_FACT' | 'CORRELATED_FINDING' | 'INVESTIGATIVE_HYPOTHESIS' | 'GROUPS' | 'AUDIT'>('CORRELATED_FINDING');
  const [statusFilter, setStatusFilter] = useState(() => (searchParams.get('status') || '').toUpperCase());
  const [notesDraft, setNotesDraft] = useState<Record<string, string>>({});
  const defaultReviewerIdentity =
    (userProfile?.display_name && userProfile.display_name !== 'Lead Investigator'
      ? userProfile.display_name
      : userProfile?.email) || '';
  const [reviewerName, setReviewerName] = useState(defaultReviewerIdentity);
  const [page, setPage] = useState(1);
  const pageSize = 10;

  useEffect(() => {
    const resolved =
      (userProfile?.display_name && userProfile.display_name !== 'Lead Investigator'
        ? userProfile.display_name
        : userProfile?.email) || '';
    if (resolved) {
      setReviewerName(resolved);
    }
  }, [userProfile?.display_name, userProfile?.email]);

  const loadVerification = useCallback(async () => {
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
      const [res, grpRes] = await Promise.all([
        api.getVerification(activeInvestigationId, statusFilter || undefined),
        api.getFindingGroups(activeInvestigationId),
      ]);
      setData(res);
      setGroups(grpRes);
      const initialNotes: Record<string, string> = {};
      [...res.observed_facts, ...res.correlated_findings, ...res.investigative_hypotheses].forEach((f) => {
        initialNotes[f.id] = f.reviewer_notes || '';
      });
      setNotesDraft(initialNotes);
    } catch (err) {
      notify('error', `Failed to load ECVE findings: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setLoading(false);
    }
  }, [activeInvestigationId, notify, statusFilter]);

  useEffect(() => {
    void loadVerification();
  }, [loadVerification]);

  const submitReview = async (
    findingId: string,
    reviewStatus: 'ACCEPTED' | 'REJECTED' | 'INCONCLUSIVE'
  ) => {
    try {
      await api.reviewFinding(findingId, {
        review_status: reviewStatus,
        reviewer_notes: notesDraft[findingId] || '',
        reviewer: reviewerName.trim() || defaultReviewerIdentity || 'Local Investigator',
        target_type: 'ECVE_FINDING',
      });
      notify('success', `Finding ${findingId} marked ${reviewStatus} and logged to audit trail.`);
      await loadVerification();
      await refreshInvestigations();
    } catch (err) {
      notify('error', `Review failed: ${err instanceof Error ? err.message : 'Error'}`);
    }
  };

  const toggleGroupCollapse = async (groupId: string) => {
    try {
      const updated = await api.toggleFindingGroup(groupId);
      setGroups((prev) => prev.map((g) => (g.id === groupId ? updated : g)));
    } catch (err) {
      notify('error', `Failed to toggle group: ${err instanceof Error ? err.message : 'Error'}`);
    }
  };

  const renderFindingList = (items: ECVEFinding[]) => {
    if (items.length === 0) {
      return (
        <div className="rounded-lg p-8 text-center text-sm tm-surface" style={{ color: 'var(--text-muted)' }}>
          No findings in this ECVE tier match the selected review filter.
        </div>
      );
    }
    return (
      <div className="space-y-4">
        {items.slice((page - 1) * pageSize, page * pageSize).map((f) => (
          <div key={f.id} className="rounded-lg p-5 space-y-3 tm-surface">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-xs" style={{ color: 'var(--text-muted)' }}>{f.id}</span>
                  <StatusBadge value={f.ecve_level} />
                  {f.score_breakdown_json?.label === 'explained' && f.review_status === 'PENDING'
                    ? <span className="text-xs">Explained by context · Optional review</span>
                    : <StatusBadge value={f.review_status} />}
                  <span className="text-[11px] px-2 py-0.5 rounded tm-elevated">
                    {f.uncertainty_indicator.replace(/_/g, ' ')}
                  </span>
                  {f.score_breakdown_json?.rule ? <span className="text-xs font-semibold">Rule {String(f.score_breakdown_json.rule)}</span> : f.algorithmic_score !== null && (
                    <span
                      className="text-[11px] font-mono px-2 py-0.5 rounded"
                      style={{
                        backgroundColor:
                          f.score_breakdown_json?.correlation_strength === 'WEAK_SINGLE_SIGNAL'
                            ? 'var(--status-warning-bg)'
                            : 'var(--accent-primary-soft)',
                        color:
                          f.score_breakdown_json?.correlation_strength === 'WEAK_SINGLE_SIGNAL'
                            ? 'var(--status-warning)'
                            : 'var(--accent-primary)',
                        border: `1px solid ${
                          f.score_breakdown_json?.correlation_strength === 'WEAK_SINGLE_SIGNAL'
                            ? 'var(--status-warning-border)'
                            : 'var(--accent-primary-border)'
                        }`,
                      }}
                    >
                      {f.score_breakdown_json?.correlation_strength === 'WEAK_SINGLE_SIGNAL'
                        ? `Weak Signal Overlap S=${f.algorithmic_score.toFixed(2)}`
                        : `Algorithmic Overlap S=${f.algorithmic_score.toFixed(2)}`}
                    </span>
                  )}
                </div>
                <h3 className="text-base font-semibold mt-1.5">{f.title}</h3>
              </div>
              <div className="text-right text-[11px]" style={{ color: 'var(--text-muted)' }}>
                <div>Source: {f.source_filename}</div>
                <div>Ref: {f.page_or_timestamp}</div>
              </div>
            </div>

            <p className="text-xs leading-relaxed p-3 rounded tm-elevated" style={{ color: 'var(--text-primary)' }}>
              {f.extracted_information}
            </p>

            <div className="text-xs flex flex-wrap items-center gap-3" style={{ color: 'var(--text-secondary)' }}>
              <span><strong>Methodology:</strong> {f.matching_methodology}</span>
              {f.reviewed_at && (
                <span><strong>Last Reviewed:</strong> {apiTime(f.reviewed_at).toLocaleString(undefined, { timeZoneName: 'short' })}</span>
              )}
            </div>

            <details>
              <summary className="cursor-pointer text-xs">{f.supporting_records_json.length} supporting {f.supporting_records_json.length === 1 ? 'event' : 'events'}</summary>
              <div className="flex flex-wrap gap-2 mt-2">
              {f.supporting_records_json.map((sr, idx) => (
                <button
                  key={idx}
                  onClick={() => openEvidenceViewer(sr.evidence_id, sr.location, sr.record_id)}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-medium tm-elevated cursor-pointer"
                >
                  <Eye className="w-3.5 h-3.5" style={{ color: 'var(--accent-secondary)' }} />
                  Inspect {sr.source_filename} ({sr.location})
                </button>
              ))}
            </div>
            </details>

            <div className="pt-3 border-t flex flex-col sm:flex-row gap-3" style={{ borderColor: 'var(--border-subtle)' }}>
              <input
                type="text"
                value={notesDraft[f.id] ?? ''}
                onChange={(e) => setNotesDraft((prev) => ({ ...prev, [f.id]: e.target.value }))}
                placeholder="Add investigator verification notes..."
                className="flex-1 px-3 py-1.5 text-xs rounded-md tm-input"
              />
              <div className="flex flex-wrap gap-1.5">
                <button
                  onClick={() => void submitReview(f.id, 'ACCEPTED')}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded text-xs font-semibold tm-touch cursor-pointer tm-btn-champagne"
                >
                  <CheckCircle2 className="w-3.5 h-3.5" /> Accept
                </button>
                <button
                  onClick={() => void submitReview(f.id, 'INCONCLUSIVE')}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded text-xs font-semibold tm-btn-glass tm-touch cursor-pointer"
                >
                  <HelpCircle className="w-3.5 h-3.5" /> Inconclusive
                </button>
                <button
                  onClick={() => void submitReview(f.id, 'REJECTED')}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded text-xs font-semibold tm-touch cursor-pointer"
                  style={{
                    backgroundColor: 'var(--status-critical-bg)',
                    color: 'var(--status-critical)',
                    border: '1px solid var(--status-critical-border)',
                  }}
                >
                  <XCircle className="w-3.5 h-3.5" /> Reject
                </button>
              </div>
            </div>
          </div>
        ))}
        <PaginationBar page={page} pageSize={pageSize} totalItems={items.length} onPageChange={setPage} />
      </div>
    );
  };

  const explained = data?.observed_facts.filter(f => f.score_breakdown_json?.label === 'explained') ?? [];
  const facts = data?.observed_facts.filter(f => f.score_breakdown_json?.label !== 'explained') ?? [];
  if (ipdr?.investigationId === activeInvestigationId) return <IpdrAnalysisViews investigationId={activeInvestigationId} analysis={ipdr.analysis} view="verification" />;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight flex items-center gap-2">
            <ShieldCheck className="w-5 h-5" style={{ color: 'var(--accent-secondary)' }} />
            ECVE — Evidence Confidence & Verification Centre
          </h1>
          <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
            Separates directly observed facts, algorithmic correlations, and investigative hypotheses.
            Algorithmic scores measure signal overlap, never probability of guilt or factual truth.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            value={reviewerName}
            onChange={(e) => setReviewerName(e.target.value)}
            placeholder="Reviewer Name"
            className="px-3 py-1.5 text-xs rounded-md w-44 tm-input"
            aria-label="Reviewer Name"
          />
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="px-3 py-1.5 text-xs rounded-md tm-input"
            aria-label="Filter by review status"
          >
            <option value="">All Review Statuses</option>
            <option value="PENDING">Pending</option>
            <option value="ACCEPTED">Accepted</option>
            <option value="INCONCLUSIVE">Inconclusive</option>
            <option value="REJECTED">Rejected</option>
          </select>
        </div>
      </div>

      <div className="flex flex-wrap gap-2 border-b pb-2.5" style={{ borderColor: 'var(--border-subtle)' }}>
        {[
          { key: 'OBSERVED_FACT' as const, label: `Level 1: Observed Facts (${facts.length})` },
          ...(explained.length ? [{ key: 'EXPLAINED' as const, label: `Explained by context (${explained.length})` }] : []),
          { key: 'CORRELATED_FINDING' as const, label: `Level 2: Correlated Findings (${data?.correlated_findings.length ?? 0})` },
          { key: 'INVESTIGATIVE_HYPOTHESIS' as const, label: `Level 3: Investigative Hypotheses (${data?.investigative_hypotheses.length ?? 0})` },
          { key: 'GROUPS' as const, label: `Deduplicated Groups (${groups.length})` },
          { key: 'AUDIT' as const, label: `Review Audit Log (${data?.audit_logs.length ?? 0})` },
        ].map((tab) => (
          <button
            key={tab.key}
            onClick={() => {
              setActiveTab(tab.key);
              setPage(1);
            }}
            className="px-3.5 py-2 rounded-md text-xs font-semibold transition-colors whitespace-nowrap shrink-0 tm-touch cursor-pointer"
            style={{
              backgroundColor: activeTab === tab.key ? 'var(--accent-primary)' : 'var(--bg-surface)',
              color: activeTab === tab.key ? 'var(--accent-primary-contrast)' : 'var(--text-secondary)',
              border: '1px solid var(--border-subtle)',
            }}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {loading && <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>Loading verification queue...</p>}

      {!loading && data && activeTab === 'OBSERVED_FACT' && renderFindingList(facts)}
      {!loading && data && activeTab === 'EXPLAINED' && renderFindingList(explained)}
      {!loading && data && activeTab === 'CORRELATED_FINDING' && renderFindingList(data.correlated_findings)}
      {!loading && data && activeTab === 'INVESTIGATIVE_HYPOTHESIS' && renderFindingList(data.investigative_hypotheses)}

      {!loading && data && activeTab === 'GROUPS' && (
        <div className="space-y-4">
          {groups.length === 0 ? (
            <div className="rounded-lg p-8 text-center text-sm tm-surface" style={{ color: 'var(--text-muted)' }}>
              No duplicate or overlapping findings required grouping in this investigation.
            </div>
          ) : (
            groups.map((grp) => (
              <div key={grp.id} className="rounded-lg p-5 space-y-3 tm-surface">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs" style={{ color: 'var(--text-muted)' }}>{grp.id}</span>
                      <StatusBadge value={grp.group_type} />
                      <StatusBadge value={grp.review_status} />
                      <span className="text-[11px] font-mono px-2 py-0.5 rounded tm-elevated">
                        {grp.member_finding_ids_json.length} grouped IDs
                      </span>
                    </div>
                    <h3 className="text-sm font-semibold mt-1 flex items-center gap-2">
                      <Layers className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
                      {grp.title}
                    </h3>
                  </div>
                  <button
                    type="button"
                    onClick={() => void toggleGroupCollapse(grp.id)}
                    className="px-3 py-1 rounded text-xs font-medium tm-elevated cursor-pointer"
                  >
                    {grp.is_collapsed ? 'Expand Member IDs' : 'Collapse Group'}
                  </button>
                </div>
                <p className="text-xs" style={{ color: 'var(--text-secondary)' }}>{grp.summary}</p>
                <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                  <strong>Deduplication Reason:</strong> {grp.dedup_reason}
                </div>
                {!grp.is_collapsed && (
                  <div className="p-3 rounded tm-elevated space-y-2 text-xs">
                    <div className="font-semibold">Preserved Original Finding IDs:</div>
                    <div className="flex flex-wrap gap-1.5">
                      {grp.member_finding_ids_json.map((mid) => (
                        <span key={mid} className="font-mono px-2 py-0.5 rounded tm-surface">{mid}</span>
                      ))}
                    </div>
                    <div className="font-semibold pt-1">All Supporting Sources:</div>
                    <div className="flex flex-wrap gap-2">
                      {grp.supporting_records_json.map((sr, i) => (
                        <button
                          key={i}
                          type="button"
                          onClick={() => openEvidenceViewer(sr.evidence_id, sr.location, sr.record_id)}
                          className="px-2 py-1 rounded tm-surface hover:underline cursor-pointer"
                          style={{ color: 'var(--accent-secondary)' }}
                        >
                          {sr.source_filename} ({sr.location})
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            ))
          )}
        </div>
      )}

      {!loading && data && activeTab === 'AUDIT' && (
        <div className="rounded-lg overflow-hidden tm-surface">
          <div className="px-4 py-3 border-b flex items-center gap-2 text-xs font-semibold tm-elevated" style={{ borderColor: 'var(--border-subtle)' }}>
            <History className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
            Human Verification Audit Trail
          </div>
          <div className="md:hidden p-3 space-y-2.5">
            {data.audit_logs.map((log) => (
              <div key={log.id} className="p-3 rounded-md tm-elevated space-y-1.5 text-xs">
                <div className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                  {apiTime(log.created_at).toISOString().replace('T', ' ').slice(0, 19)} UTC
                </div>
                <div className="font-mono font-semibold">{log.target_id} ({log.target_type})</div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <StatusBadge value={log.previous_status} /> → <StatusBadge value={log.new_status} />
                </div>
                <div>Reviewer: {log.reviewer}</div>
                {log.notes && <div style={{ color: 'var(--text-secondary)' }}>{log.notes}</div>}
              </div>
            ))}
            {data.audit_logs.length === 0 && (
              <div className="py-6 text-center text-xs" style={{ color: 'var(--text-muted)' }}>
                No verification decisions recorded yet.
              </div>
            )}
          </div>
          <div className="hidden md:block overflow-x-auto">
            <table className="w-full text-xs">
              <thead style={{ color: 'var(--text-muted)', borderBottom: '1px solid var(--border-subtle)' }}>
                <tr>
                  <th className="text-left px-4 py-2.5">Timestamp (UTC)</th>
                  <th className="text-left px-3 py-2.5">Target</th>
                  <th className="text-left px-3 py-2.5">Transition</th>
                  <th className="text-left px-3 py-2.5">Reviewer</th>
                  <th className="text-left px-4 py-2.5">Notes</th>
                </tr>
              </thead>
              <tbody className="divide-y" style={{ borderColor: 'var(--border-subtle)' }}>
                {data.audit_logs.map((log) => (
                  <tr key={log.id}>
                    <td className="px-4 py-2.5 font-mono" style={{ color: 'var(--text-secondary)' }}>
                      {apiTime(log.created_at).toISOString().replace('T', ' ').slice(0, 19)} UTC
                    </td>
                    <td className="px-3 py-2.5 font-mono">
                      {log.target_id} ({log.target_type})
                    </td>
                    <td className="px-3 py-2.5 flex items-center gap-1.5">
                      <StatusBadge value={log.previous_status} /> → <StatusBadge value={log.new_status} />
                    </td>
                    <td className="px-3 py-2.5">{log.reviewer}</td>
                    <td className="px-4 py-2.5" style={{ color: 'var(--text-secondary)' }}>{log.notes || '—'}</td>
                  </tr>
                ))}
                {data.audit_logs.length === 0 && (
                  <tr>
                    <td colSpan={5} className="px-4 py-8 text-center" style={{ color: 'var(--text-muted)' }}>
                      No verification decisions recorded yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
};
