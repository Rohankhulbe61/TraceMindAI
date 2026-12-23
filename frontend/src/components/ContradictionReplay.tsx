import { useEffect, useState } from 'react';
import { api } from '../api/client';
import { apiTime } from '../lib/apiTime';
import type { ConsistencyFinding, TimelineEvent } from '../types/api';

type Props = {
  finding: ConsistencyFinding;
  review?: {
    saving: boolean;
    notes: string;
    edit: (notes: string) => void;
    submit: (status: Exclude<ConsistencyFinding['review_status'], 'PENDING'>) => void;
  };
  openSource: (evidenceId: string, location?: string, recordId?: string) => void;
};

function Replay({ finding, openSource, review }: Props) {
  const [events, setEvents] = useState<TimelineEvent[]>([]);
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [attempt, setAttempt] = useState(0);
  const [step, setStep] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);

  useEffect(() => {
    let active = true;
    void api.getTimeline(finding.investigation_id).then(
      (result) => {
        if (!active) return;
        setEvents(result.events.filter((event) =>
          event.investigation_id === finding.investigation_id &&
          (event.record_id === finding.record_a_id || event.record_id === finding.record_b_id)
        ));
        setStatus('ready');
      },
      () => { if (active) setStatus('error'); },
    );
    return () => { active = false; };
  }, [attempt, finding.investigation_id, finding.record_a_id, finding.record_b_id]);

  const sources = [
    { id: finding.record_a_id, evidenceId: finding.record_a_evidence_id, name: finding.record_a_source,
      location: finding.record_a_location, summary: finding.record_a_summary },
    { id: finding.record_b_id, evidenceId: finding.record_b_evidence_id, name: finding.record_b_source,
      location: finding.record_b_location, summary: finding.record_b_summary },
  ].filter(source => source.id && source.evidenceId).map((source) => {
    const matches = events.filter((event) => event.record_id === source.id && event.evidence_id === source.evidenceId);
    const event = matches.length === 1 ? matches[0] : undefined;
    const timestamp = event?.normalized_timestamp;
    const time = timestamp ? apiTime(timestamp).getTime() : NaN;
    return { ...source, event, time, ambiguous: matches.length > 1 };
  });
  const dated = sources.filter((source) => Number.isFinite(source.time)).sort((a, b) => a.time - b.time);
  const ordered = dated.length === 2 && dated[0].time !== dated[1].time;

  useEffect(() => {
    if (!playing || step !== 0) return;
    const timer = window.setTimeout(() => {
      setStep(1);
      setPlaying(false);
    }, 1800 / speed);
    return () => window.clearTimeout(timer);
  }, [playing, speed, step]);

  function seek(next: number) {
    setPlaying(false);
    setStep(next);
  }

  return (
    <section aria-label="Contradiction replay" className="tm-elevated rounded-md p-4 space-y-3">
      <h3 className="font-semibold">{finding.title}</h3>
      {status === 'loading' && <p role="status">Loading timeline events…</p>}
      {status === 'error' && (
        <p role="status">Timeline unavailable.{' '}
          <button type="button" className="underline" onClick={() => {
            setStatus('loading');
            setAttempt((value) => value + 1);
          }}>Retry</button>
        </p>
      )}
      {status === 'ready' && (
          <>
            {!ordered && <p role="status">{sources.length === 2
              ? 'Chronological order is unavailable. Replay follows record A then record B.'
              : 'Single source. Replay moves from the record to the finding.'}</p>}
            <ol className="flex flex-wrap gap-3">
              {(ordered ? dated : sources).map((source, index) => (
                <li key={source.id}>
                  <button type="button" className="tm-input rounded px-2 py-1"
                    aria-current={step === index ? 'step' : undefined} onClick={() => seek(index)}>
                    {ordered ? new Date(source.time).toISOString() : 'Record ' + (index === 0 ? 'A' : 'B')} · {source.name}
                  </button>
                </li>
              ))}
            </ol>
            <div className="flex flex-wrap items-center gap-3">
              <button type="button" disabled={step === 0} onClick={() => seek(0)}>Previous</button>
              <button type="button" onClick={() => {
                if (playing) setPlaying(false);
                else {
                  setStep(0);
                  setPlaying(true);
                }
              }}>{playing ? 'Pause' : step === 1 ? 'Restart replay' : ordered ? 'Play' : 'Play walkthrough'}</button>
              <button type="button" disabled={step === 1} onClick={() => seek(1)}>Next</button>
              <label>Replay position <input type="range" min={0} max={1} value={step}
                onChange={(event) => seek(Number(event.target.value))} /></label>
              <label>Speed <select value={speed} onChange={(event) => setSpeed(Number(event.target.value))}>
                <option value={0.5}>0.5×</option><option value={1}>1×</option><option value={2}>2×</option>
              </select></label>
            </div>
            <p role="status">{step === 0 ? 'First source event' : 'Flagged discrepancy · playback paused'}</p>
          </>
      )}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        {(ordered ? dated : sources).map((source, index) => (
          <article key={source.id} className={`tm-surface rounded-md p-3 space-y-2 [overflow-wrap:anywhere] ${index === step ? 'ring-2 ring-current' : ''}`}>
            <h4 className="font-semibold">{source.name} · {source.location}</h4>
            {source.event && (
              <p className="text-xs">
                Source time {source.event.original_timestamp || 'unavailable'} · {source.event.timezone_info}
                {' · '}{source.event.timestamp_status.replace(/_/g, ' ').toLowerCase()}
                {source.event.discrepancy_note && ` · ${source.event.discrepancy_note}`}
                {' · '}{source.event.uncertainty_note}
              </p>
            )}
            {status === 'ready' && !Number.isFinite(source.time) && (
              <p className="text-xs">{source.ambiguous ? 'Multiple timeline events for this record' : 'No usable normalized timestamp'}</p>
            )}
            <p className="text-sm whitespace-pre-wrap">{source.summary}</p>
            {source.evidenceId && <button type="button" className="underline"
              onClick={() => openSource(source.evidenceId!, source.location ?? undefined, source.id ?? undefined)}>
              Open source
            </button>}
          </article>
        ))}
      </div>
      {(status === 'error' || step === 1) && (
        <div className="space-y-1 text-sm">
          <p>{finding.explanation}</p>
          <p>{finding.uncertainty_indicator}</p>
          {finding.resolution_status && <p>{finding.resolution_status.replace(/_/g, ' ')}</p>}
        </div>
      )}
      <p className="text-xs">Review status · {finding.review_status.toLowerCase()}</p>
      {review && (
        <fieldset disabled={review.saving} className="space-y-2 text-sm">
          <legend>Review this finding</legend>
          <input className="tm-input w-full rounded p-2" aria-label="Replay review notes"
            placeholder="Investigator notes" value={review.notes} onChange={e => review.edit(e.target.value)} />
          <div className="flex flex-wrap gap-2">
            <button type="button" className="tm-input rounded px-3 py-1" onClick={() => review.submit('ACCEPTED')}>Accept</button>
            <button type="button" className="tm-input rounded px-3 py-1" onClick={() => review.submit('INCONCLUSIVE')}>Inconclusive</button>
            <button type="button" className="tm-input rounded px-3 py-1" onClick={() => review.submit('REJECTED')}>Dismiss</button>
            {review.saving && <span role="status">Saving decision…</span>}
          </div>
        </fieldset>
      )}
    </section>
  );
}

export function ContradictionReplay(props: Props) {
  const [expanded, setExpanded] = useState(false);
  return (
    <div className="space-y-3">
      <button type="button" className="tm-input rounded px-3 py-1.5 text-sm"
        aria-expanded={expanded} onClick={() => setExpanded((value) => !value)}>
        {expanded ? 'Close replay' : props.finding.record_b_id ? 'Replay contradiction' : 'Replay finding'}
      </button>
      {expanded && <Replay {...props} />}
    </div>
  );
}
