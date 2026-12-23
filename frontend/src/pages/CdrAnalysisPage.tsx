import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api/client';
import { CdrDeviceAnalysis } from '../components/CdrDeviceAnalysis';
import { CdrAnomalies } from '../components/CdrAnomalies';
import { CdrTowerAnalysis } from '../components/CdrTowerAnalysis';
import { CdrActivityHeatmap, CdrCommunicationGraph } from '../components/CdrVisualizations';
import { PaginationBar } from '../components/PaginationBar';
import { useWorkspace } from '../context/WorkspaceContext';
import type { CdrRecord, CdrSource, CdrSummary } from '../types/api';

const button = 'tm-btn-glass tm-touch rounded-md px-3 py-2 text-sm disabled:opacity-50';
const input = 'tm-input rounded-md px-3 py-2 text-sm';
const errorText = (error: unknown) => error instanceof Error ? error.message : 'Request failed.';

function CdrResults({ investigationId, source }: { investigationId: string; source: CdrSource }) {
  const [summary, setSummary] = useState<CdrSummary>();
  const [summaryError, setSummaryError] = useState('');
  const [result, setResult] = useState<{ records: CdrRecord[]; total: number }>();
  const [recordError, setRecordError] = useState('');
  const [draft, setDraft] = useState('');
  const [party, setParty] = useState('');
  const [page, setPage] = useState(1);
  const [downloadError, setDownloadError] = useState('');
  const quality = source.quality;

  useEffect(() => {
    let active = true;
    api.getCdrSummary(investigationId, source.id)
      .then((value) => { if (active) setSummary(value); })
      .catch((error) => { if (active) setSummaryError(errorText(error)); });
    return () => { active = false; };
  }, [investigationId, source.id]);

  useEffect(() => {
    let active = true;
    api.getCdrRecords(investigationId, source.id, page, party)
      .then((value) => { if (active) setResult(value); })
      .catch((error) => { if (active) setRecordError(errorText(error)); });
    return () => { active = false; };
  }, [investigationId, source.id, page, party]);

  function changeRecords(nextPage: number, nextParty = party) {
    if (page === nextPage && party === nextParty) return;
    setResult(undefined);
    setRecordError('');
    setPage(nextPage);
    setParty(nextParty);
  }

  return <>
    <section className="tm-surface rounded-lg p-4 space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">Import quality</h2>
        <button type="button" className={button} onClick={() => {
          setDownloadError('');
          void api.downloadOriginalEvidence(source.id, source.filename)
            .catch((error) => setDownloadError(errorText(error)));
        }}>Download original CSV</button>
      </div>
      {downloadError && <p role="alert">{downloadError}</p>}
      <p className="text-sm">
        {quality.rows_read.toLocaleString()} rows read · {quality.rows_accepted.toLocaleString()} accepted ·{' '}
        {quality.rows_rejected.toLocaleString()} rejected · {quality.duplicates.toLocaleString()} exact duplicates skipped
      </p>
      {quality.rows_rejected > 0 && <ul className="pl-5 list-disc text-sm">
        {Object.entries(quality.rejection_reasons).map(([reason, count]) =>
          <li key={reason}>{reason} ({count.toLocaleString()})</li>
        )}
      </ul>}
    </section>
    {summaryError && <p role="alert">{summaryError}</p>}
    {!summary && !summaryError && <p role="status">Loading summary…</p>}
    {summary && quality.rows_accepted > 0 && <>
      <dl className="grid gap-3 sm:grid-cols-3">
        {[
          ['Accepted records', quality.rows_accepted],
          ['Unique numbers', summary.unique_parties],
          [`Total duration in seconds (${summary.duration_count.toLocaleString()} records)`, summary.total_duration_seconds],
        ].map(([label, value]) => <div key={label} className="tm-surface rounded-lg p-4">
          <dt className="text-sm">{label}</dt>
          <dd className="text-2xl font-semibold tabular-nums">{value.toLocaleString()}</dd>
        </div>)}
      </dl>
      <CdrCommunicationGraph pairs={summary.top_pairs} pairCount={summary.pair_count} selectedParty={party}
        onSelectParty={(number) => {
          setDraft(number);
          changeRecords(1, number);
        }} />
      <CdrActivityHeatmap activity={summary.activity_utc} />
      <section className="tm-surface rounded-lg p-4 space-y-3">
        <h2 className="font-semibold">Most frequent event types</h2>
        <ul className="text-sm space-y-1">
          {Object.entries(summary.event_types).map(([type, count]) =>
            <li key={type} className="break-words">{type} · {count.toLocaleString()}</li>
          )}
        </ul>
      </section>
    </>}
    <CdrAnomalies investigationId={investigationId} source={source} />
    <CdrTowerAnalysis investigationId={investigationId} source={source} />
    <section className="tm-surface rounded-lg p-4 space-y-3">
      <h2 className="font-semibold">Source records</h2>
      <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
        event.preventDefault();
        changeRecords(1, draft.trim());
      }}>
        <label className="grid gap-1 text-sm">Calling or called number
          <input className={input} type="tel" maxLength={100} value={draft} onChange={(event) => setDraft(event.target.value)} />
        </label>
        <button className={button} type="submit">Filter records</button>
        {party && <button className={button} type="button" onClick={() => {
          setDraft('');
          changeRecords(1, '');
        }}>Clear filter</button>}
      </form>
      {recordError && <p role="alert">{recordError}</p>}
      {!result && !recordError && <p role="status">Loading records…</p>}
      {result && result.records.length === 0 && <p className="text-sm">No matching records.</p>}
      {result && result.records.length > 0 && <>
        <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="CDR records table">
          <table className="w-full text-left text-sm whitespace-nowrap">
            <thead><tr>
              {['CSV line', 'Time (UTC)', 'Calling number', 'Called number', 'Type', 'Direction', 'Seconds', 'IMEI', 'IMSI', 'Subscriber number', 'Cell ID'].map(
                (label) => <th key={label} scope="col" className="px-2 py-2">{label}</th>,
              )}
            </tr></thead>
            <tbody>{result.records.map((record) => <tr key={record.id} className="border-t border-[var(--border-subtle)]">
              {[
                record.source_location, record.timestamp_utc.replace('T', ' ').replace('+00:00', ''),
                record.caller, record.callee, record.event_type, record.direction,
                record.duration_seconds, record.imei, record.imsi, record.subscriber_number, record.cell_id,
              ].map((value, index) => <td key={index} className="px-2 py-2">{value === 0 ? 0 : value || '—'}</td>)}
            </tr>)}</tbody>
          </table>
        </div>
        <PaginationBar page={page} pageSize={25} totalItems={result.total} onPageChange={changeRecords} />
      </>}
    </section>
  </>;
}

