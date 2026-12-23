import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { TimelineEvent } from '../types/api';

type Props = {
  investigationId: string;
  openSource: (evidenceId: string, location: string, recordId: string) => void;
};

function SourceEvents({ investigationId, openSource }: Props) {
  const [events, setEvents] = useState<TimelineEvent[]>();
  const [failed, setFailed] = useState(false);
  const [index, setIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  useEffect(() => {
    let active = true;
    void api.getTimeline(investigationId).then(result => {
      if (!active) return;
      const collator = new Intl.Collator(undefined, { numeric: true });
      setEvents(result.events.filter(event => event.investigation_id === investigationId)
        .sort((a, b) => collator.compare(a.source_filename, b.source_filename) ||
          collator.compare(a.source_location, b.source_location)));
    }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [investigationId]);

  useEffect(() => {
    if (!playing || !events) return;
    const timer = window.setTimeout(() => {
      setIndex(index + 1);
      if (index + 2 >= events.length) setPlaying(false);
    }, 1800);
    return () => window.clearTimeout(timer);
  }, [playing, index, events]);

  if (failed) return <p role="alert">Unable to load source events. Close and reopen to retry.</p>;
  if (!events) return <p role="status">Loading source events…</p>;
  if (!events.length) return <p>No timeline events available.</p>;
  const event = events[index];
  return <div className="tm-elevated p-3 text-left rounded space-y-2">
    <p>Source order · {index + 1} of {events.length}</p>
    <button type="button" className="underline" onClick={() => {
      setPlaying(false);
      openSource(event.evidence_id, event.source_location, event.record_id);
    }}>{event.source_filename} · {event.source_location}</button>
    <p className="[overflow-wrap:anywhere]">{event.description}</p>
    {events.length > 1 && <div className="flex gap-3 flex-wrap">
      <button type="button" onClick={() => {
        if (index === events.length - 1) setIndex(0);
        setPlaying(!playing);
      }}>{playing ? 'Pause' : 'Play'}</button>
      <input type="range" aria-label="Source event" min={0} max={events.length - 1} value={index}
        onChange={e => { setPlaying(false); setIndex(Number(e.target.value)); }} />
    </div>}
  </div>;
}

export function SourceReplay(props: Props) {
  const [open, setOpen] = useState(false);
  return <div>
    <button type="button" aria-expanded={open} className="underline py-2" onClick={() => setOpen(!open)}>
      {open ? 'Close replay' : 'Replay source events'}
    </button>
    {open && <SourceEvents {...props} />}
  </div>;
}
