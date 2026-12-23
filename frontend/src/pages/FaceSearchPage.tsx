import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { ScanFace } from 'lucide-react';
import { localFaceSearch, request } from '../api/client';
import { useOptionalAuth } from '../context/AuthContext';
import { useWorkspace } from '../context/WorkspaceContext';

type Result = {
  faces_in_photo: number;
  photos_searched: number;
  photos_skipped: string[];
  candidates: { person_id: string; similarity: number; photo: string }[];
};

const namedReference = /^(SYN-P[0-9]{5})(?:_[0-9]{1,6})?\.(?:jpe?g|png)$/i;

// Reserve all explicit IDs first so a camera file never joins an existing person.
function prepareReferences(photos: File[]) {
  const reserved = new Set(photos.map(p => namedReference.exec(p.name)?.[1].toUpperCase()));
  let next = 1;
  return photos.map(photo => {
    if (namedReference.test(photo.name)) return { photo, uploadName: photo.name };
    let id: string;
    do {
      id = 'SYN-P' + String(next++).padStart(5, '0');
    } while (reserved.has(id));
    const png = photo.type === 'image/png' || (!photo.type && /\.png$/i.test(photo.name));
    return { photo, uploadName: id + (png ? '.png' : '.jpg') };
  });
}

function validateReferences(photos: File[], query?: File) {

  if (photos.length > 20 || photos.reduce((sum, p) => sum + p.size, query?.size ?? 0) > 25 * 1024 * 1024)
    return 'Choose up to 20 reference photos and 25 MB total.';
  if (photos.some(p => p.size > 10 * 1024 * 1024)) return 'Each reference must be 10 MB or smaller.';
  if (photos.some(p => p.type ? !['image/jpeg', 'image/png'].includes(p.type) : !/\.(?:jpe?g|png)$/i.test(p.name)))
    return 'Choose JPEG or PNG reference photos.';
  const named = photos.filter(p => namedReference.test(p.name)).map(p => p.name.toLowerCase());
  if (new Set(named).size !== named.length) return 'Remove the duplicate SYN filename or add a suffix such as _2.';
  return '';
}

