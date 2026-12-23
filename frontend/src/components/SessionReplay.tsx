import { useEffect, useState } from 'react';
import { api } from '../api/client';

type Row = Awaited<ReturnType<typeof api.getIpdrRows>>['rows'][number];

function startTime(row: Row) {
  const value = row.fields.start_time_ist.trim()
    .replace(/^(\d{2})[/-](\d{2})[/-](\d{4}) /, '$3-$2-$1 ')
    .replace(' ', 'T');
  return Date.parse(/Z$|[+-]\d\d:?\d\d$/.test(value) ? value : value + '+05:30');
}

function Sessions({ investigationId, numbers }: { investigationId: string; numbers: number[] }) {
  const [rows, setRows] = useState<Row[]>([]);
  const [failed, setFailed] = useState(false);
  const [index, setIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  useEffect(() => {
    let active = true;
    void api.getIpdrRows(investigationId, numbers).then(result => {
      if (!active) return;
      const cited = result.rows.filter(row => numbers.includes(row.source_row));
      if (cited.length !== numbers.length || new Set(cited.map(row => row.source_row)).size !== numbers.length ||
          cited.some(row => !row.fields.start_time_ist || !Number.isFinite(startTime(row)))) {
        setFailed(true);
        return;
      }
      setRows(cited.sort((a, b) => startTime(a) - startTime(b)));
    }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [investigationId, numbers]);

  useEffect(() => {
    if (!playing) return;
    const timer = window.setTimeout(() => {
      setIndex(index + 1);
      if (index + 2 >= rows.length) setPlaying(false);
    }, 1800);
    return () => window.clearTimeout(timer);
  }, [playing, index, rows.length]);

  if (failed) return <p role="alert">Unable to order these sessions. Open the cited rows to compare them.</p>;
  const row = rows[index];
  if (!row) return <p role="status">Loading cited sessions…</p>;
  const fields = row.fields;
  return <div className="tm-elevated rounded p-3 space-y-2">
    <p aria-live="polite">Cited session {index + 1} of {rows.length} · {row.source_file} · Row {row.source_row}</p>
    <p>{fields.start_time_ist} – {fields.end_time_ist} IST</p>
    <p>{fields.msisdn} · {fields.public_ip}:{fields.public_port} → {fields.dest_ip}:{fields.dest_port} · {fields.protocol}</p>
    <div className="flex gap-3">
      <button type="button" disabled={!index} onClick={() => { setPlaying(false); setIndex(index - 1); }}>Previous</button>
      <button type="button" onClick={() => {
        if (index === rows.length - 1) setIndex(0);
        setPlaying(!playing);
      }}>{playing ? 'Pause' : index === rows.length - 1 ? 'Restart' : 'Play'}</button>
      <button type="button" disabled={index === rows.length - 1} onClick={() => { setPlaying(false); setIndex(index + 1); }}>Next</button>
    </div>
  </div>;
}

export function SessionReplay({ investigationId, numbers, label = 'Replay cited sessions' }: {
  investigationId: string; numbers: number[]; label?: string;
}) {
  const [open, setOpen] = useState(false);
  if (numbers.length < 2 || numbers.length > 50) return null;
  return <div>
    <button className="underline text-sm" type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
      {open ? 'Close session replay' : label}
    </button>
    {open && <Sessions key={investigationId} investigationId={investigationId} numbers={numbers} />}
  </div>;
}

export function SessionRange({ investigationId, count }: { investigationId: string; count: number }) {
  const [start, setStart] = useState('2');
  const first = Number(start);
  const valid = Number.isInteger(first) && first >= 2 && first <= count;
  return <section className="tm-surface rounded p-4 space-y-2 text-sm">
    <label>First CSV row <input type="number" min={2} max={count} value={start}
      className="tm-input rounded p-1" onChange={event => setStart(event.target.value)} /></label>
    {valid ? <p>Preview rows {first}–{Math.min(first + 19, count + 1)} by session start time.</p>
      : <p>Choose a row between 2 and {count}.</p>}
    {valid && <SessionReplay label="Replay selected rows" key={first} investigationId={investigationId}
      numbers={Array.from({ length: Math.min(20, count + 2 - first) }, (_, index) => first + index)} />}
  </section>;
}
