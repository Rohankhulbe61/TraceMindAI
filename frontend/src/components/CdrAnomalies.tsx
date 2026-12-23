import { useEffect, useState } from 'react';
import { api } from '../api/client';
import { useWorkspace } from '../context/WorkspaceContext';
import type { CdrAnomalyKind, CdrAnomalyResult, CdrSource } from '../types/api';
import { PaginationBar } from './PaginationBar';

const labels = {
  spike: 'Unusual call spike',
  short_calls: 'Repeated short calls',
  new_contact: 'New contact',
};

type Query = { party: string; kind: CdrAnomalyKind | 'all'; page: number };

function Finding({ finding, source }: { finding: CdrAnomalyResult['findings'][number]; source: CdrSource }) {
  const { openEvidenceViewer } = useWorkspace();
  const [page, setPage] = useState(1);
  const { rows, kind, contact, prior_calls } = finding;
  return <li className="rounded-md border border-[var(--border-subtle)] p-3 space-y-1">
    <h3 className="font-semibold">{labels[kind]}{contact && ` · ${contact}`}</h3>
    <p>{rows[0].timestamp_utc.replace('T', ' ').replace('+00:00', ' UTC')}</p>
    {prior_calls !== undefined && <p>
      {rows.length} calls in this UTC hour. The preceding 168 hours contained {prior_calls} calls
      ({(prior_calls / 168).toFixed(2)} per hour).
    </p>}
    <details>
      <summary className="cursor-pointer">Source rows ({rows.length}) · {source.filename}</summary>
      <ul className="divide-y divide-[var(--border-subtle)]">
        {rows.slice((page - 1) * 20, page * 20).map((row) => <li key={row.record_id}
          className="flex flex-wrap items-center gap-x-3 py-1 tabular-nums">
          <button type="button" className="underline tm-touch"
            onClick={() => openEvidenceViewer(source.id, row.source_location, row.record_id)}>
            {row.source_location}
          </button>
          <time dateTime={row.timestamp_utc}>{row.timestamp_utc.replace('T', ' ').replace('+00:00', ' UTC')}</time>
          <span>{row.caller} → {row.callee}</span>
          <span>{row.seconds === null ? 'Duration unknown' : `${row.seconds} s`}</span>
        </li>)}
      </ul>
      <PaginationBar page={page} pageSize={20} totalItems={rows.length} onPageChange={setPage} />
    </details>
  </li>;
}

export function CdrAnomalies({ investigationId, source }: { investigationId: string; source: CdrSource }) {
  const [draft, setDraft] = useState('');
  const [query, setQuery] = useState<Query>();
  const [result, setResult] = useState<CdrAnomalyResult>();
  const [error, setError] = useState('');
  function run(next: Query) {
    setError('');
    setResult(undefined);
    setQuery(next);
  }
  useEffect(() => {
    if (!query) return;
    let active = true;
    api.getCdrAnomalies(investigationId, source.id, query.party, query.kind, query.page)
      .then((data) => { if (active) setResult(data); })
      .catch((reason) => { if (active) setError(reason instanceof Error ? reason.message : 'Call analysis failed.'); });
    return () => { active = false; };
  }, [investigationId, source.id, query]);

  return <section className="tm-surface rounded-lg p-4 space-y-3 text-sm">
    <h2 className="text-base font-semibold">Call anomaly detection</h2>
    <p>Review calls in both directions for one number in the selected file. Rows without an event type count as calls.</p>
    <ul className="list-disc pl-5 space-y-1">
      <li>Spikes require at least five calls in one UTC hour and at least three times the previous seven days’ hourly average.</li>
      <li>Repeated short calls are groups of three calls lasting 1–10 seconds each with the same contact within ten minutes.</li>
      <li>New contacts first appear after the first 168 hourly intervals in this number’s call history. Spikes use the same initial history period.</li>
    </ul>
    <form className="flex flex-wrap gap-2 items-end" onSubmit={(event) => {
      event.preventDefault();
      if (draft.trim()) run({ party: draft.trim(), page: 1, kind: 'all' });
    }}>
      <label className="grid gap-1">Number to analyze
        <input type="tel" required maxLength={100} className="tm-input rounded-md px-3 py-2"
          value={draft} onChange={(event) => setDraft(event.target.value)} />
      </label>
      <button type="submit" className="tm-btn-glass tm-touch rounded-md px-3 py-2">Check for anomalies</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {query && !result && !error && <p role="status">Checking call history…</p>}
    {query && result && <>
      <p>{query.party} · {result.calls} calls reviewed · {result.excluded} other or unrecognized events excluded</p>
      <label className="flex flex-wrap gap-2 items-center">Finding type
        <select className="tm-input rounded-md px-3 py-2" value={query.kind}
          onChange={(event) => run({ ...query, kind: event.target.value as Query['kind'], page: 1 })}>
          <option value="all">All findings</option>
          {(Object.keys(labels) as CdrAnomalyKind[]).map((kind) =>
            <option key={kind} value={kind}>{labels[kind]} ({result.counts[kind]})</option>)}
        </select>
      </label>
      {!result.total && <p>No matching findings for this number.</p>}
      <ul className="space-y-2">{result.findings.map((finding) =>
        <Finding key={`${finding.kind}-${finding.rows[0].record_id}`} finding={finding} source={source} />)}
      </ul>
      <PaginationBar page={query.page} pageSize={10} totalItems={result.total} onPageChange={(page) => run({ ...query, page })} />
    </>}
  </section>;
}
