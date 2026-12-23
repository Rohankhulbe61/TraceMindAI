import { useEffect, useState } from 'react';
import { api } from '../api/client';
import { useWorkspace } from '../context/WorkspaceContext';
import type { CdrSource, CdrSubscriberFallback, CdrTowerAnalysisResult, CdrTowerCitation } from '../types/api';
import { CdrTowerMap } from './CdrTowerMap';

const buttonStyle = 'tm-btn-glass tm-touch rounded-md px-3 py-2 text-sm disabled:opacity-50';
const inputStyle = 'tm-input rounded-md px-3 py-2 text-sm';
const playbackDelayMs = 1200;

function displayTimestamp(timestamp: string) {
  return timestamp.replace('T', ' ').replace('+00:00', ' UTC');
}

function TowerPlayback({ data, source }: { data: CdrTowerAnalysisResult; source: CdrSource }) {
  const { openEvidenceViewer } = useWorkspace();
  const [position, setPosition] = useState(0);
  const [playing, setPlaying] = useState(false);
  const end = data.steps.length - 1;
  const step = data.steps[position];

  useEffect(() => {
    if (!playing || position >= end) return;
    const timer = window.setTimeout(() => {
      const next = position + 1;
      setPosition(next);
      if (next === end) setPlaying(false);
    }, playbackDelayMs);
    return () => window.clearTimeout(timer);
  }, [playing, position, end]);

  function jump(index: number) {
    setPlaying(false);
    setPosition(index);
  }

  function openCitation(citation: CdrTowerCitation) {
    openEvidenceViewer(source.id, citation.source_location, citation.record_id);
  }

  if (!step) return <p className="text-sm">No tower observations for this subscriber in the selected file.</p>;
  const activeTowers = new Set(step.observations.map((observation) => observation.tower_index));
  return <div className="space-y-3">
    <p className="text-sm">
      {data.observation_count.toLocaleString()} tower observations · {data.total_steps.toLocaleString()} timeline steps
      {data.steps.length < data.total_steps && ` · Showing the first ${data.steps.length.toLocaleString()} steps`}
    </p>
    <CdrTowerMap towers={data.towers} activeTowers={activeTowers} />
    <div className="rounded-md border border-[var(--border-subtle)] p-3 space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className={buttonStyle} disabled={position === 0} onClick={() => jump(position - 1)}>
          Previous tower step
        </button>
        <button type="button" className={buttonStyle} disabled={end < 1} onClick={() => {
          if (playing) {
            setPlaying(false);
          } else {
            if (position === end) setPosition(0);
            setPlaying(true);
          }
        }}>
          {playing ? 'Pause playback' : position === end && end > 0 ? 'Replay towers' : 'Play towers'}
        </button>
        <button type="button" className={buttonStyle} disabled={position === end} onClick={() => jump(position + 1)}>
          Next tower step
        </button>
      </div>
      <label className="grid gap-1 text-sm">
        Tower timeline position
        <input type="range" min={0} max={end} value={position} disabled={end < 1}
          aria-valuetext={`Step ${position + 1} of ${data.steps.length}, ${displayTimestamp(step.timestamp_utc)}`}
          onChange={(event) => jump(Number(event.target.value))}
          style={{ accentColor: 'var(--accent-primary)' }} />
      </label>
      <p className="text-sm tabular-nums" aria-live={playing ? 'off' : 'polite'}>
        Step {position + 1} of {data.steps.length} ·{' '}
        <time dateTime={step.timestamp_utc}>{displayTimestamp(step.timestamp_utc)}</time>
      </p>
      {step.tower_count > 1 && <p className="text-xs">
        {step.tower_count} towers share this timestamp. Their order is unknown.
        {step.tower_count > step.observations.length && ` Showing ${step.observations.length}.`}
      </p>}
      <ul className="space-y-2">
        {step.observations.map((observation) => {
          const tower = data.towers[observation.tower_index];
          const coordinateSource = tower.coordinate_source;
          const scope = [
            tower.operator, tower.plmn && `PLMN ${tower.plmn}`,
            tower.lac && `LAC ${tower.lac}`, tower.tac && `TAC ${tower.tac}`,
          ].filter(Boolean).join(' · ');
          return <li key={observation.record_id} className="text-sm">
            <p className="break-words"><strong>Cell {tower.cell_id}</strong>{scope && ` · ${scope}`}</p>
            <p className="text-xs">
              {tower.coordinate_status === 'mapped' && `Reported coordinates ${tower.latitude}, ${tower.longitude}`}
              {tower.coordinate_status === 'missing' && 'No usable tower coordinates reported'}
              {tower.coordinate_status === 'conflicting' && 'Conflicting coordinates reported for this tower'}
            </p>
            <div className="flex flex-wrap gap-x-3 text-xs">
              <button type="button" className="tm-touch underline" onClick={() => openCitation(observation)}>
                Tower observation · {observation.source_location}
              </button>
              {coordinateSource && coordinateSource.record_id !== observation.record_id && (
                <button type="button" className="tm-touch underline" onClick={() => openCitation(coordinateSource)}>
                  Coordinate source · {coordinateSource.source_location}
                </button>
              )}
            </div>
          </li>;
        })}
      </ul>
    </div>
    <details className="text-sm">
      <summary className="cursor-pointer">View timeline steps</summary>
      <ol className="mt-2 max-h-64 space-y-1 overflow-y-auto">
        {data.steps.map((frame, index) => <li key={frame.timestamp_utc}>
          <button type="button" className="tm-touch break-words text-left underline"
            aria-current={index === position ? 'step' : undefined} onClick={() => jump(index)}>
            {displayTimestamp(frame.timestamp_utc)} · {frame.observations.map(
              (observation) => data.towers[observation.tower_index].cell_id,
            ).join(', ')}
          </button>
        </li>)}
      </ol>
    </details>
  </div>;
}

