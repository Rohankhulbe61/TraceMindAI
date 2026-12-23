import { useEffect, useState } from 'react';
import { api } from '../api/client';
import { useWorkspace } from '../context/WorkspaceContext';
import type { CdrDeviceAnalysisResult, CdrIdentifierObservation, CdrSubscriberFallback } from '../types/api';

function SourceCitation({ observation }: { observation: CdrIdentifierObservation }) {
  const { openEvidenceViewer } = useWorkspace();
  return <div className="flex flex-wrap items-baseline gap-x-2 text-xs">
    <button type="button" className="max-w-full break-all text-left underline tm-touch"
      onClick={() => openEvidenceViewer(observation.evidence_id, observation.source_location, observation.record_id)}>
      {observation.filename}, {observation.source_location}
    </button>
    <time dateTime={observation.timestamp_utc}>
      {observation.timestamp_utc.replace('T', ' ').replace('+00:00', ' UTC')}
    </time>
  </div>;
}

export function CdrDeviceAnalysis({ investigationId, revision }: { investigationId: string; revision: number }) {
  const [fallback, setFallback] = useState<CdrSubscriberFallback>('none');
  const [snapshot, setSnapshot] = useState<{
    fallback: CdrSubscriberFallback;
    revision: number;
    data?: CdrDeviceAnalysisResult;
    error?: string;
  }>();

  useEffect(() => {
    let active = true;
    api.getCdrDevices(investigationId, fallback)
      .then((data) => { if (active) setSnapshot({ fallback, revision, data }); })
      .catch((error: unknown) => {
        if (active) setSnapshot({ fallback, revision, error: error instanceof Error ? error.message : 'Unable to load device analysis.' });
      });
    return () => { active = false; };
  }, [investigationId, fallback, revision]);

  const current = snapshot?.fallback === fallback && snapshot.revision === revision ? snapshot : undefined;
  const data = current?.data;

  return <section className="tm-surface min-w-0 rounded-lg p-4 space-y-3">
    <h2 className="font-semibold">IMEI and IMSI analysis</h2>
    <p className="text-sm">
      Compare device and SIM observations across all CDR files in this investigation.
      Use <code>subscriber_number</code> or <code>served_msisdn</code> to identify the number associated with the identifiers.
      Choose a fallback only if your exports consistently associate identifiers with that side of each record.
    </p>
    <label className="grid max-w-md gap-1 text-sm">When a subscriber number is missing
      <select className="tm-input rounded-md px-3 py-2 text-sm" value={fallback}
        onChange={(event) => setFallback(event.target.value as CdrSubscriberFallback)}>
        <option value="none">Leave the number unassigned</option>
        <option value="caller">Use the calling number</option>
        <option value="callee">Use the called number</option>
      </select>
    </label>
    {!current && <p role="status">Analyzing CDR devices and SIMs…</p>}
    {current?.error && <p role="alert">{current.error}</p>}
    {data && <>
      <p className="text-sm">
        {data.identifier_rows.toLocaleString()} identifier records across {data.source_count.toLocaleString()} CDR files
        with accepted rows · {data.unassigned_rows.toLocaleString()} identifier records without an assigned number
      </p>
      <div className="grid gap-4 lg:grid-cols-2">
        <section className="min-w-0 space-y-2">
          <h3 className="text-sm font-semibold">Shared devices ({data.shared_device_count.toLocaleString()})</h3>
          <p className="text-xs">An IMEI appears here when it is recorded with multiple numbers or IMSIs.</p>
          {data.shared_devices.length === 0 && <p className="text-sm">No shared devices found.</p>}
          {data.shared_devices.length < data.shared_device_count && <p className="text-xs">
            Showing {data.shared_devices.length} devices, ordered by the number of source files.
          </p>}
          <ul className="space-y-2">
            {data.shared_devices.map((device) => <li key={device.imei} className="rounded-md border border-[var(--border-subtle)] p-2">
              <details>
                <summary className="cursor-pointer text-sm">
                  <span className="font-mono">IMEI {device.imei}</span>
                  <span className="ml-2 text-xs">
                    {device.number_count} numbers · {device.imsi_count} SIMs · {device.source_count} files
                  </span>
                </summary>
                <ul className="mt-2 space-y-2">
                  {device.observations.map((observation) => <li key={observation.record_id} className="text-sm">
                    {observation.number ?? 'Unassigned number'} · IMSI {observation.imsi ?? 'Unavailable'}
                    <SourceCitation observation={observation} />
                  </li>)}
                </ul>
                <p className="mt-1 text-xs">Up to eight distinct number and IMSI examples.</p>
              </details>
            </li>)}
          </ul>
        </section>
        <section className="min-w-0 space-y-2">
          <h3 className="text-sm font-semibold">Observed SIM changes ({data.sim_change_count.toLocaleString()})</h3>
          <p className="text-xs">Consecutive observations of different IMSIs for the same assigned number.</p>
          {data.ambiguous_times > 0 && <p className="text-xs">
            Conflicting IMSIs broke the sequence at {data.ambiguous_times.toLocaleString()} number and timestamp combinations.
          </p>}
          {data.sim_changes.length === 0 && <p className="text-sm">No SIM changes found.</p>}
          {data.sim_changes.length < data.sim_change_count && <p className="text-xs">
            Showing the latest {data.sim_changes.length} changes.
          </p>}
          <ul className="space-y-2">
            {data.sim_changes.map(({ number, before, after }) => <li key={after.record_id}
              className="rounded-md border border-[var(--border-subtle)] p-2 space-y-1 text-sm">
              <p className="font-semibold">{number}</p>
              <div>Earlier IMSI <span className="font-mono">{before.imsi}</span><SourceCitation observation={before} /></div>
              <div>Later IMSI <span className="font-mono">{after.imsi}</span><SourceCitation observation={after} /></div>
            </li>)}
          </ul>
        </section>
      </div>
    </>}
  </section>;
}
