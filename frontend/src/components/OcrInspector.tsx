import { useEffect, useState } from 'react';
import { fetchBlob, request } from '../api/client';

type Observation = {
  id: string; text: string; correction: string | null; confidence: number | null;
  provenance: { page: number; box: number[]; raster_size: number[]; source_size?: number[] };
};
type Details = { status: string; error: string; analysis_stale?: boolean; observations: Observation[] };

export function OcrInspector({ evidenceId, format }: { evidenceId: string; format: string }) {
  const [data, setData] = useState<Details | null>(null);
  const [url, setUrl] = useState('');
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');
  const [editing, setEditing] = useState('');
  const [text, setText] = useState('');
  const [reason, setReason] = useState('');
  useEffect(() => {
    let live = true;
    let objectUrl = '';
    setData(null); setUrl(''); setError(''); setSelected(''); setEditing('');
    const load = () => request<Details>('/api/evidence-extensions/ocr/' + encodeURIComponent(evidenceId))
      .then(d => { if (live) setData(d); return d; });
    void load().then(() => {
      if (format !== 'PDF') void fetchBlob('/api/evidence/' + encodeURIComponent(evidenceId) + '/download')
        .then(blob => { if (live) { objectUrl = URL.createObjectURL(blob); setUrl(objectUrl); } }).catch(() => {});
    }).catch(() => {});
    const timer = window.setInterval(() => { void load().catch(() => {}); }, 10000);
    return () => { live = false; clearInterval(timer); if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [evidenceId, format]);
  if (!data) return null;
  const current = data.observations.find(o => o.id === selected);
  const box = current?.provenance.box;
  const size = current?.provenance.source_size ?? current?.provenance.raster_size;
  const save = async () => {
    try {
      await request('/api/evidence-extensions/ocr/' + encodeURIComponent(evidenceId) + '/' + editing + '/correct',
        { method: 'POST', body: JSON.stringify({ text, reason }) });
      setData(await request<Details>('/api/evidence-extensions/ocr/' + encodeURIComponent(evidenceId)));
      setEditing(''); setReason(''); setError('Analysis marked stale. Run analysis again.');
    } catch (e) { setError(String(e)); }
  };
  return <section className="p-4 border-b space-y-2 text-sm overflow-auto max-h-[45vh]">
    <strong>OCR · {data.status}</strong> {data.error && <p>{data.error}</p>}
    {data.analysis_stale && <p role="status">Analysis is stale. Run analysis again.</p>}
    <p>Transcribed display text. Engine confidence does not establish truth.</p>
    {format === 'PDF' && current && size && <PdfRegion evidenceId={evidenceId} page={current.provenance.page} box={box} size={size} />}
    {url && <div className="relative inline-block max-w-full">
      <img src={url} alt="Original evidence" className="max-h-52 max-w-full" style={{ imageOrientation: 'none' }} />
      {box && size && <span className="absolute border-2 border-amber-400 pointer-events-none"
        style={{ left: box[0]/size[0]*100+'%', top: box[1]/size[1]*100+'%',
          width: (box[2]-box[0])/size[0]*100+'%', height: (box[3]-box[1])/size[1]*100+'%' }} />}
    </div>}
    {data.observations.map(o => <div key={o.id} className="border rounded p-2">
      <button onClick={() => setSelected(o.id)}>Page {o.provenance.page} · {o.correction ?? o.text}</button>
      <button className="ml-3 underline" onClick={() => { setEditing(o.id); setText(o.correction ?? o.text); }}>Correct</button>
      {editing === o.id && <div className="space-y-1">
        <input aria-label="Correction" value={text} onChange={e => setText(e.target.value)} />
        <input aria-label="Reason" placeholder="Reason" value={reason} onChange={e => setReason(e.target.value)} />
        <button disabled={!text || !reason} onClick={() => void save()}>Save correction</button>
      </div>}
    </div>)}
    {error && <p role="status">{error}</p>}
  </section>;
}


function PdfRegion({ evidenceId, page, box, size }: { evidenceId: string; page: number; box?: number[]; size: number[] }) {
  const [url, setUrl] = useState('');
  useEffect(() => {
    let live = true;
    let objectUrl = '';
    setUrl('');
    void fetchBlob('/api/evidence-extensions/ocr/' + encodeURIComponent(evidenceId) + '/page/' + page)
      .then(blob => { if (live) { objectUrl = URL.createObjectURL(blob); setUrl(objectUrl); } }).catch(() => {});
    return () => { live = false; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [evidenceId, page]);
  return url && <div className="relative inline-block max-w-full">
    <img src={url} alt={'PDF page ' + page} className="max-h-52 max-w-full" />
    {box && <span className="absolute border-2 border-amber-400 pointer-events-none"
      style={{ left: box[0]/size[0]*100+'%', top: box[1]/size[1]*100+'%',
        width: (box[2]-box[0])/size[0]*100+'%', height: (box[3]-box[1])/size[1]*100+'%' }} />}
  </div>;
}