export function CdrTowerAnalysis({ investigationId, source }: { investigationId: string; source: CdrSource }) {
  const [number, setNumber] = useState('');
  const [fallback, setFallback] = useState<CdrSubscriberFallback>('none');
  const [query, setQuery] = useState<{ number: string; fallback: CdrSubscriberFallback }>();
  const [result, setResult] = useState<CdrTowerAnalysisResult>();
  const [error, setError] = useState('');

  useEffect(() => {
    if (!query) return;
    let active = true;
    api.getCdrTowers(investigationId, source.id, query.number, query.fallback)
      .then((data) => { if (active) setResult(data); })
      .catch((failure: unknown) => {
        if (active) setError(failure instanceof Error ? failure.message : 'Unable to load tower observations.');
      });
    return () => { active = false; };
  }, [investigationId, source.id, query]);

  return <section className="tm-surface min-w-0 rounded-lg p-4 space-y-3">
    <h2 className="font-semibold">Cell tower analysis</h2>
    <p className="text-sm">
      Replay changes in the reported cell towers for one subscriber in {source.filename}. Consecutive observations
      of the same tower are grouped. Markers show reported tower coordinates, and playback uses a fixed pace.
    </p>
    <p className="text-xs">
      Include <code>cell_id</code>, <code>tower_latitude</code>, and <code>tower_longitude</code> to map tower locations.
      Include operator, PLMN, LAC, or TAC when available to distinguish reused cell IDs. Tower observations do not
      establish the subscriber’s exact location or route.
    </p>
    <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
      event.preventDefault();
      if (!number.trim()) return;
      setResult(undefined);
      setError('');
      setQuery({ number: number.trim(), fallback });
    }}>
      <label className="grid gap-1 text-sm">Tower subscriber number
        <input className={inputStyle} type="tel" maxLength={100} required value={number}
          onChange={(event) => setNumber(event.target.value)} />
      </label>
      <label className="grid gap-1 text-sm">If the row has no subscriber number
        <select className={inputStyle} value={fallback} onChange={(event) => setFallback(event.target.value as CdrSubscriberFallback)}>
          <option value="none">Leave the number unassigned</option>
          <option value="caller">Use the calling number</option>
          <option value="callee">Use the called number</option>
        </select>
      </label>
      <button className={buttonStyle} type="submit">Load tower timeline</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {query && !result && !error && <p role="status">Loading tower observations…</p>}
    {result && query && <>
      <p className="text-sm font-semibold">Timeline for {query.number}</p>
      <TowerPlayback data={result} source={source} />
    </>}
  </section>;
}
