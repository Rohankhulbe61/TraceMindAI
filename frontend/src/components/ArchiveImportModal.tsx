import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  Archive,
  CheckCircle2,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  X,
} from 'lucide-react';
import type { ArchiveImportResponse, ArchivePreviewResponse } from '../types/api';
import { StatusBadge } from './StatusBadge';

interface ArchiveImportModalProps {
  open: boolean;
  archiveFile: File | null;
  preview: ArchivePreviewResponse | null;
  importResult: ArchiveImportResponse | null;
  scanning: boolean;
  importing: boolean;
  scanError: string | null;
  importError: string | null;
  onRetryScan: () => void;
  onConfirmImport: (selectedPaths: string[]) => void;
  onClose: () => void;
}

export const ArchiveImportModal: React.FC<ArchiveImportModalProps> = ({
  open,
  archiveFile,
  preview,
  importResult,
  scanning,
  importing,
  scanError,
  importError,
  onRetryScan,
  onConfirmImport,
  onClose,
}) => {
  const [selectedPaths, setSelectedPaths] = useState<string[]>([]);

  useEffect(() => {
    if (preview) {
      setSelectedPaths(
        preview.entries
          .filter((e) => e.validation_status === 'VALID')
          .map((e) => e.archive_path)
      );
    } else {
      setSelectedPaths([]);
    }
  }, [preview]);

  useEffect(() => {
    if (!open) return;
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !scanning && !importing) {
        onClose();
      }
    };
    window.addEventListener('keydown', onEsc);
    return () => window.removeEventListener('keydown', onEsc);
  }, [open, scanning, importing, onClose]);

  if (!open) return null;

  const validPaths = preview
    ? preview.entries.filter((e) => e.validation_status === 'VALID').map((e) => e.archive_path)
    : [];

  const togglePath = (path: string) => {
    setSelectedPaths((prev) =>
      prev.includes(path) ? prev.filter((p) => p !== path) : [...prev, path]
    );
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-6 backdrop-blur-[3px]"
      style={{ backgroundColor: 'var(--scrim-bg)' }}
      onClick={() => {
        if (!scanning && !importing) onClose();
      }}
    >
      <div
        className="w-full max-w-4xl max-h-[90vh] flex flex-col rounded-xl glass-readable glass-modal overflow-hidden"
        style={{ color: 'var(--text-primary)' }}
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label="Evidence Archive Import Preview"
      >
        {/* Header */}
        <div
          className="px-5 py-4 flex items-start justify-between gap-4 border-b"
          style={{ backgroundColor: 'var(--glass-secondary)', borderColor: 'var(--border-subtle)' }}
        >
          <div className="min-w-0">
            <div
              className="flex items-center gap-2 text-xs font-medium uppercase tracking-wider"
              style={{ color: 'var(--accent-primary)' }}
            >
              <Archive className="w-3.5 h-3.5" />
              Secure ZIP Evidence Archive Import
            </div>
            <h2 className="text-base sm:text-lg font-semibold truncate mt-1">
              {preview?.archive_filename || archiveFile?.name || 'Inspecting Archive'}
            </h2>
            {(preview || archiveFile) && (
              <div className="flex flex-wrap items-center gap-3 mt-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
                <span>
                  Compressed Size:{' '}
                  {(((preview?.archive_size ?? archiveFile?.size) || 0) / 1024).toFixed(1)} KiB
                </span>
                {preview && (
                  <span className="font-mono truncate max-w-[280px]" title={preview.archive_sha256}>
                    Archive SHA-256: {preview.archive_sha256.slice(0, 16)}...
                  </span>
                )}
              </div>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={scanning || importing}
            aria-label="Close archive preview"
            className="p-1.5 rounded cursor-pointer disabled:opacity-40 hover:bg-[var(--bg-hover)]"
            style={{ color: 'var(--text-secondary)' }}
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Progress / Status Area */}
        {(scanning || importing) && (
          <div
            className="px-5 py-3 border-b space-y-2"
            style={{ backgroundColor: 'var(--glass-secondary)', borderColor: 'var(--border-subtle)' }}
          >
            <div className="flex items-center justify-between text-xs font-medium">
              <span className="flex items-center gap-2" style={{ color: 'var(--accent-primary)' }}>
                <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                {scanning
                  ? 'Uploading & scanning archive (path safety, ZIP-bomb checks, magic-byte validation, SHA-256 deduplication)...'
                  : 'Preserving archive container, hashing extracted evidence, and registering durable records...'}
              </span>
            </div>
            <div className="w-full h-1.5 rounded-full overflow-hidden tm-elevated">
              <div
                className="h-full transition-all duration-300"
                style={{
                  width: scanning ? '48%' : '86%',
                  backgroundColor: 'var(--accent-primary)',
                }}
              />
            </div>
          </div>
        )}

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {scanError && (
            <div
              className="rounded-lg p-4 space-y-3 text-xs"
              style={{
                backgroundColor: 'var(--status-critical-bg)',
                border: '1px solid var(--status-critical-border)',
                color: 'var(--status-critical)',
              }}
            >
              <div className="flex items-start gap-2 font-semibold">
                <ShieldAlert className="w-4 h-4 shrink-0 mt-0.5" />
                <div>
                  <div>Archive Security Scan Blocked Upload</div>
                  <p className="font-normal mt-1" style={{ color: 'var(--text-primary)' }}>
                    {scanError}
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={onRetryScan}
                disabled={scanning}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded text-xs font-semibold tm-btn-glass cursor-pointer"
              >
                <RefreshCw className="w-3.5 h-3.5" />
                Retry Archive Scan
              </button>
            </div>
          )}

          {importError && (
            <div
              className="rounded-lg p-4 space-y-3 text-xs"
              style={{
                backgroundColor: 'var(--status-critical-bg)',
                border: '1px solid var(--status-critical-border)',
                color: 'var(--status-critical)',
              }}
            >
              <div className="flex items-start gap-2 font-semibold">
                <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                <div>
                  <div>Archive Import Failed</div>
                  <p className="font-normal mt-1" style={{ color: 'var(--text-primary)' }}>
                    {importError}
                  </p>
                </div>
              </div>
              {preview && selectedPaths.length > 0 && (
                <button
                  type="button"
                  onClick={() => onConfirmImport(selectedPaths)}
                  disabled={importing}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded text-xs font-semibold tm-btn-champagne cursor-pointer"
                >
                  <RefreshCw className="w-3.5 h-3.5" />
                  Retry Import
                </button>
              )}
            </div>
          )}

          {importResult && (
            <div
              className="rounded-lg p-4 space-y-3 text-xs"
              style={{
                backgroundColor:
                  importResult.failed_count === 0
                    ? 'var(--status-verified-bg)'
                    : 'var(--status-warning-bg)',
                border: `1px solid ${
                  importResult.failed_count === 0
                    ? 'var(--status-verified-border)'
                    : 'var(--status-warning-border)'
                }`,
              }}
            >
              <div className="flex items-center justify-between gap-2 font-semibold">
                <span className="flex items-center gap-2">
                  <CheckCircle2 className="w-4 h-4" />
                  Archive Container Preserved ({importResult.archive_evidence.id})
                </span>
                <span className="font-mono">
                  Imported {importResult.imported_count} • Skipped {importResult.skipped_count} • Duplicates{' '}
                  {importResult.duplicate_count} • Failed {importResult.failed_count}
                </span>
              </div>
              {importResult.failed_items.length > 0 && (
                <div className="space-y-1">
                  <div className="font-semibold">Failed entries:</div>
                  {importResult.failed_items.map((fi) => (
                    <div key={fi.archive_path} className="font-mono">
                      {fi.archive_path}: {fi.reason}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {preview && !importResult && (
            <>
              {/* Summary Strip */}
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5 text-xs">
                <div className="p-3 rounded-lg tm-surface">
                  <div style={{ color: 'var(--text-muted)' }}>Detected Files</div>
                  <div className="text-base font-semibold tabular-nums mt-0.5">{preview.detected_files}</div>
                </div>
                <div className="p-3 rounded-lg tm-surface">
                  <div style={{ color: 'var(--text-muted)' }}>Supported Valid</div>
                  <div className="text-base font-semibold tabular-nums mt-0.5" style={{ color: 'var(--status-verified)' }}>
                    {preview.supported_files}
                  </div>
                </div>
                <div className="p-3 rounded-lg tm-surface">
                  <div style={{ color: 'var(--text-muted)' }}>Unsupported Skipped</div>
                  <div className="text-base font-semibold tabular-nums mt-0.5" style={{ color: 'var(--status-warning)' }}>
                    {preview.unsupported_files}
                  </div>
                </div>
                <div className="p-3 rounded-lg tm-surface">
                  <div style={{ color: 'var(--text-muted)' }}>Duplicates</div>
                  <div className="text-base font-semibold tabular-nums mt-0.5" style={{ color: 'var(--text-secondary)' }}>
                    {preview.duplicate_files}
                  </div>
                </div>
                <div className="p-3 rounded-lg tm-surface">
                  <div style={{ color: 'var(--text-muted)' }}>Rejected / Risky</div>
                  <div className="text-base font-semibold tabular-nums mt-0.5" style={{ color: 'var(--status-critical)' }}>
                    {preview.rejected_files}
                  </div>
                </div>
              </div>

              {preview.archive_duplicate_evidence_id && (
                <div
                  className="rounded-lg p-3 text-xs flex items-center gap-2"
                  style={{
                    backgroundColor: 'var(--status-warning-bg)',
                    border: '1px solid var(--status-warning-border)',
                    color: 'var(--status-warning)',
                  }}
                >
                  <AlertTriangle className="w-4 h-4 shrink-0" />
                  <span>
                    An identical ZIP archive (same SHA-256) is already preserved as container{' '}
                    <span className="font-mono font-semibold">{preview.archive_duplicate_evidence_id}</span>.
                    Extracted duplicates inside it are automatically skipped.
                  </span>
                </div>
              )}

              {!preview.can_import && (
                <div
                  className="rounded-lg p-3.5 text-xs flex items-start gap-2"
                  style={{
                    backgroundColor: 'var(--status-critical-bg)',
                    border: '1px solid var(--status-critical-border)',
                    color: 'var(--status-critical)',
                  }}
                >
                  <ShieldAlert className="w-4 h-4 shrink-0 mt-0.5" />
                  <div>
                    <div className="font-semibold">Import Blocked: No Valid Supported Files</div>
                    <p className="mt-0.5" style={{ color: 'var(--text-primary)' }}>
                      {preview.rejection_reason ||
                        'Archive does not contain any valid, unencrypted, supported evidence files.'}
                    </p>
                  </div>
                </div>
              )}

              {/* Entry List */}
              <div className="rounded-lg border overflow-hidden" style={{ borderColor: 'var(--border-subtle)' }}>
                <div
                  className="px-4 py-2.5 flex items-center justify-between text-xs border-b"
                  style={{ backgroundColor: 'var(--bg-elevated)', borderColor: 'var(--border-subtle)' }}
                >
                  <span className="font-semibold">
                    Archive Entries ({selectedPaths.length} of {validPaths.length} valid selected)
                  </span>
                  {validPaths.length > 0 && (
                    <button
                      type="button"
                      onClick={() =>
                        setSelectedPaths(
                          selectedPaths.length === validPaths.length ? [] : validPaths
                        )
                      }
                      className="text-xs font-medium cursor-pointer"
                      style={{ color: 'var(--accent-primary)' }}
                    >
                      {selectedPaths.length === validPaths.length ? 'Deselect All' : 'Select All Valid'}
                    </button>
                  )}
                </div>

                <div className="divide-y max-h-[340px] overflow-y-auto" style={{ borderColor: 'var(--border-subtle)' }}>
                  {preview.entries.map((entry) => {
                    const isValid = entry.validation_status === 'VALID';
                    const isChecked = isValid && selectedPaths.includes(entry.archive_path);
                    return (
                      <div
                        key={entry.archive_path}
                        className="px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs"
                      >
                        <div className="flex items-start gap-2.5 min-w-0">
                          <input
                            type="checkbox"
                            checked={isChecked}
                            disabled={!isValid || importing}
                            onChange={() => togglePath(entry.archive_path)}
                            aria-label={`Select ${entry.archive_path}`}
                            className="mt-1 accent-[#D4A373]"
                          />
                          <div className="min-w-0">
                            <div className="font-semibold truncate">{entry.filename}</div>
                            <div className="font-mono text-[11px] truncate" style={{ color: 'var(--text-muted)' }}>
                              {entry.archive_path} • {entry.detected_format || 'UNKNOWN'} •{' '}
                              {(entry.file_size / 1024).toFixed(1)} KiB
                            </div>
                            <div className="mt-1" style={{ color: 'var(--text-secondary)' }}>
                              {entry.reason}
                            </div>
                          </div>
                        </div>
                        <div className="shrink-0 self-start sm:self-center">
                          <StatusBadge value={entry.validation_status} />
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            </>
          )}
        </div>

        {/* Footer */}
        <div
          className="px-5 py-3.5 border-t flex flex-wrap items-center justify-between gap-3"
          style={{ backgroundColor: 'var(--glass-secondary)', borderColor: 'var(--border-subtle)' }}
        >
          <div className="flex items-center gap-1.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>
            <ShieldCheck className="w-3.5 h-3.5" style={{ color: 'var(--accent-primary)' }} />
            ZIP container preserved with independent SHA-256 provenance for extracted evidence.
          </div>

          <div className="flex items-center gap-2 ml-auto">
            <button
              type="button"
              onClick={onClose}
              disabled={scanning || importing}
              className="px-3.5 py-2 rounded-md text-xs font-medium tm-btn-glass cursor-pointer disabled:opacity-50"
            >
              {importResult ? 'Close' : 'Cancel'}
            </button>

            {preview && !importResult && (
              <button
                type="button"
                onClick={() => onConfirmImport(selectedPaths)}
                disabled={!preview.can_import || selectedPaths.length === 0 || scanning || importing}
                className="px-4 py-2 rounded-md text-xs font-semibold tm-btn-champagne cursor-pointer disabled:opacity-45"
              >
                {importing
                  ? 'Registering Extracted Evidence...'
                  : `Confirm & Import (${selectedPaths.length} File${selectedPaths.length === 1 ? '' : 's'})`}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
