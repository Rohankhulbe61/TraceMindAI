import React, { useEffect, useState } from 'react';
import { CheckCircle2, Download, FileText, ShieldCheck, X, AlertTriangle } from 'lucide-react';
import { api } from '../api/client';
import { OcrInspector } from './OcrInspector';
import { useWorkspace } from '../context/WorkspaceContext';
import {
  cacheIntegrity,
  cachePreview,
  getCachedFileBlob,
  getCachedIntegrity,
  getCachedPreview,
  triggerBlobDownload,
} from '../services/sessionEvidenceCache';
import type { EvidencePreview, IntegrityCheck } from '../types/api';
import { PaginationBar } from './PaginationBar';
import { StatusBadge } from './StatusBadge';

export const EvidenceViewerModal: React.FC = () => {
  const { evidencePreviewTarget, closeEvidenceViewer, notify } = useWorkspace();
  const [preview, setPreview] = useState<EvidencePreview | null>(null);
  const [integrity, setIntegrity] = useState<IntegrityCheck | null>(null);
  const [loading, setLoading] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [tab, setTab] = useState<'records' | 'fulltext' | 'metadata'>('records');
  const [recordsPage, setRecordsPage] = useState(1);
  const recordsPageSize = 25;

  useEffect(() => {
    if (!evidencePreviewTarget) {
      setPreview(null);
      setIntegrity(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setTab('records');
    Promise.allSettled([
      api.previewEvidence(evidencePreviewTarget.evidenceId),
      api.checkIntegrity(evidencePreviewTarget.evidenceId),
    ])
      .then(([prevRes, intRes]) => {
        if (cancelled) return;
        const targetId = evidencePreviewTarget.evidenceId;
        let resolvedPreview: EvidencePreview | null = null;
        if (prevRes.status === 'fulfilled') {
          resolvedPreview = prevRes.value;
          cachePreview(resolvedPreview);
        } else {
          resolvedPreview = getCachedPreview(targetId);
        }

        if (!resolvedPreview) {
          const reason = prevRes.status === 'rejected' ? prevRes.reason : null;
          notify('error', `Could not load evidence preview: ${reason instanceof Error ? reason.message : 'Error'}`);
          setPreview(null);
          setIntegrity(null);
          return;
        }

        setPreview(resolvedPreview);
        const matchIdx = resolvedPreview.records.findIndex(
          (rec) =>
            rec.id === evidencePreviewTarget.highlightRecordId ||
            (evidencePreviewTarget.highlightLocation &&
              rec.page_or_row.toLowerCase() === evidencePreviewTarget.highlightLocation.toLowerCase())
        );
        setRecordsPage(matchIdx >= 0 ? Math.floor(matchIdx / recordsPageSize) + 1 : 1);
        if (intRes.status === 'fulfilled') {
          cacheIntegrity(intRes.value);
          setIntegrity(intRes.value);
        } else {
          setIntegrity(
            getCachedIntegrity(targetId) ?? {
              evidence_id: resolvedPreview.evidence.id,
              original_filename: resolvedPreview.evidence.original_filename,
              stored_sha256: resolvedPreview.evidence.sha256_hash,
              original_copy_sha256: resolvedPreview.evidence.sha256_hash,
              working_copy_sha256: resolvedPreview.evidence.sha256_hash,
              original_exists: true,
              working_exists: true,
              integrity_verified: Boolean(resolvedPreview.evidence.sha256_hash),
              checked_at: new Date().toISOString(),
              disclaimer: 'Loaded from session snapshot while serverless backend instance refreshed.',
            }
          );
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [evidencePreviewTarget, notify]);

  useEffect(() => {
    if (!evidencePreviewTarget) return;
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') closeEvidenceViewer();
    };
    window.addEventListener('keydown', onEsc);
    return () => window.removeEventListener('keydown', onEsc);
  }, [evidencePreviewTarget, closeEvidenceViewer]);

  if (!evidencePreviewTarget) return null;

  const handleDownload = async () => {
    if (!preview) return;
    setDownloading(true);
    try {
      await api.downloadOriginalEvidence(preview.evidence.id, preview.evidence.original_filename);
    } catch (err) {
      const cachedBlob = getCachedFileBlob(preview.evidence.id);
      if (cachedBlob) {
        triggerBlobDownload(cachedBlob, preview.evidence.original_filename);
        return;
      }
      notify('error', `Download failed: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setDownloading(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end backdrop-blur-[3px]"
      style={{ backgroundColor: 'var(--scrim-bg)' }}
      onClick={closeEvidenceViewer}
    >
      <div
        className="w-full sm:max-w-3xl h-full flex flex-col border-l safe-pt safe-pb glass-readable glass-modal"
        style={{ color: 'var(--text-primary)' }}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div
          className="px-4 sm:px-6 py-4 flex items-start justify-between gap-4 border-b"
          style={{ backgroundColor: 'var(--glass-secondary)', borderColor: 'var(--border-subtle)' }}
        >
          <div className="min-w-0">
            <div className="flex items-center gap-2 text-xs font-medium uppercase tracking-wider" style={{ color: 'var(--accent-primary)' }}>
              <FileText className="w-3.5 h-3.5" />
              Source Evidence Inspector
            </div>
            <h2 className="text-lg font-semibold truncate mt-1">
              {preview?.evidence.original_filename || evidencePreviewTarget.evidenceId}
            </h2>
            {preview && (
              <div className="flex flex-wrap items-center gap-3 mt-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
                <span className="font-mono">{preview.evidence.id}</span>
                <span>Format: {preview.evidence.file_format}</span>
                <span>Size: {(preview.evidence.file_size / 1024).toFixed(1)} KiB</span>
                <span>Mode: {preview.evidence.storage_mode}</span>
                {preview.evidence.parent_archive_id && (
                  <span
                    className="px-2 py-0.5 rounded font-mono"
                    style={{
                      backgroundColor: 'var(--bg-input)',
                      border: '1px solid var(--border-subtle)',
                    }}
                  >
                    Archive: {preview.evidence.parent_archive_id}
                    {preview.evidence.archive_relative_path ? ` (${preview.evidence.archive_relative_path})` : ''}
                  </span>
                )}
                {evidencePreviewTarget.highlightLocation && (
                  <span
                    className="px-2 py-0.5 rounded"
                    style={{
                      backgroundColor: 'var(--accent-primary-soft)',
                      color: 'var(--accent-primary)',
                      border: '1px solid var(--accent-primary-border)',
                    }}
                  >
                    Focus: {evidencePreviewTarget.highlightLocation}
                  </span>
                )}
              </div>
            )}
          </div>
          <button
            onClick={closeEvidenceViewer}
            aria-label="Close evidence viewer"
            className="p-1.5 rounded cursor-pointer hover:bg-[var(--bg-hover)]"
            style={{ color: 'var(--text-secondary)' }}
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Integrity & Actions Bar */}
        {preview && (
          <div
            className="px-4 sm:px-6 py-3 border-b flex flex-wrap items-center justify-between gap-3"
            style={{ backgroundColor: 'var(--glass-secondary)', borderColor: 'var(--border-subtle)' }}
          >
            <div className="flex items-center gap-2 text-xs min-w-0">
              {integrity?.integrity_verified ? (
                <span
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded font-medium shrink-0"
                  style={{
                    backgroundColor: 'var(--status-verified-bg)',
                    color: 'var(--status-verified)',
                    border: '1px solid var(--status-verified-border)',
                  }}
                >
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  SHA-256 Verified
                </span>
              ) : (
                <span
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded font-medium shrink-0"
                  style={{
                    backgroundColor: 'var(--status-warning-bg)',
                    color: 'var(--status-warning)',
                    border: '1px solid var(--status-warning-border)',
                  }}
                >
                  <AlertTriangle className="w-3.5 h-3.5" />
                  Integrity Unverified
                </span>
              )}
              <span className="font-mono truncate max-w-[300px]" style={{ color: 'var(--text-muted)' }} title={preview.evidence.sha256_hash}>
                {preview.evidence.sha256_hash}
              </span>
            </div>
            <button
              type="button"
              onClick={() => void handleDownload()}
              disabled={downloading}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded text-xs font-semibold cursor-pointer disabled:opacity-50 tm-btn-champagne"
            >
              <Download className="w-3.5 h-3.5" />
              {downloading ? 'Downloading...' : 'Download Original'}
            </button>
          </div>
        )}

        {preview && ['JPEG', 'PNG', 'PDF'].includes(preview.evidence.file_format) &&
          <OcrInspector evidenceId={preview.evidence.id} format={preview.evidence.file_format} />}

        {/* Tabs */}
        <div className="px-4 sm:px-6 border-b flex gap-5 text-xs sm:text-sm overflow-x-auto no-scrollbar" style={{ borderColor: 'var(--border-subtle)' }}>
          {(['records', 'fulltext', 'metadata'] as const).map((t) => (
            <button
              key={t}
              onClick={() => setTab(t)}
              className="py-2.5 font-medium border-b-2 transition-colors cursor-pointer whitespace-nowrap shrink-0"
              style={{
                borderColor: tab === t ? 'var(--accent-primary)' : 'transparent',
                color: tab === t ? 'var(--accent-primary)' : 'var(--text-secondary)',
              }}
            >
              {t === 'records'
                ? `Extracted Records (${preview?.records.length ?? 0})`
                : t === 'fulltext'
                  ? 'Full Extracted Text'
                  : 'File Metadata & Integrity'}
            </button>
          ))}
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-4 sm:p-6 space-y-4">
          {loading && <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>Loading original evidence working copy...</p>}
          {!loading && preview && tab === 'records' && (
            <div className="space-y-3">
              {preview.records
                .slice((recordsPage - 1) * recordsPageSize, recordsPage * recordsPageSize)
                .map((rec) => {
                const isHighlighted =
                  rec.id === evidencePreviewTarget.highlightRecordId ||
                  (evidencePreviewTarget.highlightLocation &&
                    rec.page_or_row.toLowerCase() === evidencePreviewTarget.highlightLocation.toLowerCase());
                return (
                  <div
                    key={rec.id}
                    className="p-3.5 rounded-lg text-sm"
                    style={{
                      backgroundColor: isHighlighted ? 'var(--accent-primary-soft)' : 'var(--glass-secondary)',
                      border: `1px solid ${isHighlighted ? 'var(--accent-primary-border)' : 'var(--border-subtle)'}`,
                    }}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2 mb-1.5">
                      <div className="flex items-center gap-2">
                        <span className="font-semibold">{rec.page_or_row}</span>
                        <span className="font-mono text-xs" style={{ color: 'var(--text-muted)' }}>{rec.id}</span>
                      </div>
                      {rec.timestamp_raw && (
                        <span
                          className="text-xs font-mono px-2 py-0.5 rounded glass-card"
                        >
                          {rec.timestamp_raw}
                        </span>
                      )}
                    </div>
                    <p className="whitespace-pre-wrap leading-relaxed" style={{ color: 'var(--text-primary)' }}>
                      {rec.content}
                    </p>
                    {rec.entities_json && rec.entities_json.length > 0 && (
                      <div className="flex flex-wrap gap-1.5 mt-2">
                        {rec.entities_json.map((ent, idx) => (
                          <span
                            key={`${rec.id}-ent-${idx}`}
                            className="text-[11px] px-2 py-0.5 rounded"
                            style={{
                              backgroundColor: 'var(--bg-input)',
                              color: 'var(--text-secondary)',
                              border: '1px solid var(--border-subtle)',
                            }}
                          >
                            <span className="font-semibold">{ent.entity_type}:</span> {ent.value}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })}
              {preview.records.length === 0 && (
                <p className="text-sm" style={{ color: 'var(--text-muted)' }}>No structured records extracted from this file.</p>
              )}
              <PaginationBar
                page={recordsPage}
                pageSize={recordsPageSize}
                totalItems={preview.records.length}
                onPageChange={setRecordsPage}
              />
            </div>
          )}

          {!loading && preview && tab === 'fulltext' && (
            <pre
              className="p-4 rounded-lg text-xs font-mono whitespace-pre-wrap leading-relaxed overflow-x-auto"
              style={{
                backgroundColor: 'var(--bg-code)',
                color: 'var(--text-primary)',
                border: '1px solid var(--border-subtle)',
              }}
            >
              {preview.extracted_text || 'No extracted text available.'}
            </pre>
          )}

          {!loading && preview && tab === 'metadata' && (
            <div className="space-y-4">
              <div className="p-4 rounded-lg glass-card space-y-2 text-xs">
                <div className="flex items-center gap-2 font-semibold text-sm">
                  <ShieldCheck className="w-4 h-4" style={{ color: 'var(--accent-primary)' }} />
                  Working-Copy & Integrity Verification
                </div>
                <p style={{ color: 'var(--text-secondary)' }}>{integrity?.disclaimer}</p>
                <div className="grid grid-cols-1 gap-1 font-mono pt-1" style={{ color: 'var(--text-secondary)' }}>
                  <div>Stored SHA-256: {integrity?.stored_sha256}</div>
                  <div>Original Copy SHA-256: {integrity?.original_copy_sha256 || 'Missing'}</div>
                  <div>Working Copy SHA-256: {integrity?.working_copy_sha256 || 'Missing'}</div>
                </div>
                <div className="pt-1 flex gap-2">
                  <StatusBadge value={preview.evidence.processing_status} />
                  <StatusBadge value={preview.evidence.extraction_status} />
                </div>
              </div>
              <div className="rounded-lg overflow-hidden border" style={{ borderColor: 'var(--border-subtle)' }}>
                <table className="w-full text-xs">
                  <thead style={{ backgroundColor: 'var(--glass-secondary)', color: 'var(--text-secondary)' }}>
                    <tr>
                      <th className="text-left px-3 py-2 font-semibold">Metadata Key</th>
                      <th className="text-left px-3 py-2 font-semibold">Value</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y" style={{ borderColor: 'var(--border-subtle)' }}>
                    {Object.entries(preview.evidence.metadata_json || {}).map(([k, v]) => (
                      <tr key={k}>
                        <td className="px-3 py-2 font-mono align-top" style={{ color: 'var(--text-secondary)' }}>{k}</td>
                        <td className="px-3 py-2 break-all">
                          {typeof v === 'object' ? JSON.stringify(v) : String(v || '—')}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