function CdrInvestigation({ id }: { id: string }) {
  const { refreshInvestigations } = useWorkspace();
  const [sources, setSources] = useState<CdrSource[]>([]);
  const [selected, setSelected] = useState('');
  const [uploading, setUploading] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const source = sources.find((file) => file.id === selected) ?? sources[0];

  useEffect(() => {
    let active = true;
    api.listCdrSources(id)
      .then((files) => { if (active) setSources(files); })
      .catch((failure) => { if (active) setError(errorText(failure)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [id, revision]);

  return <div className="space-y-4">
    <form className="tm-surface rounded-lg p-4 space-y-3" onSubmit={async (event) => {
      event.preventDefault();
      const form = event.currentTarget;
      const field = form.elements.namedItem('cdr');
      const file = field instanceof HTMLInputElement ? field.files?.[0] : undefined;
      if (!file || uploading) return;
      setUploading(true);
      setError('');
      try {
        const health = await api.health();
        const [uploaded] = await api.uploadEvidence(id, [file], {
          requireCdr: true, storageMode: health.object_storage_backend === 'supabase' ? 'CLOUD' : 'LOCAL',
        });
        setSelected(uploaded.id);
        setLoading(true);
        setRevision((value) => value + 1);
        form.reset();
        void refreshInvestigations();
      } catch (failure) {
        setError(errorText(failure));
      } finally {
        setUploading(false);
      }
    }}>
      <h2 className="font-semibold">Import call detail records</h2>
      <p className="text-sm">
        Upload a UTF-8 CSV with <code>caller</code>, <code>callee</code>, <code>timestamp</code> and{' '}
        <code>duration_sec</code> columns. Use ISO timestamps with an offset, such as{' '}
        <code>2026-01-15T10:30:00+05:30</code>. Use <code>timestamp_ist</code> for local India times without an offset.
      </p>
      <div className="flex flex-wrap items-end gap-2">
        <label className="grid min-w-0 gap-1 text-sm">CDR CSV file
          <input className={`${input} max-w-full`} type="file" name="cdr" accept=".csv,text/csv" required disabled={uploading} />
        </label>
        <button className={button} type="submit" disabled={uploading || loading}>
          {uploading ? 'Importing…' : 'Import CSV'}
        </button>
      </div>
    </form>
    {error && <p role="alert" className="tm-surface rounded-lg p-4 text-sm">{error}</p>}
    {loading && <p role="status">Loading CDR sources…</p>}
    {!loading && !source && !error && <p className="tm-surface rounded-lg p-4 text-sm">No CDR sources in this investigation yet.</p>}
    {sources.length > 0 && <CdrDeviceAnalysis investigationId={id} revision={revision} />}
    {!loading && source && <>
      <label className="grid gap-1 text-sm sm:max-w-md">CDR source
        <select className={input} value={source.id} onChange={(event) => setSelected(event.target.value)}>
          {sources.map((file) => <option key={file.id} value={file.id}>{file.filename} ({file.id})</option>)}
        </select>
      </label>
      <CdrResults key={source.id} investigationId={id} source={source} />
    </>}
  </div>;
}

export function CdrAnalysisPage() {
  const { activeInvestigationId, workspaceUid, loadingInvestigations } = useWorkspace();
  if (loadingInvestigations && !activeInvestigationId) return <p role="status">Loading investigations…</p>;
  if (!activeInvestigationId) return <p className="tm-surface rounded-lg p-4 text-sm">
    Select or create an investigation in <Link to="/investigations" className="underline">Investigations</Link> to import CDR files.
  </p>;
  return <CdrInvestigation key={`${workspaceUid}/${activeInvestigationId}`} id={activeInvestigationId} />;
}
