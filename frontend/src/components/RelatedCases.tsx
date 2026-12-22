import { useEffect, useState } from 'react';
import { request } from '../api/client';

type Source = { observation_id: string; investigation_id: string; evidence_id: string; record_id: string; value: string; filename: string; uploaded_at: string };
type Link = { id: string; status: string; kind: string; sources: Source[]; independent_files: boolean; uncertainty: string };

export function RelatedCases({ investigationId }: { investigationId: string }) {
  const [enabled, setEnabled] = useState(false);
  const [links, setLinks] = useState<Link[]>([]);
  const [message, setMessage] = useState('');
  const [offset, setOffset] = useState(0);
  const path = '/api/evidence-extensions/links/' + encodeURIComponent(investigationId);
  useEffect(() => {
    let live = true;
    void request<{ historical_linking: boolean }>('/api/evidence-extensions/capabilities')
      .then(c => { if (live) setEnabled(c.historical_linking); }).catch(() => {});
    return () => { live = false; };
  }, []);
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    void request<Link[]>(path + '?offset=' + offset).then(r => { if (live) setLinks(r); })
      .catch(e => { if (live) setMessage(String(e)); });
    return () => { live = false; };
  }, [enabled, path, offset]);
  const decide = async (id: string, status: string) => {
    try {
      await request(path + '/' + id, { method: 'POST', body: JSON.stringify({ status }) });
      setLinks(await request<Link[]>(path + '?offset=' + offset));
    } catch (e) { setMessage(String(e)); }
  };
  const correct = async (linkId: string, observationId: string) => {
    const reason = window.prompt('Why should this source identifier be corrected?');
    if (!reason?.trim()) return;
    try {
      await request(path + '/' + linkId + '/source-correction', { method: 'POST',
        body: JSON.stringify({ observation_id: observationId, reason }) });
      setLinks(await request<Link[]>(path + '?offset=' + offset));
      setMessage('Source match withdrawn. Original evidence remains unchanged.');
    } catch (e) { setMessage(String(e)); }
  };
  const index = async () => {
    try {
      let cursor: string | null = '';
      while (cursor !== null) {
        const page: { next_cursor: string | null } = await request('/api/evidence-extensions/index/' +
          encodeURIComponent(investigationId) + '?after=' + encodeURIComponent(cursor), { method: 'POST' });
        cursor = page.next_cursor;
      }
      setLinks(await request<Link[]>(path + '?offset=0')); setOffset(0); setMessage('Index updated.');
    } catch (e) { setMessage(String(e)); }
  };
  if (!enabled) return null;
  return <section className="rounded-lg p-4 tm-surface space-y-2 text-sm">
    <h2 className="font-semibold">Related Historical Cases</h2>
    <button className="underline" onClick={() => void index()}>Index existing records</button>
    {links.map(l => <article key={l.id} className="border rounded p-2">
      <strong>{l.kind} · {l.status}</strong>
      {l.sources.map(s => <p key={s.record_id}>{s.investigation_id} · {s.filename} · {s.value} · {s.uploaded_at}
        <small className="block">Record {s.record_id}</small>
        <button className="underline" onClick={() => void correct(l.id, s.observation_id)}>Correct source match</button></p>)}
      <p>{l.uncertainty} {!l.independent_files && 'Identical files are not independent corroboration.'}</p>
      {['ACCEPTED', 'REJECTED'].map(status => <button key={status} className="mr-3 underline"
        onClick={() => void decide(l.id, status)}>{status}</button>)}
    </article>)}
    {offset > 0 && <button onClick={() => setOffset(Math.max(0, offset-50))}>Previous</button>}
    {links.length === 50 && <button onClick={() => setOffset(offset+50)}>Next</button>}
    {message && <p role="status">{message}</p>}
  </section>;
}
