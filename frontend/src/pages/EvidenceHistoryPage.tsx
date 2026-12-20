import { apiTime } from '../lib/apiTime';
import React, { useCallback, useEffect, useState } from 'react';
import { ShieldCheck, RefreshCw, History, Info } from 'lucide-react';
import { api } from '../api/client';
import { useWorkspace } from '../context/WorkspaceContext';
import { StatusBadge } from '../components/StatusBadge';
import type { ProvenanceOverview } from '../types/api';

export const EvidenceHistoryPage: React.FC = () => {
  const { activeInvestigationId, notify } = useWorkspace();
  const [data, setData] = useState<ProvenanceOverview | null>(null);
  const [selectedEvidenceId, setSelectedEvidenceId] = useState('');
  const [loading, setLoading] = useState(false);
  const [verifyingId, setVerifyingId] = useState<string | null>(null);

  const loadProvenance = useCallback(async () => {
    if (!activeInvestigationId) {
      setData(null);
      return;
    }
    setLoading(true);
    try {
      const res = await api.getProvenance(activeInvestigationId, selectedEvidenceId || undefined);
      setData(res);
    } catch (err) {
      notify('error', `Failed to load evidence history: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setLoading(false);
    }
  }, [activeInvestigationId, notify, selectedEvidenceId]);

  useEffect(() => {
    void loadProvenance();
  }, [loadProvenance]);

  const handleReverify = async (evidenceId: string) => {
    setVerifyingId(evidenceId);
    try {
      const res = await api.reverifyProvenance(evidenceId);
      notify('success', `SHA-256 re-verification for ${evidenceId}: ${res.integrity_verified ? 'VERIFIED' : 'MISMATCH'}`);
      await loadProvenance();
    } catch (err) {
      notify('error', `Re-verification failed: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setVerifyingId(null);
    }
  };

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Evidence History & Provenance Log</h1>
        <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
          Application-level tracking of evidence upload, SHA-256 recording, working-copy creation, extraction, analysis, verification, and dossier export.
        </p>
      </div>

      <div className="rounded-lg p-4 tm-surface flex items-start gap-3">
        <Info className="w-5 h-5 shrink-0 mt-0.5" style={{ color: 'var(--accent-primary)' }} />
        <div className="text-xs space-y-1">
          <div className="font-semibold">Application-Level Working Log Notice</div>
          <p style={{ color: 'var(--text-secondary)' }}>
            {data?.disclaimer ||
              'This provenance view records application-level handling steps and SHA-256 integrity checks within TraceMind AI and does not constitute a certified legal chain of custody.'}
          </p>
        </div>
      </div>

      {/* SHA-256 Re-verification Cards (Mobile/Tablet < 1024px) & Table (Desktop >= 1024px) */}
      {data && data.integrity_summary.length > 0 && (
        <div className="rounded-lg p-4 sm:p-5 space-y-3 tm-surface">
          <h2 className="text-sm font-semibold flex items-center gap-2">
            <ShieldCheck className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
            SHA-256 Integrity Verification Summary ({data.integrity_summary.length} file(s))
          </h2>
          <div className="lg:hidden space-y-2.5">
            {data.integrity_summary.map((item) => (
              <div key={item.evidence_id} className="p-3 rounded-md tm-elevated space-y-2 text-xs">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="font-semibold truncate">{item.original_filename}</div>
                    <div className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {item.evidence_id}
                    </div>
                  </div>
                  <StatusBadge value={item.integrity_verified ? 'VERIFIED' : 'DISCREPANCY_FLAGGED'} />
                </div>
                <div className="font-mono text-[11px] break-all" style={{ color: 'var(--text-muted)' }}>
                  SHA-256: {item.stored_sha256}
                </div>
                <button
                  type="button"
                  onClick={() => handleReverify(item.evidence_id)}
                  disabled={verifyingId === item.evidence_id}
                  className="w-full inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded text-xs font-semibold tm-btn-glass tm-touch cursor-pointer"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${verifyingId === item.evidence_id ? 'animate-spin' : ''}`} />
                  Re-verify SHA-256
                </button>
              </div>
            ))}
          </div>
          <div className="hidden lg:block overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="text-left border-b" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-secondary)' }}>
                  <th className="py-2 pr-3">Evidence ID</th>
                  <th className="py-2 pr-3">Filename</th>
                  <th className="py-2 pr-3">Expected SHA-256</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2">Action</th>
                </tr>
              </thead>
              <tbody>
                {data.integrity_summary.map((item) => (
                  <tr key={item.evidence_id} className="border-b" style={{ borderColor: 'var(--border-subtle)' }}>
                    <td className="py-2 pr-3 font-mono">{item.evidence_id}</td>
                    <td className="py-2 pr-3 font-medium">{item.original_filename}</td>
                    <td className="py-2 pr-3 font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {item.stored_sha256.slice(0, 20)}...
                    </td>
                    <td className="py-2 pr-3">
                      <StatusBadge value={item.integrity_verified ? 'VERIFIED' : 'DISCREPANCY_FLAGGED'} />
                    </td>
                    <td className="py-2">
                      <button
                        type="button"
                        onClick={() => handleReverify(item.evidence_id)}
                        disabled={verifyingId === item.evidence_id}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded text-[11px] font-semibold tm-btn-glass cursor-pointer"
                      >
                        <RefreshCw className={`w-3 h-3 ${verifyingId === item.evidence_id ? 'animate-spin' : ''}`} />
                        Re-verify SHA-256
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Chronological Provenance Events */}
      <div className="rounded-lg p-5 space-y-3 tm-surface">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold flex items-center gap-2">
            <History className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
            Provenance Timeline ({data?.events.length || 0} events)
          </h2>
          {data && (
            <select
              value={selectedEvidenceId}
              onChange={(e) => setSelectedEvidenceId(e.target.value)}
              className="w-full sm:w-auto max-w-full px-2.5 py-1.5 text-xs rounded tm-input"
              aria-label="Filter provenance by evidence file"
            >
              <option value="">All Evidence Items</option>
              {data.integrity_summary.map((item) => (
                <option key={item.evidence_id} value={item.evidence_id}>
                  {item.original_filename} ({item.evidence_id})
                </option>
              ))}
            </select>
          )}
        </div>

        {loading ? (
          <p className="text-xs py-6 text-center" style={{ color: 'var(--text-secondary)' }}>Loading provenance log...</p>
        ) : !data || data.events.length === 0 ? (
          <p className="text-xs py-6 text-center" style={{ color: 'var(--text-muted)' }}>No provenance events recorded yet.</p>
        ) : (
          <div className="space-y-2 max-h-[480px] overflow-y-auto">
            {data.events.map((ev) => (
              <div key={ev.id} className="p-3 rounded tm-elevated text-xs flex flex-wrap justify-between gap-2">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>{ev.id}</span>
                    <StatusBadge value={ev.action_type === 'FINDING_VERIFIED' ? String(ev.details_json?.new_status || 'FINDING_REVIEWED') : ev.action_type} />
                    {ev.evidence_id && <span className="font-mono text-[11px]">{ev.evidence_id}</span>}
                    {ev.action_type !== 'REPORT_GENERATED' && ev.integrity_status !== 'N/A' && <StatusBadge value={ev.integrity_status} />}
                  </div>
                  <div className="font-medium [overflow-wrap:anywhere]">{ev.title}</div>
                  {ev.sha256_hash && (
                    <div className="font-mono text-[10px]" style={{ color: 'var(--text-muted)' }}>
                      SHA-256: {ev.sha256_hash}
                    </div>
                  )}
                </div>
                <div className="text-[11px] text-right" style={{ color: 'var(--text-muted)' }}>
                  <div>{ev.actor}</div>
                  <div>{apiTime(ev.created_at).toLocaleString(undefined, { timeZoneName: 'short' })}</div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