function Search({ id }: { id: string }) {
  const [file, setFile] = useState<File>();
  const preview = useRef<HTMLCanvasElement>(null);
  const [references, setReferences] = useState<File[]>([]);
  const referenceIssue = validateReferences(references, file);
  const uploads = prepareReferences(references);
  const displayName = (name: string) => uploads.find(item => item.uploadName === name)?.photo.name ?? name;
  const missingReferences = !localFaceSearch && !references.length;
  const [ready, setReady] = useState(false);
  const [result, setResult] = useState<Result>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!file) return;
    let cancelled = false;
    async function draw(image: File) {
      const bitmap = await createImageBitmap(image);
      try {
        const canvas = preview.current;
        if (cancelled || !canvas) return;
        if (bitmap.width * bitmap.height > 16_000_000) {
          setError('Choose an image up to 16 megapixels.');
          setFile(undefined);
          return;
        }
        const scale = Math.min(1, 800 / Math.max(bitmap.width, bitmap.height));
        canvas.width = Math.max(1, Math.round(bitmap.width * scale));
        canvas.height = Math.max(1, Math.round(bitmap.height * scale));
        canvas.getContext('2d')?.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        setReady(true);
      } finally {
        bitmap.close();
      }
    }
    draw(file).catch(() => {
      if (!cancelled) {
        setFile(undefined);
        setError('Choose a readable JPEG or PNG image.');
      }
    });
    return () => { cancelled = true; };
  }, [file]);

  async function search() {
    if (!file || !ready || busy || missingReferences || !!referenceIssue) return;
    setBusy(true);
    setError('');
    setResult(undefined);
    const body = new FormData();
    body.append('file', file);
    uploads.forEach(({ photo, uploadName }) => body.append('references', photo, uploadName));
    try {
      setResult(await request<Result>(`/api/investigations/${encodeURIComponent(id)}/face-search`, {
        method: 'POST', body,
      }));
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Face search failed.');
    } finally {
      setBusy(false);
    }
  }

  return <div className="grid gap-5 text-sm lg:grid-cols-[minmax(280px,2fr)_3fr]">
    <section className="tm-surface rounded-xl p-5 space-y-4">
      <h2 className="text-lg font-semibold">Query photo</h2>
      <p>Choose a JPEG or PNG up to 10 MB and 16 megapixels.</p>
      <input type="file" aria-label="Query photo" accept="image/jpeg,image/png" disabled={busy}
        className="tm-input w-full rounded-md p-2" onChange={e => {
          const next = e.target.files?.[0];
          setResult(undefined);
          setReady(false);
          const issue = next && next.size > 10 * 1024 * 1024 ? 'Choose a file up to 10 MB.'
            : next?.type && !['image/jpeg', 'image/png'].includes(next.type) ? 'Choose a JPEG or PNG image.' : '';
          setFile(issue ? undefined : next);
          setError(issue);
        }} />
      {file && <canvas ref={preview} role="img" aria-label="Selected query" hidden={!ready}
        className="w-full max-h-72 object-contain rounded-lg" />}
      <label className="block font-semibold" htmlFor="face-references">Reference photos</label>
      <p id="reference-help">Choose up to 20 single-face images, 25 MB total including the query.
        Any JPEG or PNG filename works. Each photo gets a temporary ID for this search.
        To group photos of one person, use SYN-P00001.jpg and SYN-P00001_2.png.</p>
      {localFaceSearch && <p>Leave empty to use the local police_photos folder.</p>}
      <input id="face-references" type="file" multiple accept="image/jpeg,image/png"
        aria-describedby="reference-help" disabled={busy || references.length >= 20}
        className="tm-input w-full rounded-md p-2 text-[0px] file:text-sm file:cursor-pointer" onChange={e => {
          const selected = Array.from(e.target.files ?? []);
          if (!selected.length) return;
          setReferences(current => [...current, ...selected]);
          e.target.value = '';
          setResult(undefined);
          if (file) setError('');
        }} />
      {!!uploads.length && <div>
        <p role="status">{uploads.length} reference {uploads.length === 1 ? 'photo' : 'photos'} selected</p>
        <ul className="max-h-48 overflow-auto">
          {uploads.map(({ photo, uploadName }, index) => <li key={index} className="flex items-center gap-2 py-1">
            <span className="flex-1 break-all">{photo.name} &middot; {uploadName.split(/[_.]/)[0].toUpperCase()}</span>
            <button type="button" disabled={busy} className="tm-btn-glass rounded-md px-2 py-1"
              aria-label={`Remove ${photo.name}`} onClick={() => {
                setReferences(current => current.filter((_, i) => i !== index));
                setResult(undefined);
                if (file) setError('');
              }}>Remove</button>
          </li>)}
        </ul>
      </div>}
      {referenceIssue && <p role="alert">{referenceIssue}</p>}
      <button className="tm-btn-glass tm-touch rounded-md px-4 py-2 disabled:opacity-50 flex gap-2 items-center"
        onClick={search} disabled={!file || !ready || busy || missingReferences || !!referenceIssue}>
        <ScanFace size={18} />{busy ? 'Searching…' : 'Search reference photos'}
      </button>
      {error && <p role="alert">{error}</p>}
      <p className="text-xs opacity-80">The audit log records your account ID, time, query hash and candidates. Uploaded photos are used for this search only.</p>
    </section>
    <section className="tm-surface rounded-xl p-5 space-y-4 min-w-0" aria-live="polite">
      <h2 className="text-lg font-semibold">Possible matches</h2>
      <p>For human review only. A similarity score is neither an identification nor a probability.</p>
      {busy && <p>Checking reference photos…</p>}
      {!result && !busy && <p className="opacity-75">Up to five candidates with cosine similarity of 0.363 or higher will appear here.</p>}
      {result && <>
        <p>Faces detected {result.faces_in_photo} · Photos checked {result.photos_searched} · Skipped {result.photos_skipped.length}</p>
        {result.faces_in_photo > 1 && <p>Results combine all detected faces. Each score is the highest for that person across the group.</p>}
        {!result.photos_searched ? <p>Add reference images to backend/police_photos and search again.</p>
          : result.photos_skipped.length === result.photos_searched ? <p>No usable reference photos.</p>
          : !result.candidates.length ? <p>No candidate reached the similarity threshold.</p>
          : <div className="overflow-x-auto"><table className="w-full text-left">
            <thead><tr><th>Person ID</th><th>Reference photo</th><th className="text-right">Cosine</th></tr></thead>
            <tbody>{result.candidates.map(c => <tr key={c.person_id} className="border-t border-current/15">
              <td className="py-3 pr-3">{c.person_id}</td><td className="pr-3">{displayName(c.photo)}</td>
              <td className="text-right tabular-nums">{c.similarity.toFixed(4)}</td>
            </tr>)}</tbody>
          </table></div>}
        {!!result.photos_skipped.length && <details><summary className="cursor-pointer">Skipped photos</summary>
          <p>Each reference needs one detectable face and a readable image.</p>
          <ul className="max-h-48 overflow-auto">{result.photos_skipped.map(p => <li key={p}>{displayName(p)}</li>)}</ul>
        </details>}
      </>}
    </section>
  </div>;
}

export default function FaceSearchPage() {
  const { activeInvestigationId, workspaceUid, loadingInvestigations } = useWorkspace();
  const auth = useOptionalAuth();
  if (auth?.authSession?.account_type === 'guest') return <p>Sign in as an investigator to use face search.</p>;
  if (!activeInvestigationId) return loadingInvestigations ? <p>Loading investigations…</p> :
    <Link className="underline" to="/investigations">Select or create an investigation to search photos.</Link>;
  return <Search key={`${workspaceUid}/${activeInvestigationId}`} id={activeInvestigationId} />;
}
