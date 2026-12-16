import React, { useCallback, useEffect, useState } from 'react';
import { Upload, Search, Eye, ShieldCheck, Download, Play, HardDrive, Cloud, Lock } from 'lucide-react';
import { api } from '../api/client';
import { useWorkspace } from '../context/WorkspaceContext';
import { isFirebaseStorageConfigured } from '../services/firebase';
import { syncEvidenceMetadataToFirestore, uploadEvidenceToCloudStorage } from '../services/firestore';
import { PaginationBar } from '../components/PaginationBar';
import { StatusBadge } from '../components/StatusBadge';
import type { EvidenceFile } from '../types/api';

export const EvidenceRepositoryPage: React.FC = () => {
  const {
    workspaceUid,
    userProfile,
    activeInvestigationId,
    refreshInvestigations,
    syncAnalysisToCloud,
    openEvidenceViewer,
    notify,
  } = useWorkspace();

  const [items, setItems] = useState<EvidenceFile[]>([]);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [analyzing, setAnalyzing] = useState(false);
  const [formatFilter, setFormatFilter] = useState('');
  const [searchTerm, setSearchTerm] = useState('');
  const [storageMode, setStorageMode] = useState<'LOCAL' | 'CLOUD'>(userProfile?.storage_mode || 'LOCAL');
  const [cloudPrivacyAck, setCloudPrivacyAck] = useState(false);
  const [page, setPage] = useState(1);
  const pageSize = 10;

  const cloudAvailable = isFirebaseStorageConfigured();

  useEffect(() => {
    if (userProfile?.storage_mode) {
      setStorageMode(userProfile.storage_mode);
    }
  }, [userProfile?.storage_mode]);

  const loadEvidence = useCallback(async () => {
    if (!activeInvestigationId) {
      setItems([]);
      return;
    }
    setLoading(true);
    try {
      const data = await api.listEvidence({
        investigation_id: activeInvestigationId,
        file_format: formatFilter || undefined,
        q: searchTerm.trim() || undefined,
      });
      setItems(data);
      setPage(1);
    } catch (err) {
      notify('error', `Failed to load evidence: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setLoading(false);
    }
  }, [activeInvestigationId, formatFilter, notify, searchTerm]);

  useEffect(() => {
    void loadEvidence();
  }, [loadEvidence]);

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files ? Array.from(e.target.files) : [];
    if (!files.length || !activeInvestigationId) return;

    if (storageMode === 'CLOUD' && !cloudAvailable) {
      notify('error', 'Cloud Evidence Mode requires VITE_FIREBASE_STORAGE_BUCKET to be configured.');
      e.target.value = '';
      return;
    }
    if (storageMode === 'CLOUD' && !cloudPrivacyAck) {
      notify('warning', 'Please acknowledge the Cloud Evidence Privacy Notice before uploading to Firebase Storage.');
      e.target.value = '';
      return;
    }

    setUploading(true);
    try {
      const cloudPaths: Record<string, string> = {};
      if (storageMode === 'CLOUD') {
        for (const f of files) {
          cloudPaths[f.name] = await uploadEvidenceToCloudStorage(
            workspaceUid,
            activeInvestigationId,
            f
          );
        }
      }

      const uploaded = await api.uploadEvidence(activeInvestigationId, files, {
        storageMode,
        cloudPaths,
      });

      for (const ev of uploaded) {
        await syncEvidenceMetadataToFirestore(workspaceUid, ev).catch(() => {});
      }

      notify('success', `Ingested ${uploaded.length} evidence file(s) in ${storageMode} mode with SHA-256 verification.`);
      await refreshInvestigations();
      await loadEvidence();
    } catch (err) {
      notify('error', `Upload failed: ${err instanceof Error ? err.message : 'Invalid file'}`);
    } finally {
      setUploading(false);
      e.target.value = '';
    }
  };

  const handleRunPipeline = async () => {
    if (!activeInvestigationId) return;
    setAnalyzing(true);
    try {
      const res = await api.runAnalysis(activeInvestigationId);
      await refreshInvestigations();
      await syncAnalysisToCloud(activeInvestigationId);
      notify(
        'success',
        `AI analysis complete: ${res.entities_extracted} entities, ${res.timeline_events_created} events, ${res.consistency_findings_created} flags.`
      );
    } catch (err) {
      notify('error', `Analysis failed: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setAnalyzing(false);
    }
  };

  const handleIntegrityCheck = async (evidenceId: string) => {
    try {
      const check = await api.checkIntegrity(evidenceId);
      if (check.integrity_verified) {
        notify('success', `Integrity verified for ${check.original_filename} (SHA-256 match).`);
      } else {
        notify('warning', `Integrity mismatch or missing copy for ${check.original_filename}.`);
      }
    } catch (err) {
      notify('error', `Integrity check error: ${err instanceof Error ? err.message : 'Error'}`);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Evidence Vault</h1>
          <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
            Immutable original uploads preserved alongside SHA-256 digests. All extraction runs strictly on working copies.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 w-full sm:w-auto">
          <label
            className="w-full sm:w-auto inline-flex items-center justify-center gap-2 px-3.5 py-2 rounded-md text-xs font-semibold tm-touch cursor-pointer tm-btn-champagne"
            style={{
              opacity: !activeInvestigationId || uploading ? 0.5 : 1,
            }}
          >
            <Upload className="w-3.5 h-3.5 shrink-0" />
            <span className="truncate">{uploading ? 'Uploading & Hashing...' : 'Upload Evidence (PDF, EML, TXT, CSV, DOCX)'}</span>
            <input
              type="file"
              multiple
              accept=".pdf,.eml,.txt,.csv,.docx"
              disabled={!activeInvestigationId || uploading}
              onChange={(e) => void handleFileUpload(e)}
              className="hidden"
            />
          </label>

          <button
            type="button"
            onClick={() => void handleRunPipeline()}
            disabled={!activeInvestigationId || items.length === 0 || analyzing}
            className="w-full sm:w-auto inline-flex items-center justify-center gap-1.5 px-3.5 py-2 rounded-md text-xs font-semibold tm-touch cursor-pointer disabled:opacity-50 tm-btn-glass"
            style={{ borderColor: 'var(--accent-primary-border)', color: 'var(--accent-primary)' }}
          >
            <Play className="w-3.5 h-3.5" />
            {analyzing ? 'Analyzing...' : 'Run AI Pipeline'}
          </button>
        </div>
      </div>

      {/* Storage Mode & Privacy Control Panel */}
      <div className="rounded-lg p-4 tm-surface space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-xs font-semibold">
            <Lock className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
            Evidence Storage Policy
          </div>
          <div className="flex gap-2 text-xs">
            <button
              type="button"
              onClick={() => setStorageMode('LOCAL')}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md font-medium cursor-pointer"
              style={{
                backgroundColor: storageMode === 'LOCAL' ? 'var(--status-verified-bg)' : 'var(--bg-elevated)',
                color: storageMode === 'LOCAL' ? 'var(--status-verified)' : 'var(--text-secondary)',
                border: `1px solid ${storageMode === 'LOCAL' ? 'var(--status-verified-border)' : 'var(--border-subtle)'}`,
              }}
            >
              <HardDrive className="w-3.5 h-3.5" /> Local Evidence Mode
            </button>
            <button
              type="button"
              onClick={() => setStorageMode('CLOUD')}
              disabled={!cloudAvailable}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md font-medium cursor-pointer disabled:opacity-45"
              style={{
                backgroundColor: storageMode === 'CLOUD' ? 'var(--status-info-bg)' : 'var(--bg-elevated)',
                color: storageMode === 'CLOUD' ? 'var(--status-info)' : 'var(--text-secondary)',
                border: `1px solid ${storageMode === 'CLOUD' ? 'var(--status-info-border)' : 'var(--border-subtle)'}`,
              }}
            >
              <Cloud className="w-3.5 h-3.5" /> Cloud Evidence Mode {cloudAvailable ? '' : '(Storage Bucket Unconfigured)'}
            </button>
          </div>
        </div>

        {storageMode === 'LOCAL' ? (
          <p className="text-xs" style={{ color: 'var(--text-secondary)' }}>
            <strong>Local Evidence Mode active:</strong> Evidence files stay inside local backend storage; Firestore
            persists only authorized metadata, SHA-256 hashes, and processing references.
          </p>
        ) : (
          <div
            className="p-3 rounded-md text-xs space-y-2"
            style={{
              backgroundColor: 'var(--status-warning-bg)',
              border: '1px solid var(--status-warning-border)',
            }}
          >
            <p>
              <strong>Cloud Privacy Notice:</strong> Files will be stored under your private UID path in Firebase Storage
              (no public URLs). Do not upload live police case evidence, real PII, or classified records. Use synthetic
              or anonymized files for demonstration.
            </p>
            <label className="flex items-center gap-2 font-medium cursor-pointer">
              <input
                type="checkbox"
                checked={cloudPrivacyAck}
                onChange={(e) => setCloudPrivacyAck(e.target.checked)}
              />
              I confirm this upload contains synthetic/authorized demonstration data only.
            </label>
          </div>
        )}
      </div>

      {/* Filters */}
      <div className="rounded-lg p-3.5 flex flex-wrap items-center gap-3 tm-surface">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="w-4 h-4 absolute left-3 top-2.5" style={{ color: 'var(--text-muted)' }} />
          <input
            type="text"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            placeholder="Filter by filename, SHA-256, or extracted text..."
            className="w-full pl-9 pr-3 py-1.5 text-sm rounded-md tm-input"
          />
        </div>
        <select
          value={formatFilter}
          onChange={(e) => setFormatFilter(e.target.value)}
          className="px-3 py-1.5 text-sm rounded-md tm-input"
          aria-label="Filter evidence by format"
        >
          <option value="">All Formats</option>
          <option value="PDF">PDF</option>
          <option value="EML">EML</option>
          <option value="TXT">TXT</option>
          <option value="CSV">CSV</option>
          <option value="DOCX">DOCX</option>
        </select>
      </div>

      {/* Mobile & Tablet Card List (< 1024px) */}
      <div className="lg:hidden space-y-3">
        {items.slice((page - 1) * pageSize, page * pageSize).map((ev) => (
          <div key={ev.id} className="rounded-lg p-4 tm-surface space-y-3">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="text-sm font-semibold truncate">{ev.original_filename}</div>
                <div className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                  {ev.id} • {ev.file_format} • {(ev.file_size / 1024).toFixed(1)} KB
                </div>
              </div>
              <StatusBadge value={ev.storage_mode} />
            </div>
            <div className="font-mono text-[11px] truncate" style={{ color: 'var(--text-secondary)' }}>
              SHA-256: {ev.sha256_hash}
            </div>
            <div className="flex flex-wrap gap-1.5">
              <StatusBadge value={ev.processing_status} />
              <StatusBadge value={ev.extraction_status} />
              <span className="text-[11px] px-2 py-0.5 rounded tm-elevated tabular-nums">
                {ev.record_count} records
              </span>
            </div>
            <div className="grid grid-cols-3 gap-2 pt-1">
              <button
                type="button"
                onClick={() => openEvidenceViewer(ev.id)}
                className="inline-flex items-center justify-center gap-1 px-2 py-2 rounded tm-elevated text-xs font-medium tm-touch cursor-pointer"
              >
                <Eye className="w-3.5 h-3.5" /> Inspect
              </button>
              <button
                type="button"
                onClick={() => void handleIntegrityCheck(ev.id)}
                className="inline-flex items-center justify-center gap-1 px-2 py-2 rounded text-xs font-medium tm-touch cursor-pointer"
                style={{ backgroundColor: 'var(--status-verified-bg)', color: 'var(--status-verified)' }}
              >
                <ShieldCheck className="w-3.5 h-3.5" /> Verify
              </button>
              <button
                type="button"
                onClick={() =>
                  void api.downloadOriginalEvidence(ev.id, ev.original_filename).catch((err) =>
                    notify('error', `Download failed: ${err instanceof Error ? err.message : 'Error'}`)
                  )
                }
                className="inline-flex items-center justify-center gap-1 px-2 py-2 rounded tm-btn-glass text-xs font-medium tm-touch cursor-pointer"
              >
                <Download className="w-3.5 h-3.5" /> Save
              </button>
            </div>
          </div>
        ))}
        {!loading && items.length === 0 && (
          <div className="rounded-lg p-8 text-center text-xs tm-surface" style={{ color: 'var(--text-muted)' }}>
            {activeInvestigationId
              ? 'No evidence files uploaded for this investigation yet.'
              : 'Select or create an investigation to upload evidence.'}
          </div>
        )}
      </div>

      {/* Desktop Table (>= 1024px) */}
      <div className="hidden lg:block rounded-lg overflow-hidden tm-surface">
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead style={{ backgroundColor: 'var(--bg-elevated)', color: 'var(--text-secondary)', borderBottom: '1px solid var(--border-subtle)' }}>
              <tr>
                <th className="text-left px-4 py-3 font-semibold">Filename & ID</th>
                <th className="text-left px-3 py-3 font-semibold">Format</th>
                <th className="text-left px-3 py-3 font-semibold">Storage</th>
                <th className="text-left px-3 py-3 font-semibold">SHA-256 Digest</th>
                <th className="text-right px-3 py-3 font-semibold">Size</th>
                <th className="text-right px-3 py-3 font-semibold">Records</th>
                <th className="text-left px-3 py-3 font-semibold">Status</th>
                <th className="text-right px-4 py-3 font-semibold">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y" style={{ borderColor: 'var(--border-subtle)' }}>
              {items.slice((page - 1) * pageSize, page * pageSize).map((ev) => (
                <tr key={ev.id} className="hover:opacity-90">
                  <td className="px-4 py-3">
                    <div className="font-semibold">{ev.original_filename}</div>
                    <div className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {ev.id} • {ev.investigation_id}
                    </div>
                  </td>
                  <td className="px-3 py-3 font-mono">{ev.file_format}</td>
                  <td className="px-3 py-3">
                    <StatusBadge value={ev.storage_mode} />
                  </td>
                  <td className="px-3 py-3 font-mono text-[11px] max-w-[160px] truncate" style={{ color: 'var(--text-secondary)' }} title={ev.sha256_hash}>
                    {ev.sha256_hash}
                  </td>
                  <td className="px-3 py-3 text-right tabular-nums">
                    {(ev.file_size / 1024).toFixed(1)} KB
                  </td>
                  <td className="px-3 py-3 text-right tabular-nums">{ev.record_count}</td>
                  <td className="px-3 py-3 space-x-1">
                    <StatusBadge value={ev.processing_status} />
                    <StatusBadge value={ev.extraction_status} />
                  </td>
                  <td className="px-4 py-3 text-right whitespace-nowrap space-x-1">
                    <button
                      type="button"
                      onClick={() => openEvidenceViewer(ev.id)}
                      className="inline-flex items-center gap-1 px-2 py-1 rounded tm-elevated font-medium cursor-pointer"
                    >
                      <Eye className="w-3.5 h-3.5" />
                      Inspect
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleIntegrityCheck(ev.id)}
                      className="inline-flex items-center gap-1 px-2 py-1 rounded font-medium cursor-pointer"
                      style={{
                        backgroundColor: 'var(--status-verified-bg)',
                        color: 'var(--status-verified)',
                      }}
                    >
                      <ShieldCheck className="w-3.5 h-3.5" />
                      Verify
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        void api.downloadOriginalEvidence(ev.id, ev.original_filename).catch((err) =>
                          notify('error', `Download failed: ${err instanceof Error ? err.message : 'Error'}`)
                        )
                      }
                      className="inline-flex items-center gap-1 px-2 py-1 rounded tm-btn-glass cursor-pointer"
                      title="Download original file"
                    >
                      <Download className="w-3.5 h-3.5" />
                    </button>
                  </td>
                </tr>
              ))}
              {!loading && items.length === 0 && (
                <tr>
                  <td colSpan={8} className="px-4 py-12 text-center" style={{ color: 'var(--text-muted)' }}>
                    {activeInvestigationId
                      ? 'No evidence files uploaded for this investigation yet.'
                      : 'Select or create an investigation to upload evidence.'}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <PaginationBar page={page} pageSize={pageSize} totalItems={items.length} onPageChange={setPage} />
    </div>
  );
};
