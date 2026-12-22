import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { investigatorBrief, investigatorSuggestions, type InvestigatorBriefItem,
  type InvestigatorSuggestion } from '../api/client';

const routes = new Set(['/gaps', '/evidencex', '/intelligence', '/verification', '/chronotrace']);

export function InvestigatorBrief({ id, onClose }: { id: string; onClose: () => void }) {
  const navigate = useNavigate();
  const [items, setItems] = useState<InvestigatorBriefItem[]>([]);
  const [suggestions, setSuggestions] = useState<InvestigatorSuggestion[]>([]);
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let current = true;
    setItems([]); setSuggestions([]); setError(''); setLoading(true);
    investigatorBrief(id).then(result => { if (current) setItems(result.items); })
      .catch(() => { if (current) setError('Could not load case findings.'); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [id]);

  async function generate() {
    setGenerating(true); setError('');
    try {
      const result = await investigatorSuggestions(id);
      setSuggestions(result.suggestions);
      if (!result.suggestions.length) setError('No supported suggestions were returned.');
    } catch { setError('Could not generate suggestions. Check Sarvam availability or credits.'); }
    finally { setGenerating(false); }
  }

  function visit(route: string) {
    if (routes.has(route)) { navigate(route); onClose(); }
  }

  return <div className="investigator-brief">
    <p>Review existing findings and possible next checks for this case.</p>
    {loading && <p>Loading findings…</p>}
    {!loading && !items.length && !error && <p>No findings yet. Run case analysis and review evidence gaps first.</p>}
    {items.map(item => <article key={item.id} className="brief-card">
      <small>{item.kind} · {item.status}</small><strong>{item.title}</strong>
      <p>{item.detail}</p><p>Check: {item.check}</p>
      <button onClick={() => visit(item.route)}>Open workspace</button>
    </article>)}
    <button disabled={loading || generating || !items.length} onClick={() => void generate()}>
      {generating ? 'Generating…' : 'Send findings to Sarvam for suggestions'}
    </button>
    <small>Uses credits. Suggestions are hypotheses for review, not verified findings.</small>
    {error && <p role="alert">{error}</p>}
    {suggestions.map((s, i) => <article key={i} className="brief-card">
      <small>Suggested {s.kind}</small><strong>{s.title}</strong><p>{s.explanation}</p>
      <p>Check: {s.next_check}</p>
      <small>Sources: {s.source_ids.map(source => items.find(item => item.id === source)?.title || source).join('; ')}</small>
      {s.routes.filter(route => routes.has(route)).map(route =>
        <button key={route} onClick={() => visit(route)}>Review source in {route.slice(1)}</button>)}
    </article>)}
  </div>;
}
