import { useState, useRef } from 'react';
import { ArrowRight, ChevronLeft, ChevronRight, File, Globe, Network, Server, UserRound, X } from 'lucide-react';
import type { GraphEdgeData, GraphNodeData } from '../../types/api';
import './AttackChain.css';

interface Props {
  nodes: GraphNodeData[];
  edges: GraphEdgeData[];
  counts?: Record<string, number>;
  compact: boolean;
  expand?: () => void;
  changeMode: (mode: 'clustered' | 'full') => void;
  exportGraph: (nodes: GraphNodeData[], edges: GraphEdgeData[]) => void;
}

const stage = (e: GraphEdgeData) => e.data.stage ?? 0;
const time = (e: GraphEdgeData) => e.data.timestamp?.slice(5, 16).replace('T', ' ') || '';
const icon = (type: string) => {
  if (type === 'Account') return UserRound;
  if (type === 'Host') return Server;
  if (type === 'File' || type === 'Invoice') return File;
  return type === 'VPN lease' ? Network : Globe;
};

export function AttackChain({ nodes, edges, counts, compact, expand, changeMode, exportGraph }: Props) {
  const [filter, setFilter] = useState('');
  const [focus, setFocus] = useState('');
  const [selection, setSelection] = useState('');
  const [index, setIndex] = useState(0);
  const details = useRef<HTMLDivElement>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const byId = new Map(nodes.map(n => [n.id, n]));
  const query = filter.trim().toLowerCase();
  const sorted = [...edges].sort((a,b) => stage(a) - stage(b) || (a.data.timestamp ?? '').localeCompare(b.data.timestamp ?? ''));
  const visible = sorted.filter(e => {
    if (!byId.has(e.source) || !byId.has(e.target)) return false;
    if (focus) return e.source === focus || e.target === focus;
    if (query) return [e.source,e.target,e.label,e.data.finding_id,...(e.data.event_ids ?? [])]
      .some(v => v?.toLowerCase().includes(query));
    return byId.get(e.source)?.data.is_core && byId.get(e.target)?.data.is_core;
  });
  const groups = new Map<string, GraphEdgeData[]>();
  for (const e of visible) {
    const key = String(stage(e)) + '/' + e.source;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(e);
  }
  const branches = [...groups.values()];
  const ids = new Set(visible.flatMap(e => [e.source, e.target]));
  const current = index % Math.max(1, branches.length);
  const selected = visible.find(e => e.id === selection);
  const reset = () => {
    setSelection('');
    setIndex(0);
    viewport.current?.scrollTo?.(0, 0);
  };
  const entity = (id: string) => {
    const n = byId.get(id)!;
    const Icon = icon(n.category);
    return <button className="tm-chain-node" title={'Show relationships for ' + n.label}
      aria-pressed={focus === id} onClick={() => {
        reset();
        setFilter('');
        setFocus(focus === id ? '' : id);
      }}>
      <span><Icon size={13} />{n.category}</span>
      <strong>{n.label}</strong>
    </button>;
  };
  const step = (amount: number) => {
    setIndex((current + amount + branches.length) % branches.length);
    setSelection('');
    viewport.current?.scrollTo?.(0, 0);
  };
  return <section className="tm-chain glass-surface rounded-2xl" aria-label="Attack chain">
    <header className="flex flex-wrap gap-2 items-center">
      <Network size={17} style={{color:'var(--accent-primary)'}} />
      <h2 className="font-semibold text-sm">{compact ? 'Attack chain' : 'Evidence Relationship Graph'}</h2>
      <span className="text-xs" style={{color:'var(--text-secondary)'}}>{ids.size} nodes · {visible.length} {visible.length === 1 ? 'link' : 'links'}</span>
      <div className="flex gap-1 items-center ml-auto flex-wrap">
        {compact ? <>
          <button className="tm-btn-glass" aria-label="Previous branch" onClick={() => step(-1)}><ChevronLeft size={15}/></button>
          <span className="tabular-nums text-xs">{current+1} / {branches.length}</span>
          <button className="tm-btn-glass" aria-label="Next branch" onClick={() => step(1)}><ChevronRight size={15}/></button>
          <button className="tm-btn-glass" onClick={expand}>Explore</button>
        </> : <>
          <button className="tm-btn-champagne" aria-pressed onClick={() => {reset();setFilter('');setFocus('')}}>Attack chain</button>
          <button className="tm-btn-glass" onClick={() => changeMode('clustered')}>Clustered</button>
          <button className="tm-btn-glass" onClick={() => changeMode('full')}>All Nodes</button>
          <button className="tm-btn-glass" onClick={() => exportGraph(nodes.filter(n => ids.has(n.id)), visible)}>Export JSON</button>
        </>}
      </div>
    </header>
    {!compact && <div className="flex flex-wrap items-center gap-2 px-4 pb-3 text-xs">
      <input className="tm-input px-3 py-2 rounded-lg min-w-0 flex-1" placeholder="Search links or event IDs" aria-label="Search attack chain" value={filter}
        onChange={ev => {reset();setFocus('');setFilter(ev.target.value)}}/>
      <select aria-label="Jump to stage" className="tm-input px-2 py-2 rounded-lg" value="" onChange={ev => {
        const item = viewport.current?.querySelector<HTMLElement>('[data-stage="' + ev.target.value + '"]');
        if (item) viewport.current?.scrollTo?.({top:item.offsetTop});
      }}>
        <option value="">Jump to stage</option>
        {[...new Set(visible.map(stage))].map(s => <option key={s} value={s}>S{s}</option>)}
      </select>
    </div>}
    {focus && <button className="mx-4 mb-2 text-xs flex items-center gap-2 tm-pill-warm rounded px-2 py-1" onClick={() => {reset();setFocus('')}}>{byId.get(focus)?.label} <X size={12}/></button>}
    <div className="tm-chain-viewport" ref={viewport} style={{maxHeight:compact ? 250 : 'min(66vh, 720px)'}}>
      {!visible.length && <p className="p-6 text-sm">No matching relationships.</p>}
      {(compact ? branches.slice(current, current + (branches[current]?.length === 1 && branches[current + 1]?.length === 1 ? 2 : 1)) : branches).map(group => <div key={group[0].id} className="tm-chain-branch" data-stage={stage(group[0])}>
        <span className="tm-chain-stage">S{stage(group[0])}</span>
        {entity(group[0].source)}
        <div className="tm-chain-targets">
          {group.map(e => <div key={e.id} className="tm-chain-link">
            <button aria-expanded={selection === e.id} onClick={() => {
              setSelection(selection === e.id ? '' : e.id);
              requestAnimationFrame(() => details.current?.scrollIntoView?.({block:'nearest'}));
            }}>
              <strong>{e.category.replaceAll('_',' ')}</strong>
              <span>{time(e)} UTC</span>
              <small>{e.data.event_ids?.length} {e.data.event_ids?.length === 1 ? 'event' : 'events'}</small>
              <ArrowRight size={16}/>
            </button>
            {entity(e.target)}
          </div>)}
        </div>
      </div>)}
    </div>
    {selected && <div ref={details} className="px-4 py-3 text-xs tm-elevated" aria-live="polite">
      <div className="flex items-center justify-between gap-2">
        <strong>{selected.data.finding_id} · {selected.data.event_ids?.length} supporting {selected.data.event_ids?.length === 1 ? 'event' : 'events'}</strong>
        <button aria-label="Close event details" onClick={() => setSelection('')}><X size={16}/></button>
      </div>
      <div className="mt-2 font-mono break-words max-h-28 overflow-y-auto">{selected.data.event_ids?.join(', ')}</div>
    </div>}
    <footer className="text-[11px] px-4 py-2 flex flex-wrap gap-x-4 gap-y-1">
      <span>Select an entity to trace its links or a relationship to inspect events.</span>
      <details>
        <summary className="cursor-pointer">Distinct entities ({Object.values(counts ?? {}).reduce((a,b) => a+b,0)})</summary>
        {Object.entries(counts ?? {}).map(([k,v]) => k.replaceAll('_',' ') + ' ' + v).join(' · ')}
      </details>
    </footer>
  </section>;
}
