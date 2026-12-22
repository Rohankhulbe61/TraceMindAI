import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { AudioLines, Copy, Download, FileUp, Save, Search, Trash2 } from 'lucide-react';
import { fetchBlob, request } from '../api/client';
import { useWorkspace } from '../context/WorkspaceContext';
import './transcription.css';

type Segment = { start: number; end: number; text: string; speaker: string | null; words: { start: number; end: number; text: string }[] };
type Job = {
  id: string; investigation_id: string; filename: string; media_type: 'audio' | 'video';
  size_bytes: number; status: 'QUEUED' | 'RUNNING' | 'COMPLETED' | 'FAILED'; progress: number;
  language: string | null; duration: number | null; segments: Segment[]; error: string | null; preview_error?: string | null;
};
const base = '/api/transcriptions';
const formats = ['txt', 'pdf', 'docx', 'srt', 'vtt', 'json'];
const accept = '.mp3,.wav,.m4a,.aac,.flac,.ogg,.webm,.mp4,.mkv,.mov,.avi';
export function formatTime(value: number) {
  const seconds = Math.max(0, Math.floor(value || 0));
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map(n => String(n).padStart(2, '0')).join(':');
}
const plain = (segments: Segment[]) => segments.map(s => (s.speaker ? s.speaker + ': ' : '') + s.text).join('\n');
const message = (e: unknown) => e instanceof Error ? e.message : 'Request failed.';

function Waveform({ url, player, seek }: { url: string; player: RefObject<HTMLMediaElement | null>; seek: (t: number) => void }) {
  const [bars, setBars] = useState<number[]>([]);
  const [position, setPosition] = useState(0);
  useEffect(() => {
    let live = true;
    let context: AudioContext | null = null;
    setBars([]); setPosition(0);
    if (url && typeof AudioContext !== 'undefined') {
      void (async () => {
        try {
          const bytes = await (await fetch(url)).arrayBuffer();
          if (!live) return;
          context = new AudioContext();
          const decoded = await context.decodeAudioData(bytes);
          const samples = decoded.getChannelData(0);
          const step = Math.max(1, Math.floor(samples.length / 80));
          const peaks = Array.from({ length: 80 }, (_, i) => {
            let peak = 0;
            for (let j = i * step; j < Math.min((i + 1) * step, samples.length); j += Math.max(1, Math.floor(step / 100))) {
              peak = Math.max(peak, Math.abs(samples[j]));
            }
            return peak;
          });
          const max = Math.max(...peaks, .001);
          if (live) setBars(peaks.map(p => p / max));
        } catch { /* Some browser codecs cannot be decoded for a waveform. */ }
        finally { if (context && context.state !== 'closed') void context.close(); }
      })();
    }
    return () => { live = false; };
  }, [url]);
  useEffect(() => {
    const media = player.current;
    if (!media) return;
    const update = () => setPosition(media.duration ? media.currentTime / media.duration : 0);
    media.addEventListener('timeupdate', update);
    return () => media.removeEventListener('timeupdate', update);
  }, [player, url]);
  if (!bars.length) return null;
  return <div className="transcript-waveform" aria-label="Audio waveform">
    <div aria-hidden="true">{bars.map((bar, i) => <span key={i}
      className={i / bars.length <= position ? 'played' : ''} style={{ height: 3 + bar * 28 }} />)}</div>
    <input type="range" aria-label="Seek recording" min={0} max={1000} value={Math.round(position * 1000)}
      onChange={e => { const duration = player.current?.duration; if (duration && Number.isFinite(duration)) seek(Number(e.target.value) / 1000 * duration); }} />
  </div>;
}

