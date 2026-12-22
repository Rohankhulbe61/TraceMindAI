import { useEffect, useRef, useState } from 'react';
import { api, sarvamTools } from '../api/client';
import type { EvidenceFile } from '../types/api';

const languages = [
  ['en-IN', 'English'], ['hi-IN', 'Hindi'], ['bn-IN', 'Bengali'], ['ta-IN', 'Tamil'],
  ['te-IN', 'Telugu'], ['kn-IN', 'Kannada'], ['ml-IN', 'Malayalam'], ['mr-IN', 'Marathi'],
  ['gu-IN', 'Gujarati'], ['pa-IN', 'Punjabi'], ['od-IN', 'Odia'],
];
type Tab = 'Documents' | 'Audio' | 'Search' | 'Language';

function transcriptText(value: unknown): string {
  if (!value || typeof value !== 'object') return '';
  if ('transcript' in value && typeof value.transcript === 'string') return value.transcript;
  for (const child of Object.values(value)) {
    const found = transcriptText(child);
    if (found) return found;
  }
  return '';
}

export function SarvamTools({ caseId, onChat, initialText = '' }: {
  caseId: string; onChat: (text: string) => void; initialText?: string;
}) {
  const [tab, setTab] = useState<Tab>(initialText ? 'Language' : 'Documents');
  const [files, setFiles] = useState<EvidenceFile[]>([]);
  const [evidence, setEvidence] = useState('');
  const [mode, setMode] = useState<'parse' | 'extract'>('parse');
  const [audioFile, setAudioFile] = useState<File | null>(null);
  const [ticket, setTicket] = useState('');
  const [status, setStatus] = useState('');
  const [result, setResult] = useState<unknown>(null);
  const [text, setText] = useState(initialText.slice(0, 2000));
  const [language, setLanguage] = useState('en-IN');
  const [query, setQuery] = useState('');
  const [hits, setHits] = useState<Awaited<ReturnType<typeof sarvamTools.search>> | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [recording, setRecording] = useState(false);
  const recorder = useRef<MediaRecorder | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const player = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    let current = true;
    if (caseId) api.listEvidence({ investigation_id: caseId, file_format: 'PDF' })
      .then(list => { if (current) setFiles(list.filter(f => f.file_size <= 10 * 1024 ** 2)); })
      .catch(() => { if (current) setError('Could not load case documents.'); });
    return () => {
      current = false;
      if (recorder.current?.state === 'recording') recorder.current.stop();
      stream.current?.getTracks().forEach(t => t.stop());
      player.current?.pause();
    };
  }, [caseId]);

  async function run(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setError('');
    try { await action(); }
    catch (err) { setError(err instanceof Error ? err.message : 'Sarvam request failed.'); }
    finally { setBusy(false); }
  }

  async function record() {
    if (recording) { recorder.current?.stop(); setRecording(false); return; }
    try {
      if (!navigator.mediaDevices || typeof MediaRecorder === 'undefined') throw new Error('Recording is unavailable in this browser.');
      const media = await navigator.mediaDevices.getUserMedia({ audio: true });
      stream.current = media;
      const mimeType = ['audio/webm', 'audio/mp4'].find(t => MediaRecorder.isTypeSupported(t));
      const rec = new MediaRecorder(media, mimeType ? { mimeType } : undefined);
      const chunks: BlobPart[] = [];
      rec.ondataavailable = e => { if (e.data.size) chunks.push(e.data); };
      rec.onstop = () => {
        const ext = rec.mimeType.includes('mp4') ? 'm4a' : 'webm';
        setAudioFile(new File(chunks, `recording.${ext}`, { type: rec.mimeType }));
        media.getTracks().forEach(t => t.stop());
      };
      recorder.current = rec; rec.start(); setRecording(true); setError('');
    } catch (err) {
      stream.current?.getTracks().forEach(t => t.stop());
      setError(err instanceof Error ? err.message : 'Microphone unavailable.');
    }
  }

  function startJob(job: { ticket: string; status: string }) {
    setTicket(job.ticket); setStatus(job.status); setResult(null);
  }

  return <div className="sarvam-tools">
    <div className="sarvam-actions" aria-label="Tool sections">
      {(['Documents', 'Audio', 'Search', 'Language'] as Tab[]).map(t =>
        <button key={t} aria-pressed={tab === t} onClick={() => { setTab(t); setError(''); }}>{t}</button>)}
    </div>
    <small>Each processing action sends the selected content to Sarvam and uses credits.</small>
    {tab === 'Documents' && <>
      <p>Parse a PDF or extract its title, dates and references. Limit 5 pages per file.</p>
      {!caseId ? <p>Select a case first.</p> : <>
        <select value={evidence} onChange={e => setEvidence(e.target.value)} aria-label="PDF evidence">
          <option value="">Choose case PDF</option>
          {files.map(f => <option key={f.id} value={f.id}>{f.original_filename}</option>)}
        </select>
        <select value={mode} onChange={e => setMode(e.target.value as 'parse' | 'extract')} aria-label="Document operation">
          <option value="parse">Parse document</option><option value="extract">Extract fields</option>
        </select>
        <button disabled={!evidence || busy} onClick={() => void run(async () =>
          startJob(await sarvamTools.document(evidence, mode)))}>Send PDF to Sarvam</button>
      </>}
    </>}
    {tab === 'Audio' && <>
      <p>Transcribe a recording with speaker labels and timestamps. Maximum 20 MB.</p>
      <input type="file" accept=".wav,.mp3,.m4a,.ogg,.flac,.webm,.aac" onChange={e => setAudioFile(e.target.files?.[0] || null)} />
      <button onClick={() => void record()}>{recording ? 'Stop recording' : 'Record microphone'}</button>
      {audioFile && <small>{audioFile.name}</small>}
      <button disabled={!audioFile || recording || busy} onClick={() => void run(async () => {
        if (audioFile) startJob(await sarvamTools.audio(audioFile));
      })}>Send audio to Sarvam</button>
    </>}
    {(tab === 'Documents' || tab === 'Audio') && ticket && <>
      <p>Job status · {status}</p>
      <button disabled={busy} onClick={() => void run(async () => {
        const job = await sarvamTools.job(ticket); setStatus(job.status); setResult(job.result);
      })}>Check job</button>
      {result != null && <pre>{JSON.stringify(result, null, 2)}</pre>}
      {transcriptText(result) && <button onClick={() => onChat(transcriptText(result).slice(0, 2000))}>
        Use transcript in chat</button>}
    </>}
    {tab === 'Search' && <>
      <p>Search up to 500 records in the selected case. Sarvam ranks a shortlist of 40.</p>
      <input value={query} maxLength={300} onChange={e => setQuery(e.target.value)} placeholder="Describe what to find" />
      <button disabled={!caseId || query.trim().length < 2 || busy} onClick={() => void run(async () =>
        setHits(await sarvamTools.search(caseId, query.trim())))}>Search with Sarvam</button>
      {hits && <><small>Considered {hits.considered} records, sent {hits.sent} excerpts.</small>
        {hits.results.map(r => <article className="brief-card" key={r.record_id}>
          <strong>{r.source} · {r.location}</strong><p>{r.text}</p><small>Similarity {r.score}</small>
        </article>)}</>}
    </>}
    {tab === 'Language' && <>
      <textarea value={text} maxLength={2000} onChange={e => setText(e.target.value)} placeholder="Enter text or paste a reply" />
      <select value={language} onChange={e => setLanguage(e.target.value)} aria-label="Language">
        {languages.map(([code, label]) => <option value={code} key={code}>{label}</option>)}
      </select>
      <button disabled={!text.trim() || busy} onClick={() => void run(async () => {
        const translated = await sarvamTools.translate(text, language); setText(translated.text);
      })}>Translate</button>
      <button disabled={!text.trim() || busy} onClick={() => void run(async () => {
        const spoken = await sarvamTools.speak(text, language);
        player.current?.pause();
        const audio = new Audio('data:audio/wav;base64,' + spoken.audio);
        player.current = audio; await audio.play();
      })}>Read aloud</button>
      <button onClick={() => player.current?.pause()}>Stop audio</button>
    </>}
    {error && <p role="alert">{error}</p>}
  </div>;
}
