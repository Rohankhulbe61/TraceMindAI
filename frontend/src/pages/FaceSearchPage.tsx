import { useEffect, useState } from 'react';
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

function Search({ id }: { id: string }) {
  const [file, setFile] = useState<File>();
  const [preview, setPreview] = useState('');
  const [ready, setReady] = useState(false);
  const [result, setResult] = useState<Result>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (preview) return () => URL.revokeObjectURL(preview);
  }, [preview]);

  function rejectPreview(message: string) {
    setPreview('');
    setFile(undefined);
    setReady(false);
    setError(message);
  }

  async function search() {
    if (!file || !ready || busy) return;
    setBusy(true);
    setError('');
    setResult(undefined);
    const body = new FormData();
    body.append('file', file);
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
          setPreview(next && !issue ? URL.createObjectURL(next) : '');
          setFile(issue ? undefined : next);
          setError(issue);
        }} />
      {file && preview && <img key={preview} src={preview} alt="Selected query"
        className="w-full max-h-72 object-contain rounded-lg"
        onLoad={({ currentTarget }) => {
          if (currentTarget.naturalWidth * currentTarget.naturalHeight > 16_000_000) {
            rejectPreview('Choose an image up to 16 megapixels.');
          } else {
            setReady(true);
          }
        }}
        onError={() => rejectPreview('Choose a readable JPEG or PNG image.')} />}
      <button className="tm-btn-glass tm-touch rounded-md px-4 py-2 disabled:opacity-50 flex gap-2 items-center"
        onClick={search} disabled={!file || !ready || busy}>
        <ScanFace size={18} />{busy ? 'Searching…' : 'Search reference photos'}
      </button>
      {error && <p role="alert">{error}</p>}
      <p className="text-xs opacity-80">The local audit log records your account ID, time, photo hash and candidates. This search does not add the photo to the Evidence Vault.</p>
    </section>
    <section className="tm-surface rounded-xl p-5 space-y-4 min-w-0" aria-live="polite">
      <h2 className="text-lg font-semibold">Possible matches</h2>
      <p>For human review only. A similarity score is neither an identification nor a probability.</p>
      {busy && <p>Checking local reference photos…</p>}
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
              <td className="py-3 pr-3">{c.person_id}</td><td className="pr-3">{c.photo}</td>
              <td className="text-right tabular-nums">{c.similarity.toFixed(4)}</td>
            </tr>)}</tbody>
          </table></div>}
        {!!result.photos_skipped.length && <details><summary className="cursor-pointer">Skipped photos</summary>
          <p>Each reference needs one detectable face and a readable image.</p>
          <ul className="max-h-48 overflow-auto">{result.photos_skipped.map(p => <li key={p}>{p}</li>)}</ul>
        </details>}
      </>}
    </section>
  </div>;
}

export default function FaceSearchPage() {
  const { activeInvestigationId, workspaceUid, loadingInvestigations } = useWorkspace();
  const auth = useOptionalAuth();
  if (auth?.authSession?.account_type === 'guest') return <p>Sign in as an investigator to use face search.</p>;
  if (!localFaceSearch) return <p>Face search requires the local TraceMind backend.</p>;
  if (!activeInvestigationId) return loadingInvestigations ? <p>Loading investigations…</p> :
    <Link className="underline" to="/investigations">Select or create an investigation to search photos.</Link>;
  return <Search key={`${workspaceUid}/${activeInvestigationId}`} id={activeInvestigationId} />;
}