export function TranscriptionPage() {
  const { investigations, activeInvestigationId, setActiveInvestigationId, notify } = useWorkspace();
  const [jobs, setJobs] = useState<Job[]>([]);
  const [selected, setSelected] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [language, setLanguage] = useState('auto');
  const [words, setWords] = useState(false);
  const [diarize, setDiarize] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [draft, setDraft] = useState<Segment[]>([]);
  const [dirty, setDirty] = useState(false);
  const [query, setQuery] = useState('');
  const [mediaUrl, setMediaUrl] = useState('');
  const [mediaError, setMediaError] = useState('');
  const [uploadPreview, setUploadPreview] = useState('');
  const [dragging, setDragging] = useState(false);
  const [capabilities, setCapabilities] = useState<{ max_mb: number; max_seconds: number; speaker_identification: boolean } | null>(null);
  const player = useRef<HTMLMediaElement | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const job = jobs.find(j => j.id === selected);
  const jobStatus = job?.status;

  useEffect(() => {
    let live = true;
    request<{ max_mb: number; max_seconds: number; speaker_identification: boolean }>(base + '/capabilities')
      .then(value => { if (live) setCapabilities(value); }).catch(() => {});
    return () => { live = false; };
  }, []);

  useEffect(() => {
    if (!file) { setUploadPreview(''); return; }
    const objectUrl = URL.createObjectURL(file);
    // Only use the browser-generated UUID with the current origin for media src.
    const id = objectUrl.match(/\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i)?.[1];
    const safeUrl = id ? 'blob:' + window.location.origin + '/' + encodeURIComponent(id) : '';
    setUploadPreview(safeUrl.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;'));
    return () => URL.revokeObjectURL(objectUrl);
  }, [file]);

  const reload = useCallback(async () => {
    if (!activeInvestigationId) return;
    const rows = await request<Job[]>(base + '?investigation_id=' + encodeURIComponent(activeInvestigationId));
    setJobs(rows);
    setSelected(id => id || rows[0]?.id || '');
  }, [activeInvestigationId]);

  useEffect(() => {
    let live = true;
    setJobs([]); setSelected(''); setDraft([]); setDirty(false); setError('');
    if (activeInvestigationId) request<Job[]>(base + '?investigation_id=' + encodeURIComponent(activeInvestigationId))
      .then(rows => { if (live) { setJobs(rows); setSelected(rows[0]?.id || ''); } })
      .catch(e => { if (live) setError(message(e)); });
    return () => { live = false; };
  }, [activeInvestigationId]);

  const pending = jobs.some(j => j.status === 'QUEUED' || j.status === 'RUNNING');
  useEffect(() => {
    if (!pending) return;
    const timer = window.setInterval(() => { reload().catch(e => setError(message(e))); }, 3000);
    return () => window.clearInterval(timer);
  }, [pending, reload]);

  useEffect(() => {
    if (!dirty) setDraft(job?.segments || []);
  }, [job, dirty]);

  useEffect(() => {
    let live = true;
    let url = '';
    setMediaUrl(''); setMediaError('');
    if (selected) fetchBlob(base + '/' + selected + '/media').then(blob => {
      if (live) { url = URL.createObjectURL(blob); setMediaUrl(url); }
    }).catch(e => { if (live) setMediaError(message(e)); });
    return () => { live = false; if (url) URL.revokeObjectURL(url); };
  }, [selected, jobStatus]);

  function chooseFile(f: File | null) {
    if (f && !accept.split(',').some(ext => f.name.toLowerCase().endsWith(ext))) {
      setError('Choose a supported audio or video file.'); return;
    }
    setError(''); setFile(f);
  }
  async function upload() {
    if (!file || !activeInvestigationId) return;
    if (dirty && !window.confirm('Discard unsaved transcript edits?')) return;
    setBusy(true); setError('');
    try {
      const body = new FormData();
      body.append('file', file); body.append('investigation_id', activeInvestigationId);
      body.append('language', language); body.append('word_timestamps', String(words)); body.append('diarize', String(diarize));
      const created = await request<Job>(base, { method: 'POST', body });
      setDirty(false); setDraft([]); setJobs(old => [created, ...old]); setSelected(created.id);
      setFile(null); if (input.current) input.current.value = '';
      notify('success', 'Transcription queued.');
    } catch (e) { setError(message(e)); } finally { setBusy(false); }
  }
  function selectJob(id: string) {
    if (dirty && !window.confirm('Discard unsaved transcript edits?')) return;
    setDirty(false); setDraft([]); setSelected(id); setQuery(''); setError('');
  }
  async function save() {
    if (!job) return;
    setBusy(true); setError('');
    try {
      const updated = await request<Job>(base + '/' + job.id, { method: 'PATCH',
        body: JSON.stringify({ segments: draft.map(({ text, speaker }) => ({ text, speaker })) }) });
      setJobs(old => old.map(j => j.id === updated.id ? updated : j));
      setDraft(updated.segments); setDirty(false); notify('success', 'Transcript saved.');
    } catch (e) { setError(message(e)); } finally { setBusy(false); }
  }
  async function copy(text: string) {
    try { await navigator.clipboard.writeText(text); notify('success', 'Copied to clipboard.'); }
    catch { setError('Clipboard access is unavailable. Select the text to copy it.'); }
  }
  async function download(fmt: string) {
    if (!job || dirty) return;
    try {
      const blob = await fetchBlob(base + '/' + job.id + '/export/' + fmt);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a'); a.href = url; a.download = job.filename.replace(/\.[^.]+$/, '') + '.' + fmt; a.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) { setError(message(e)); }
  }
  async function downloadOriginal() {
    if (!job) return;
    try {
      const blob = await fetchBlob(base + '/' + job.id + '/media?original=true');
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a'); a.href = url; a.download = job.filename; a.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) { setError(message(e)); }
  }
  async function remove() {
    if (!job || !window.confirm('Delete this recording and its transcript?')) return;
    try {
      await request<void>(base + '/' + job.id, { method: 'DELETE' });
      const remaining = jobs.filter(j => j.id !== job.id);
      setJobs(remaining); setSelected(remaining[0]?.id || ''); setDirty(false); setDraft([]);
    } catch (e) { setError(message(e)); }
  }
  function seek(time: number) {
    if (player.current) { player.current.currentTime = time; void player.current.play().catch(() => {}); }
  }
  function update(index: number, patch: Partial<Segment>) {
    setDraft(old => old.map((s, i) => i === index ? { ...s, ...patch, ...(patch.text !== undefined ? { words: [] } : {}) } : s)); setDirty(true);
  }
  return <div className="transcription-workspace">
    <section className="tm-surface transcription-panel">
      <h2><AudioLines size={20} /> Audio &amp; video transcription</h2>
      <p>Upload a recording to generate a transcript in its original spoken language.</p>
      <label>Investigation
        <select disabled={busy} value={activeInvestigationId} onChange={e => {
          if (!dirty || window.confirm('Discard unsaved transcript edits?')) setActiveInvestigationId(e.target.value);
        }}>
          <option value="">Select an investigation</option>
          {investigations.map(i => <option key={i.id} value={i.id}>{i.title}</option>)}
        </select>
      </label>
      <div className={'transcription-drop' + (dragging ? ' dragging' : '')}
        onDragOver={e => { e.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)}
        onDrop={e => { e.preventDefault(); setDragging(false); chooseFile(e.dataTransfer.files[0] || null); }}>
        <FileUp size={24} /><strong>{file?.name || 'Drop an audio or video file here'}</strong>
        <span>{file ? (file.size / 1024 / 1024).toFixed(1) + ' MB' : 'MP3, WAV, M4A, AAC, FLAC, OGG, WEBM, MP4, MKV, MOV, AVI'}</span>
        <input ref={input} type="file" accept={accept} onChange={e => chooseFile(e.target.files?.[0] || null)} />
      </div>
      <div className="transcription-options">
        <label>Language<select value={language} onChange={e => setLanguage(e.target.value)}>
          <option value="auto">Detect automatically</option><option value="en">English</option><option value="hi">Hindi</option>
        </select></label>
        <label><input type="checkbox" checked={words} onChange={e => setWords(e.target.checked)} /> Word timestamps</label>
        <label><input type="checkbox" disabled={!capabilities?.speaker_identification} checked={diarize} onChange={e => setDiarize(e.target.checked)} /> Speaker identification</label>
        <button disabled={!file || !activeInvestigationId || busy} onClick={() => void upload()}>{busy ? 'Uploading…' : 'Transcribe'}</button>
      </div>
      {capabilities?.max_mb && <p>Maximum {capabilities.max_mb} MB · {formatTime(capabilities.max_seconds)} duration</p>}
      {uploadPreview && file && (file.type.startsWith('video/') || /\.(mp4|mkv|mov|avi)$/i.test(file.name)
        ? <video src={uploadPreview} controls />
        : <audio src={uploadPreview} controls />)}
    </section>
    {error && <p role="alert" className="transcription-error">{error}</p>}
    <div className="transcription-columns">
      <aside className="tm-surface transcription-panel">
        <h3>Recordings</h3>
        {!jobs.length && <p>No recordings in this investigation.</p>}
        {jobs.map(j => <button key={j.id} className={'recording-row' + (selected === j.id ? ' selected' : '')}
          onClick={() => selectJob(j.id)}><strong>{j.filename}</strong>
          <span>{j.status} · {(j.size_bytes / 1024 / 1024).toFixed(1)} MB</span></button>)}
      </aside>
      <section className="tm-surface transcription-panel">
        {!job ? <p>Select a recording to review its transcript.</p> : <>
          <div className="transcription-heading"><h3>{job.filename}</h3>
            <div className="transcription-options"><button onClick={() => void downloadOriginal()} title="Download original recording"><Download size={16} /> Original</button>
              <button disabled={job.status === 'RUNNING'} onClick={() => void remove()} title="Delete recording"><Trash2 size={16} /></button></div>
          </div>
          {mediaUrl && (job.media_type === 'video'
            ? <video ref={el => { player.current = el; }} src={mediaUrl} controls />
            : <audio ref={el => { player.current = el; }} src={mediaUrl} controls />)}
          {mediaUrl && job.size_bytes < 20 * 1024 * 1024 && (job.duration ?? 0) <= 900 &&
            <Waveform url={mediaUrl} player={player} seek={seek} />}
          {mediaError && <p role="alert">{mediaError}</p>}
          {job.preview_error && <p role="status">{job.preview_error} The original file remains available.</p>}
          {job.duration != null && <p>Duration {formatTime(job.duration)} · Language {job.language || 'Unknown'}</p>}
          {(job.status === 'QUEUED' || job.status === 'RUNNING') &&
            <div role="status"><p>{job.status === 'QUEUED' ? 'Waiting for worker' : 'Processing recording…'}</p>
              <progress value={job.progress} max={100} /></div>}
          {job.status === 'FAILED' && <p role="alert" className="transcription-error">{job.error || 'Transcription failed.'}</p>}
          {job.status === 'COMPLETED' && <>
            <div className="transcription-options">
              <label className="transcription-search"><Search size={16} /><input placeholder="Search transcript"
                value={query} onChange={e => setQuery(e.target.value)} /></label>
              <button onClick={() => void copy(plain(draft))}><Copy size={15} /> Copy all</button>
              <button disabled={!dirty || busy} onClick={() => void save()}><Save size={15} /> Save</button>
            </div>
            <div className="transcription-options"><Download size={16} />
              {formats.map(fmt => <button key={fmt} disabled={dirty} onClick={() => void download(fmt)}>{fmt.toUpperCase()}</button>)}
              {dirty && <span>Save edits before exporting.</span>}
            </div>
            {!draft.length && <p>No speech was detected.</p>}
            {draft.map((s, i) => (!query || (s.text + ' ' + (s.speaker || '')).toLowerCase().includes(query.toLowerCase())) &&
              <div className="transcript-segment" key={i}>
                <button onClick={() => seek(s.start)}>{formatTime(s.start)}</button>
                <div><input aria-label={'Speaker for segment ' + (i + 1)} placeholder="Speaker label"
                  value={s.speaker || ''} onChange={e => update(i, { speaker: e.target.value || null })} />
                  <textarea aria-label={'Transcript segment ' + (i + 1)} value={s.text}
                    onChange={e => update(i, { text: e.target.value })} />
                  {!!s.words?.length && <div className="transcript-words">{s.words.map((w, k) =>
                    <button key={k} title={formatTime(w.start)} onClick={() => seek(w.start)}>{w.text}</button>)}</div>}
                </div>
                <button title="Copy segment" onClick={() => void copy(plain([s]))}><Copy size={15} /></button>
              </div>)}
          </>}
        </>}
      </section>
    </div>
  </div>;
}
