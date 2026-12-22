import { RelatedCases } from '../components/RelatedCases';
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Archive,
  CornerDownRight,
  Download,
  Eye,
  HardDrive,
  Lock,
  Play,
  Search,
  ShieldCheck,
  Trash2,
  Upload,
} from 'lucide-react';
import { api, request } from '../api/client';
import { useOptionalAuth } from '../context/AuthContext';
import { useWorkspace } from '../context/WorkspaceContext';
import { ArchiveImportModal } from '../components/ArchiveImportModal';
import { GuestPrivacyModal } from '../components/guest/GuestPrivacyModal';
import { PaginationBar } from '../components/PaginationBar';
import { StatusBadge } from '../components/StatusBadge';
import {
  cacheEvidenceMetadataList,
  cacheIntegrity,
  cacheUploadedFile,
  getCachedFileBlob,
  getCachedIntegrity,
  triggerBlobDownload,
} from '../services/sessionEvidenceCache';
import type { AnalysisRunSummary, ArchiveImportResponse, ArchivePreviewResponse, EvidenceFile, SchemaMapping } from '../types/api';

function AnalysisElapsed({ started }: { started: number }) {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(() => setSeconds(Math.floor((performance.now() - started) / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, [started]);
  return <>Analyzing... {seconds}s</>;
}

export const EvidenceRepositoryPage: React.FC = () => {
  const auth = useOptionalAuth();
  const {
    activeInvestigationId,
    refreshInvestigations,
    openEvidenceViewer,
    notify,
    activeAnalysisJob,
    startAnalysisJob,
  } = useWorkspace();

  const [imageOcrEnabled, setImageOcrEnabled] = useState(false);
  useEffect(() => {
    let live = true;
    void request<{ image_ocr: boolean }>('/api/evidence-extensions/capabilities', { skipGlobalErrorHandling: true })
      .then(c => { if (live) setImageOcrEnabled(c.image_ocr); }).catch(() => {});
    return () => { live = false; };
  }, []);
  const [items, setItems] = useState<EvidenceFile[]>([]);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [analysisStart, setAnalysisStart] = useState<number | null>(null);
  const [analysisError, setAnalysisError] = useState<string | null>(null);
  const [lastSummary, setLastSummary] = useState<{ summary: AnalysisRunSummary; elapsedSeconds: number } | null>(null);
  const running = React.useRef(false);
  const isJobActive = Boolean(
    activeAnalysisJob &&
      activeAnalysisJob.investigation_id === activeInvestigationId &&
      (activeAnalysisJob.status === 'QUEUED' || activeAnalysisJob.status === 'RUNNING')
  );
  const analyzing = analysisStart !== null || isJobActive;
  const [privacyModalOpen, setPrivacyModalOpen] = useState(false);
  const [pendingUploadAction, setPendingUploadAction] = useState<(() => Promise<void>) | null>(null);
  const [formatFilter, setFormatFilter] = useState('');
  const [searchTerm, setSearchTerm] = useState('');
  const [page, setPage] = useState(1);
  const [backendStatus, setBackendStatus] = useState<{ db?: string; storage?: string }>({});

  // Secure ZIP Archive Import state
  const [archiveModalOpen, setArchiveModalOpen] = useState(false);
  const [archiveFile, setArchiveFile] = useState<File | null>(null);
  const [archivePreview, setArchivePreview] = useState<ArchivePreviewResponse | null>(null);
  const [archiveImportResult, setArchiveImportResult] = useState<ArchiveImportResponse | null>(null);
  const [archiveScanning, setArchiveScanning] = useState(false);
  const [archiveImporting, setArchiveImporting] = useState(false);
  const [archiveScanError, setArchiveScanError] = useState<string | null>(null);
  const [archiveImportError, setArchiveImportError] = useState<string | null>(null);
  const [activeStagingId, setActiveStagingId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [mapping, setMapping] = useState<{
    caseId: string; file: EvidenceFile; suggestions: SchemaMapping[]; confirmed: SchemaMapping[] | null;
  } | null>(null);
  const [mappingBusy, setMappingBusy] = useState(false);
  const pageSize = 10;

  const reviewMapping = async (file: EvidenceFile) => {
    if (!activeInvestigationId) return;
    setMappingBusy(true);
    try {
      const result = await api.getSchemaMapping(activeInvestigationId, file.id);
      setMapping({ caseId: activeInvestigationId, file, ...result });
    } catch (error) {
      notify('error', error instanceof Error ? error.message : 'Could not load schema mapping.');
    } finally {
      setMappingBusy(false);
    }
  };

  const saveMapping = async (mappings: SchemaMapping[]) => {
    if (!mapping || mapping.caseId !== activeInvestigationId) return;
    setMappingBusy(true);
    try {
      const result = await api.confirmSchemaMapping(mapping.caseId, mapping.file.id, mappings);
      setMapping({ ...mapping, confirmed: result.confirmed });
      notify('success', 'Schema mapping saved for the next analysis.');
    } catch (error) {
      notify('error', error instanceof Error ? error.message : 'Could not save schema mapping.');
    } finally {
      setMappingBusy(false);
    }
  };

  useEffect(() => {
    api
      .health()
      .then((h) => setBackendStatus({ db: h.database_backend, storage: h.object_storage_backend }))
      .catch(() => {});
  }, []);

  const archiveLookup = useMemo(() => {
    const byId = new Map<string, EvidenceFile>();
    const childCounts = new Map<string, number>();
    items.forEach((ev) => byId.set(ev.id, ev));
    items.forEach((ev) => {
      if (ev.parent_archive_id) {
        childCounts.set(ev.parent_archive_id, (childCounts.get(ev.parent_archive_id) || 0) + 1);
      }
    });
    return { byId, childCounts };
  }, [items]);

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
      cacheEvidenceMetadataList(data);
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

  const executeFileUpload = useCallback(
    async (files: File[]) => {
      if (!files.length || !activeInvestigationId) return;
      setUploading(true);
      try {
        const uploaded = await api.uploadEvidence(activeInvestigationId, files, {
          storageMode: backendStatus.storage === 'supabase' ? 'CLOUD' : 'LOCAL',
        });

        await Promise.all(
          uploaded.map((ev, idx) => {
            const matchedFile = files.find((f) => f.name === ev.original_filename) || files[idx];
            return matchedFile ? cacheUploadedFile(matchedFile, ev) : Promise.resolve();
          })
        );

        notify('success', `Ingested ${uploaded.length} evidence file(s) with SHA-256 verification.`);
        await refreshInvestigations();
        await loadEvidence();
      } catch (err) {
        notify('error', `Upload failed: ${err instanceof Error ? err.message : 'Invalid file'}`);
      } finally {
        setUploading(false);
      }
    },
    [activeInvestigationId, backendStatus.storage, loadEvidence, notify, refreshInvestigations]
  );

  const needsGuestPrivacyAck =
    auth?.authSession?.account_type === 'guest' && !auth.authSession.privacy_acknowledged;

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files ? Array.from(e.target.files) : [];
    e.target.value = '';
    if (!files.length || !activeInvestigationId) return;

    if (needsGuestPrivacyAck) {
      setPendingUploadAction(() => async () => {
        await executeFileUpload(files);
      });
      setPrivacyModalOpen(true);
      return;
    }
    await executeFileUpload(files);
  };

  const scanArchiveFile = useCallback(
    async (file: File) => {
      if (!activeInvestigationId) return;
      setArchiveModalOpen(true);
      setArchiveFile(file);
      setArchivePreview(null);
      setArchiveImportResult(null);
      setArchiveScanError(null);
      setArchiveImportError(null);
      setActiveStagingId(null);
      setArchiveScanning(true);
      try {
        const preview = await api.uploadAndPreviewArchive(activeInvestigationId, file, (stagingId) => {
          setActiveStagingId(stagingId);
        });
        setActiveStagingId(preview.preview_token);
        setArchivePreview(preview);
      } catch (err) {
        setArchiveScanError(err instanceof Error ? err.message : 'Archive inspection failed');
      } finally {
        setArchiveScanning(false);
      }
    },
    [activeInvestigationId]
  );

  const handleArchiveSelect = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file || !activeInvestigationId || archiveScanning || archiveImporting) return;
    if (needsGuestPrivacyAck) {
      setPendingUploadAction(() => async () => {
        await scanArchiveFile(file);
      });
      setPrivacyModalOpen(true);
      return;
    }
    await scanArchiveFile(file);
  };

  const handleConfirmArchiveImport = async (selectedPaths: string[]) => {
    if (!activeInvestigationId || !archivePreview || archiveImporting) return;
    setArchiveImporting(true);
    setArchiveImportError(null);
    try {
      const result = await api.importArchive({
        investigation_id: activeInvestigationId,
        preview_token: archivePreview.preview_token,
        selected_paths: selectedPaths,
        storage_mode: backendStatus.storage === 'supabase' ? 'CLOUD' : 'LOCAL',
      });
      setArchiveImportResult(result);
      notify(
        result.failed_count === 0 ? 'success' : 'warning',
        `Imported ${result.imported_count} extracted evidence file(s) from '${result.archive_evidence.original_filename}'.`
      );
      await refreshInvestigations();
      await loadEvidence();
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Archive import failed';
      setArchiveImportError(msg);
      notify('error', `Archive import failed: ${msg}`);
    } finally {
      setArchiveImporting(false);
    }
  };

  const handleCloseArchiveModal = async () => {
    if (archiveScanning || archiveImporting) return;
    const tokenToCancel = archivePreview?.preview_token || activeStagingId;
    if (tokenToCancel && !archiveImportResult && activeInvestigationId) {
      void api.cancelArchivePreview(activeInvestigationId, tokenToCancel).catch(() => {});
    }
    setArchiveModalOpen(false);
    setArchiveFile(null);
    setArchivePreview(null);
    setArchiveImportResult(null);
    setArchiveScanError(null);
    setArchiveImportError(null);
    setActiveStagingId(null);
  };

  const handleDeleteEvidence = async (ev: EvidenceFile) => {
    const isContainer = Boolean(ev.is_archive_container || ev.file_format === 'ZIP');
    const msg = isContainer
      ? `Delete ZIP archive container '${ev.original_filename}' (${ev.id})? Extracted child evidence files will remain preserved in this investigation.`
      : `Delete evidence file '${ev.original_filename}' (${ev.id}) and clear derived analysis findings referencing it? Provenance history will be preserved.`;
    if (!window.confirm(msg)) return;
    setDeletingId(ev.id);
    try {
      await api.deleteEvidence(ev.id);
      notify('success', isContainer ? `Deleted archive container ${ev.original_filename}; extracted evidence preserved.` : `Deleted evidence ${ev.original_filename}.`);
      await refreshInvestigations();
      await loadEvidence();
    } catch (err) {
      notify('error', `Delete failed: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setDeletingId(null);
    }
  };

  useEffect(() => {
    if (
      activeAnalysisJob &&
      activeAnalysisJob.investigation_id === activeInvestigationId &&
      activeAnalysisJob.status === 'COMPLETED' &&
      activeAnalysisJob.result
    ) {
      setLastSummary({
        summary: activeAnalysisJob.result,
        elapsedSeconds: activeAnalysisJob.elapsed_seconds,
      });
    } else if (
      activeAnalysisJob &&
      activeAnalysisJob.investigation_id === activeInvestigationId &&
      activeAnalysisJob.status === 'FAILED'
    ) {
      setAnalysisError(activeAnalysisJob.error_message || 'Analysis failed.');
    }
  }, [activeAnalysisJob, activeInvestigationId]);

  const handleRunPipeline = async () => {
    if (!activeInvestigationId || running.current || isJobActive) return;
    running.current = true;
    const startedAt = performance.now();
    setAnalysisError(null);
    setAnalysisStart(startedAt);
    try {
      const job = await startAnalysisJob(activeInvestigationId);
      if (job?.status === 'COMPLETED' && job.result) {
        const elapsedSeconds = Number(((performance.now() - startedAt) / 1000).toFixed(1));
        setLastSummary({ summary: job.result, elapsedSeconds });
        await refreshInvestigations();
        notify(
          'success',
          `AI analysis complete in ${elapsedSeconds}s: ${job.result.entities_extracted} entity mentions, ${job.result.timeline_events_created} events, ${job.result.consistency_findings_created} flags.`
        );
      } else if (job?.status === 'QUEUED') {
        notify('info', 'Your investigation has been queued for analysis.');
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Error';
      setAnalysisError(msg);
      notify('error', `Analysis failed: ${msg}`);
    } finally {
      running.current = false;
      setAnalysisStart(null);
    }
  };

  const handleIntegrityCheck = async (evidenceId: string) => {
    try {
      const check = await api.checkIntegrity(evidenceId);
      cacheIntegrity(check);
      if (check.integrity_verified) {
        notify('success', `Integrity verified for ${check.original_filename} (SHA-256 match).`);
      } else {
        notify('warning', `Integrity mismatch or missing copy for ${check.original_filename}.`);
      }
    } catch (err) {
      const cached = getCachedIntegrity(evidenceId);
      if (cached && cached.integrity_verified) {
        notify(
          'success',
          `Integrity verified for ${cached.original_filename} from session SHA-256 snapshot.`
        );
        return;
      }
      notify('error', `Integrity check error: ${err instanceof Error ? err.message : 'Error'}`);
    }
  };

  const handleDownload = async (evidenceId: string, filename: string) => {
    try {
      await api.downloadOriginalEvidence(evidenceId, filename);
    } catch (err) {
      const cachedBlob = getCachedFileBlob(evidenceId);
      if (cachedBlob) {
        triggerBlobDownload(cachedBlob, filename);
        return;
      }
      notify('error', `Download failed: ${err instanceof Error ? err.message : 'Error'}`);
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
              opacity: !activeInvestigationId || uploading || archiveScanning || archiveImporting ? 0.5 : 1,
            }}
          >
            <Upload className="w-3.5 h-3.5 shrink-0" />
            <span className="truncate">{uploading ? 'Uploading & Hashing...' : `Upload Evidence (PDF, EML, TXT, CSV, DOCX${imageOcrEnabled ? ', JPG, PNG' : ''})`}</span>
            <input
              type="file"
              multiple
              accept={imageOcrEnabled ? ".pdf,.eml,.txt,.csv,.docx,.jpg,.jpeg,.png" : ".pdf,.eml,.txt,.csv,.docx"}
              disabled={!activeInvestigationId || uploading || archiveScanning || archiveImporting}
              onChange={(e) => void handleFileUpload(e)}
              className="hidden"
            />
          </label>

          <label
            className="w-full sm:w-auto inline-flex items-center justify-center gap-2 px-3.5 py-2 rounded-md text-xs font-semibold tm-touch cursor-pointer tm-btn-glass"
            style={{
              opacity: !activeInvestigationId || uploading || archiveScanning || archiveImporting ? 0.5 : 1,
              borderColor: 'var(--accent-primary-border)',
            }}
          >
            <Archive className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--accent-primary)' }} />
            <span className="truncate">{archiveScanning ? 'Scanning ZIP...' : 'Import Evidence Archive (.ZIP)'}</span>
            <input
              type="file"
              accept=".zip,application/zip"
              disabled={!activeInvestigationId || uploading || archiveScanning || archiveImporting}
              onChange={(e) => void handleArchiveSelect(e)}
              className="hidden"
            />
          </label>

          <button
            type="button"
            onClick={() => void handleRunPipeline()}
            disabled={!activeInvestigationId || items.filter((i) => !i.is_archive_container && i.file_format !== 'ZIP').length === 0 || analyzing}
            className="w-full sm:w-auto inline-flex items-center justify-center gap-1.5 px-3.5 py-2 rounded-md text-xs font-semibold tm-touch cursor-pointer disabled:opacity-50 tm-btn-glass"
            style={{ borderColor: 'var(--accent-primary-border)', color: 'var(--accent-primary)' }}
          >
            <Play className="w-3.5 h-3.5" />
            {analysisStart !== null ? (
              <AnalysisElapsed started={analysisStart} />
            ) : isJobActive ? (
              activeAnalysisJob?.status === 'QUEUED' ? 'Queued...' : 'Analyzing...'
            ) : (
              'Run AI Pipeline'
            )}
          </button>
        </div>
      </div>

      {/* Live Analysis Status / Error / Completion Summary */}
      {analysisStart !== null && (
        <div className="rounded-lg p-3.5 tm-surface flex flex-wrap items-center justify-between gap-2 text-xs" style={{ borderColor: 'var(--accent-primary-border)' }}>
          <div className="flex items-center gap-2 font-medium" style={{ color: 'var(--accent-primary)' }}>
            <span className="w-2 h-2 rounded-full animate-pulse" style={{ backgroundColor: 'var(--accent-primary)' }} />
            <span>Running NLP entity extraction, semantic embeddings, ChronoTrace, EvidenceX &amp; gap detection...</span>
          </div>
          <span className="font-mono tabular-nums" style={{ color: 'var(--text-secondary)' }}>
            <AnalysisElapsed started={analysisStart} />
          </span>
        </div>
      )}

      {analysisError && analysisStart === null && (
        <div
          className="rounded-lg p-3.5 text-xs flex flex-wrap items-center justify-between gap-2"
          style={{
            backgroundColor: 'var(--status-critical-bg)',
            border: '1px solid var(--status-critical-border)',
            color: 'var(--status-critical)',
          }}
        >
          <span><strong>Analysis failed:</strong> {analysisError}</span>
          <button type="button" onClick={() => setAnalysisError(null)} className="underline cursor-pointer">
            Dismiss
          </button>
        </div>
      )}

      {activeInvestigationId && <RelatedCases investigationId={activeInvestigationId} />}
      {lastSummary && lastSummary.summary.investigation_id === activeInvestigationId && analysisStart === null && (
        <div className="rounded-lg p-3.5 tm-surface space-y-2 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-semibold" style={{ color: 'var(--status-verified)' }}>
              Analysis Complete ({lastSummary.elapsedSeconds}s) — {lastSummary.summary.readiness_label}
            </span>
            <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
              {lastSummary.summary.embedding_backend} • {lastSummary.summary.nlp_backend}
            </span>
          </div>
          <div className="flex flex-wrap gap-2">
            <span className="px-2 py-0.5 rounded tm-elevated tabular-nums">{lastSummary.summary.records_analyzed} records</span>
            <span className="px-2 py-0.5 rounded tm-elevated tabular-nums">{lastSummary.summary.entities_extracted} entity mentions</span>
            <span className="px-2 py-0.5 rounded tm-elevated tabular-nums">{lastSummary.summary.timeline_events_created} events</span>
            {lastSummary.summary.nlp_backend === 'structured_log_schema' &&
              lastSummary.summary.records_analyzed > lastSummary.summary.timeline_events_created && (
              <span>{lastSummary.summary.records_analyzed - lastSummary.summary.timeline_events_created} exact duplicates excluded from the timeline</span>
            )}
            <span className="px-2 py-0.5 rounded tm-elevated tabular-nums">{lastSummary.summary.consistency_findings_created} flags</span>
            <span className="px-2 py-0.5 rounded tm-elevated tabular-nums">{lastSummary.summary.ecve_findings_created} ECVE</span>
            <span className="px-2 py-0.5 rounded tm-elevated tabular-nums">{lastSummary.summary.evidence_gaps_detected} gaps</span>
          </div>
        </div>
      )}

      {items.some((file) => file.metadata_json?.is_structured_log) && (
        <section className="rounded-lg p-4 tm-surface space-y-3">
          <h2 className="text-sm font-semibold">Structured log schema</h2>
          <div className="flex flex-wrap gap-2">
            {items.filter((file) => file.metadata_json?.is_structured_log).map((file) => (
              <button type="button" key={file.id} disabled={mappingBusy || analyzing}
                className="rounded tm-elevated px-3 py-2 text-xs" onClick={() => void reviewMapping(file)}>
                Review mapping for {file.original_filename}
              </button>
            ))}
          </div>
          {mapping && mapping.caseId === activeInvestigationId && (
            <div className="space-y-2">
              {mapping.suggestions.length ? (
                <ul className="max-h-64 overflow-auto text-xs space-y-1">
                  {mapping.suggestions.map((row) => (
                    <li key={JSON.stringify(row)}>
                      {row.source}/{row.type} → {row.canonical_source}/{row.canonical_type} ({row.sample_count} sampled)
                    </li>
                  ))}
                </ul>
              ) : <p className="text-xs">No alternate schema mappings were suggested.</p>}
              {mapping.confirmed !== null && <p className="text-xs">{mapping.confirmed.length} mappings saved.</p>}
              <div className="flex gap-2">
                {mapping.suggestions.length > 0 && (
                  <button type="button" className="rounded tm-elevated px-3 py-2 text-xs"
                    disabled={mappingBusy || analyzing} onClick={() => void saveMapping(mapping.suggestions)}>
                    Confirm suggested mappings
                  </button>
                )}
                {Boolean(mapping.confirmed?.length) && (
                  <button type="button" className="rounded tm-elevated px-3 py-2 text-xs"
                    disabled={mappingBusy || analyzing} onClick={() => void saveMapping([])}>
                    Clear confirmed mappings
                  </button>
                )}
              </div>
            </div>
          )}
        </section>
      )}

      {/* Storage Mode & Privacy Control Panel */}
      <div className="rounded-lg p-4 tm-surface space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-xs font-semibold">
            <Lock className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
            Evidence Storage Policy
          </div>
          <span
            className="inline-flex items-center gap-1.5 px-3 py-1 rounded-md text-xs font-medium"
            style={{
              backgroundColor: 'var(--status-verified-bg)',
              color: 'var(--status-verified)',
              border: '1px solid var(--status-verified-border)',
            }}
          >
            <HardDrive className="w-3.5 h-3.5" />{' '}
            {backendStatus.storage === 'supabase' ? 'Supabase Private Storage + PostgreSQL' : 'Local Evidence Storage'}
          </span>
        </div>

        <p className="text-xs" style={{ color: 'var(--text-secondary)' }}>
          {backendStatus.storage === 'supabase' ? (
            <>
              <strong>Durable Cloud Persistence active:</strong> Immutable originals, ZIP archive containers, and
              extracted evidence are hashed (SHA-256) and stored inside private Supabase Storage; PostgreSQL persists
              metadata, provenance links, and verification state.
            </>
          ) : (
            <>
              <strong>Local Evidence Mode active:</strong> Uploaded originals and ZIP archive containers are hashed
              (SHA-256) and isolated from working copies inside local backend storage; SQLite persists metadata,
              provenance logs, and verification state.
            </>
          )}
        </p>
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
          <option value="ZIP">ZIP Archive</option>
        </select>
      </div>

      {/* Mobile & Tablet Card List (< 1024px) */}
      <div className="xl:hidden space-y-3">
        {items.slice((page - 1) * pageSize, page * pageSize).map((ev) => {
          const isContainer = Boolean(ev.is_archive_container || ev.file_format === 'ZIP');
          const childCount = archiveLookup.childCounts.get(ev.id) || 0;
          const parentArchive = ev.parent_archive_id ? archiveLookup.byId.get(ev.parent_archive_id) : undefined;
          return (
          <div key={ev.id} className="rounded-lg p-4 tm-surface space-y-3">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="text-sm font-semibold truncate">{ev.original_filename}</div>
                <div className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                  {ev.id} • {ev.file_format} • {(ev.file_size / 1024).toFixed(1)} KiB
                </div>
                {isContainer && (
                  <div className="text-[11px] mt-1 flex items-center gap-1" style={{ color: 'var(--accent-primary)' }}>
                    <Archive className="w-3 h-3 shrink-0" /> Archive Container • {childCount} extracted file(s)
                  </div>
                )}
                {ev.parent_archive_id && (
                  <div className="text-[11px] mt-1 flex items-center gap-1 truncate" style={{ color: 'var(--text-secondary)' }}>
                    <CornerDownRight className="w-3 h-3 shrink-0" style={{ color: 'var(--accent-primary)' }} />
                    From {parentArchive?.original_filename || ev.parent_archive_id}
                    {ev.archive_relative_path ? ` (${ev.archive_relative_path})` : ''}
                  </div>
                )}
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
                {Number(ev.metadata_json?.duplicate_count) > 0 && ` · ${ev.metadata_json.distinct_event_count} timeline events · ${ev.metadata_json.duplicate_count} exact duplicates`}
              </span>
            </div>
            <div className="grid grid-cols-4 gap-2 pt-1">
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
                onClick={() => void handleDownload(ev.id, ev.original_filename)}
                className="inline-flex items-center justify-center gap-1 px-2 py-2 rounded tm-btn-glass text-xs font-medium tm-touch cursor-pointer"
              >
                <Download className="w-3.5 h-3.5" /> Save
              </button>
              <button
                type="button"
                disabled={deletingId === ev.id}
                onClick={() => void handleDeleteEvidence(ev)}
                className="inline-flex items-center justify-center gap-1 px-2 py-2 rounded text-xs font-medium tm-touch cursor-pointer disabled:opacity-50"
                style={{ backgroundColor: 'var(--status-critical-bg)', color: 'var(--status-critical)' }}
              >
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
          );
        })}
        {!loading && items.length === 0 && (
          <div className="rounded-lg p-8 text-center text-xs tm-surface" style={{ color: 'var(--text-muted)' }}>
            {activeInvestigationId
              ? 'No evidence files uploaded for this investigation yet.'
              : 'Select or create an investigation to upload evidence.'}
          </div>
        )}
      </div>

      {/* Desktop Table (>= 1024px) */}
      <div className="hidden xl:block rounded-lg overflow-hidden tm-surface">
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
              {items.slice((page - 1) * pageSize, page * pageSize).map((ev) => {
                const isContainer = Boolean(ev.is_archive_container || ev.file_format === 'ZIP');
                const childCount = archiveLookup.childCounts.get(ev.id) || 0;
                const parentArchive = ev.parent_archive_id ? archiveLookup.byId.get(ev.parent_archive_id) : undefined;
                return (
                <tr key={ev.id} className="hover:opacity-90">
                  <td className="px-4 py-3">
                    <div className="font-semibold flex items-center gap-1.5">
                      {isContainer && <Archive className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--accent-primary)' }} />}
                      <span className="[overflow-wrap:anywhere]">{ev.original_filename}</span>
                    </div>
                    <div className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {ev.id} • {ev.investigation_id}
                    </div>
                    {isContainer && (
                      <div className="text-[11px] mt-0.5" style={{ color: 'var(--accent-primary)' }}>
                        Archive Container • {childCount} extracted file(s)
                      </div>
                    )}
                    {ev.parent_archive_id && (
                      <div className="text-[11px] mt-0.5 flex items-center gap-1" style={{ color: 'var(--text-secondary)' }}>
                        <CornerDownRight className="w-3 h-3 shrink-0" style={{ color: 'var(--accent-primary)' }} />
                        <span>
                          From {parentArchive?.original_filename || ev.parent_archive_id}
                          {ev.archive_relative_path ? ` • ${ev.archive_relative_path}` : ''}
                        </span>
                      </div>
                    )}
                  </td>
                  <td className="px-3 py-3 font-mono">{ev.file_format}</td>
                  <td className="px-3 py-3">
                    <StatusBadge value={ev.storage_mode} />
                  </td>
                  <td className="px-3 py-3 font-mono text-[11px] max-w-[100px] 2xl:max-w-[160px] truncate" style={{ color: 'var(--text-secondary)' }} title={ev.sha256_hash}>
                    {ev.sha256_hash}
                  </td>
                  <td className="px-3 py-3 text-right tabular-nums">
                    {(ev.file_size / 1024).toFixed(1)} KiB
                  </td>
                  <td className="px-3 py-3 text-right tabular-nums">{ev.record_count}
                    {Number(ev.metadata_json?.duplicate_count) > 0 && <div className="text-[10px] whitespace-nowrap" style={{color:'var(--text-secondary)'}}>
                      {Number(ev.metadata_json.distinct_event_count)} timeline events<br/>{Number(ev.metadata_json.duplicate_count)} exact duplicates
                    </div>}
                  </td>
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
                      onClick={() => void handleDownload(ev.id, ev.original_filename)}
                      className="inline-flex items-center gap-1 px-2 py-1 rounded tm-btn-glass cursor-pointer"
                      title="Download original file"
                    >
                      <Download className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      disabled={deletingId === ev.id}
                      onClick={() => void handleDeleteEvidence(ev)}
                      className="inline-flex items-center gap-1 px-2 py-1 rounded cursor-pointer disabled:opacity-50"
                      style={{
                        backgroundColor: 'var(--status-critical-bg)',
                        color: 'var(--status-critical)',
                      }}
                      title="Delete evidence"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </td>
                </tr>
                );
              })}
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

      <ArchiveImportModal
        open={archiveModalOpen}
        archiveFile={archiveFile}
        preview={archivePreview}
        importResult={archiveImportResult}
        scanning={archiveScanning}
        importing={archiveImporting}
        scanError={archiveScanError}
        importError={archiveImportError}
        onRetryScan={() => {
          if (archiveFile) void scanArchiveFile(archiveFile);
        }}
        onConfirmImport={(paths) => void handleConfirmArchiveImport(paths)}
        onClose={() => void handleCloseArchiveModal()}
      />

      <GuestPrivacyModal
        open={privacyModalOpen}
        onAcknowledge={async () => {
          if (auth) {
            await auth.acknowledgeGuestPrivacy();
          }
          setPrivacyModalOpen(false);
          const next = pendingUploadAction;
          setPendingUploadAction(null);
          if (next) await next();
        }}
        onCancel={() => {
          setPrivacyModalOpen(false);
          setPendingUploadAction(null);
        }}
      />
    </div>
  );
};
