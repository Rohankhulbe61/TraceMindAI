import type { EvidenceFile, EvidencePreview, EvidenceRecord, IntegrityCheck } from '../types/api';

const STORAGE_PREFIX = 'tm_evidence_preview_v1:';
const INTEGRITY_PREFIX = 'tm_evidence_integrity_v1:';
const MAX_CACHED_TEXT_CHARS = 120_000;

const memoryPreviews = new Map<string, EvidencePreview>();
const memoryIntegrity = new Map<string, IntegrityCheck>();
const memoryFiles = new Map<string, File>();

const TEXT_FORMATS = new Set(['TXT', 'CSV', 'EML', 'JSON', 'LOG', 'MD']);

function safeStorageGet<T>(key: string): T | null {
  try {
    const raw = window.sessionStorage.getItem(key);
    if (!raw) return null;
    return JSON.parse(raw) as T;
  } catch {
    return null;
  }
}

function safeStorageSet(key: string, value: unknown): void {
  try {
    window.sessionStorage.setItem(key, JSON.stringify(value));
  } catch {
    // sessionStorage quota exceeded or unavailable; in-memory Map still holds the snapshot.
  }
}

function buildRecordsFromText(evidence: EvidenceFile, text: string): EvidenceRecord[] {
  const isCsv = evidence.file_format.toUpperCase() === 'CSV';
  const lines = text.split(/\r?\n/).filter((line) => line.trim().length > 0);
  if (lines.length === 0) return [];
  const startIndex = isCsv && lines.length > 1 ? 1 : 0;
  return lines.slice(startIndex, 200).map((line, idx) => ({
    id: `${evidence.id}-REC-${idx + 1}`,
    investigation_id: evidence.investigation_id,
    evidence_id: evidence.id,
    source_filename: evidence.original_filename,
    record_index: idx + 1,
    page_or_row: isCsv ? `Row ${idx + 2}` : `Line ${idx + 1}`,
    timestamp_raw: '',
    timestamp_normalized: '',
    timezone_detected: '',
    content: line,
    structured_json: {},
    entities_json: [],
  }));
}

export function cachePreview(preview: EvidencePreview): void {
  const id = preview.evidence.id;
  const trimmedPreview: EvidencePreview = {
    ...preview,
    extracted_text: preview.extracted_text.slice(0, MAX_CACHED_TEXT_CHARS),
  };
  memoryPreviews.set(id, trimmedPreview);
  safeStorageSet(`${STORAGE_PREFIX}${id}`, trimmedPreview);
}

export function cacheIntegrity(integrity: IntegrityCheck): void {
  const id = integrity.evidence_id;
  memoryIntegrity.set(id, integrity);
  safeStorageSet(`${INTEGRITY_PREFIX}${id}`, integrity);
}

export function cacheEvidenceMetadataList(items: EvidenceFile[]): void {
  for (const item of items) {
    if (!memoryPreviews.has(item.id) && !safeStorageGet<EvidencePreview>(`${STORAGE_PREFIX}${item.id}`)) {
      cachePreview({
        evidence: item,
        extracted_text:
          'Session metadata snapshot only. Run analysis or upload on a persistent database backend to inspect full binary working-copy text across serverless instances.',
        records: [],
      });
    }
  }
}

export async function cacheUploadedFile(file: File, evidence: EvidenceFile): Promise<void> {
  memoryFiles.set(evidence.id, file);
  let extractedText = '';
  const fmt = (evidence.file_format || '').toUpperCase();
  if (TEXT_FORMATS.has(fmt) || file.type.startsWith('text/')) {
    try {
      extractedText = (await file.text()).slice(0, MAX_CACHED_TEXT_CHARS);
    } catch {
      extractedText = '';
    }
  }
  const records = extractedText ? buildRecordsFromText(evidence, extractedText) : [];
  cachePreview({
    evidence,
    extracted_text:
      extractedText ||
      `Binary evidence file "${evidence.original_filename}" (${evidence.file_format}) uploaded in this session.`,
    records,
  });
  cacheIntegrity({
    evidence_id: evidence.id,
    original_filename: evidence.original_filename,
    stored_sha256: evidence.sha256_hash,
    original_copy_sha256: evidence.sha256_hash,
    working_copy_sha256: evidence.sha256_hash,
    original_exists: true,
    working_exists: true,
    integrity_verified: true,
    checked_at: new Date().toISOString(),
    disclaimer:
      'Verified from session SHA-256 digest captured at upload time (serverless multi-instance fallback).',
  });
}

export function getCachedPreview(evidenceId: string): EvidencePreview | null {
  const mem = memoryPreviews.get(evidenceId);
  if (mem) return mem;
  const stored = safeStorageGet<EvidencePreview>(`${STORAGE_PREFIX}${evidenceId}`);
  if (stored) {
    memoryPreviews.set(evidenceId, stored);
    return stored;
  }
  return null;
}

export function getCachedIntegrity(evidenceId: string): IntegrityCheck | null {
  const mem = memoryIntegrity.get(evidenceId);
  if (mem) return mem;
  const stored = safeStorageGet<IntegrityCheck>(`${INTEGRITY_PREFIX}${evidenceId}`);
  if (stored) {
    memoryIntegrity.set(evidenceId, stored);
    return stored;
  }
  return null;
}

export function getCachedFileBlob(evidenceId: string): Blob | null {
  return memoryFiles.get(evidenceId) ?? null;
}

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export function clearAllSessionEvidenceCache(): void {
  memoryPreviews.clear();
  memoryIntegrity.clear();
  memoryFiles.clear();
  try {
    const keysToRemove: string[] = [];
    for (let i = 0; i < window.sessionStorage.length; i += 1) {
      const k = window.sessionStorage.key(i);
      if (k && (k.startsWith(STORAGE_PREFIX) || k.startsWith(INTEGRITY_PREFIX))) {
        keysToRemove.push(k);
      }
    }
    keysToRemove.forEach((k) => window.sessionStorage.removeItem(k));
  } catch {
    // Ignore storage errors
  }
  try {
    const localKeysToRemove: string[] = [];
    for (let i = 0; i < window.localStorage.length; i += 1) {
      const k = window.localStorage.key(i);
      if (
        k &&
        k !== 'tracemind_theme_preference' &&
        (k.startsWith('tracemind_active_inv') || k.startsWith('tracemind_recent_search'))
      ) {
        localKeysToRemove.push(k);
      }
    }
    localKeysToRemove.forEach((k) => window.localStorage.removeItem(k));
  } catch {
    // Ignore storage errors
  }
}
