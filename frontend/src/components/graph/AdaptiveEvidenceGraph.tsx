import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Background, Controls, MarkerType, MiniMap, Position, ReactFlow, useReactFlow, type Edge, type Node } from '@xyflow/react';
import { useNavigate } from 'react-router-dom';
import { ChevronLeft, ChevronRight, Download, Maximize2, Search } from 'lucide-react';
import { useWorkspace } from '../../context/WorkspaceContext';
import type { GraphEdgeData, GraphNodeData } from '../../types/api';
import type { EvidenceGraphCanvasProps } from '../EvidenceGraphCanvas';
import { graphNodeTypes, graphEdgeTypes } from './graphElementTypes';
import { layoutGraph, nodeSize, type LayoutResult } from './graphLayout';
import { routeEdges, shortRelationship } from './graphRouting';
import { GraphNodeDetailPanel, type ConnectedRelationship } from './GraphNodeDetailPanel';
import { AttackChain } from './AttackChain';
import { indexGraph, projectGraph, searchGraph, shortestGraphPath, type GraphView, type GroupDimension } from './adaptiveGraph';
import './AdaptiveEvidenceGraph.css';

const overview: GraphView = { kind: 'overview', page: 0 };
export function AdaptiveEvidenceGraph(props: EvidenceGraphCanvasProps) {
  const { rawNodes, rawEdges, investigationId, compact, onExpand, onSelectNode, onSelectEdge } = props;
  const index = useMemo(() => indexGraph(rawNodes, rawEdges), [rawNodes, rawEdges]);
  const nodeTypes = useMemo(() => [...new Set(rawNodes.map(n => n.category))].sort(), [rawNodes]);
  const edgeTypes = useMemo(() => [...new Set(rawEdges.map(e => e.category))].sort(), [rawEdges]);
  const [hiddenNodes, setHiddenNodes] = useState<Set<string>>(new Set());
  const [hiddenEdges, setHiddenEdges] = useState<Set<string>>(new Set());
  const [source, setSource] = useState('');
  const [sourceDraft, setSourceDraft] = useState('');
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [status, setStatus] = useState('');
  const [minConfidence, setMinConfidence] = useState(0);
  const filters = useMemo(() => ({ source, status, minConfidence }), [source, status, minConfidence]);
  const categories = useMemo(() => new Set(nodeTypes.filter(c => !hiddenNodes.has(c))), [nodeTypes, hiddenNodes]);
  const relationships = useMemo(() => new Set(edgeTypes.filter(c => !hiddenEdges.has(c))), [edgeTypes, hiddenEdges]);
  const [dimension, setDimension] = useState<GroupDimension>('category');
  const [view, setView] = useState<GraphView>(overview);
  const [history, setHistory] = useState<GraphView[]>([]);
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState('');
  const [labels, setLabels] = useState(true);
  const [showEdges, setShowEdges] = useState(true);
  const [chainMode, setChainMode] = useState(false);
  const [chainPage, setChainPage] = useState(0);
  const chainEdges = useMemo(() => chainMode ? [...rawEdges].sort((a, b) =>
    (a.data.stage ?? 0) - (b.data.stage ?? 0) || (a.data.timestamp || '').localeCompare(b.data.timestamp || '') ||
    a.id.localeCompare(b.id)) : [], [chainMode, rawEdges]);
  const chainPageEdges = useMemo(() => chainEdges.slice(chainPage * 100, (chainPage + 1) * 100), [chainEdges, chainPage]);
  const chainNodes = useMemo(() => {
    const ids = new Set(chainPageEdges.flatMap(e => [e.source, e.target]));
    return rawNodes.filter(n => ids.has(n.id));
  }, [rawNodes, chainPageEdges]);
  const [internalNode, setSelectedNode] = useState<GraphNodeData | null>(null);
  const [internalEdge, setSelectedEdge] = useState<GraphEdgeData | null>(null);
  const selectedNode = props.selectedNodeId !== undefined ? index.byId.get(props.selectedNodeId || '') || null : internalNode;
  const selectedEdge = props.selectedEdgeId !== undefined
    ? rawEdges.find(e => e.id === props.selectedEdgeId) || null : internalEdge;
  const [pathTarget, setPathTarget] = useState('');
  const path = useMemo(() => selectedNode ? shortestGraphPath(index, selectedNode.id, pathTarget, relationships) : [],
    [index, selectedNode, pathTarget, relationships]);
  const [list, setList] = useState<GraphEdgeData[] | null>(null);
  const [listPage, setListPage] = useState(0);
  const [zoom, setZoom] = useState(1);
  const zoomBucket = useRef('normal');
  const [narrow, setNarrow] = useState(() => window.matchMedia('(max-width: 700px)').matches);
  useEffect(() => {
    const media = window.matchMedia('(max-width: 700px)');
    const change = () => setNarrow(media.matches);
    media.addEventListener('change', change);
    return () => media.removeEventListener('change', change);
  }, []);
  const canvas = useRef<HTMLDivElement>(null);
  const { setViewport, zoomIn, zoomOut } = useReactFlow();
  const { openEvidenceViewer } = useWorkspace();
  const navigate = useNavigate();
  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(query), 180);
    return () => window.clearTimeout(timer);
  }, [query]);
  const results = useMemo(() => searchGraph(index, search, categories, filters), [index, search, categories, filters]);
  const projection = useMemo(() => projectGraph(index, dimension, view, categories, relationships, props.graphLimits, filters),
    [index, dimension, view, categories, relationships, props.graphLimits, filters]);
  const layout = useMemo<LayoutResult>(() => {
    if (narrow && view.kind === 'overview') {
      const sizes = projection.nodes.map(nodeSize);
      const width = Math.max(0, ...sizes.map(s => s.width)) + 28;
      const height = Math.max(0, ...sizes.map(s => s.height)) + 22;
      return { groups: [], nodes: projection.nodes.map((raw, i) => ({
        raw, x: (i % 2) * width, y: Math.floor(i / 2) * height, ...sizes[i],
      })) };
    }
    return layoutGraph(projection.nodes, projection.edges,
      view.kind === 'focus' ? 'radial' : 'compact', 'LR', view.kind === 'focus' ? view.id : undefined);
  }, [projection, view, narrow]);
  const routedEdges = useMemo(() => projection.edges.map(e => {
    const count = projection.edgeMembers.get(e.id)?.length || 1;
    return { ...e, label: shortRelationship(e.category) + (count > 1 ? ' ×' + count : '') };
  }), [projection]);
  const routes = useMemo(() => routeEdges(layout.nodes, routedEdges, 'LR'), [layout, routedEdges]);
  const fit = useCallback(() => {
    const el = canvas.current;
    if (!el || !layout.nodes.length) return;
    const x = Math.min(...layout.nodes.map(n => n.x)), y = Math.min(...layout.nodes.map(n => n.y));
    const w = Math.max(...layout.nodes.map(n => n.x + n.width)) - x;
    const h = Math.max(...layout.nodes.map(n => n.y + n.height)) - y;
    const z = Math.min(1.1, Math.max(0.1, Math.min((el.clientWidth - 32) / w, (el.clientHeight - 32) / h)));
    void setViewport({ x: (el.clientWidth - w * z) / 2 - x * z, y: (el.clientHeight - h * z) / 2 - y * z, zoom: z }, { duration: 180 });
  }, [layout, setViewport]);
  useEffect(() => {
    const timer = window.setTimeout(fit, 100);
    return () => window.clearTimeout(timer);
  }, [fit]);
  const clear = useCallback(() => {
    setSelectedNode(null); setSelectedEdge(null); setList(null); setListPage(0); setPathTarget('');
    onSelectNode?.(null); onSelectEdge?.(null);
  }, [onSelectNode, onSelectEdge]);
  const go = (next: GraphView) => {
    setHistory(prev => [...prev.slice(-29), view]);
    setView(next); setQuery(''); clear();
  };
  const focus = (id: string, depth = 1) => {
    go({ kind: 'focus', id, depth, page: 0 });
    const node = index.byId.get(id);
    if (node) selectNode(node);
  };
  const selectNode = (n: GraphNodeData) => {
    setSelectedNode(n); setSelectedEdge(null); setList(null); setPathTarget('');
    onSelectNode?.(n); onSelectEdge?.(null);
  };
  const selectEdge = (e: GraphEdgeData) => {
    setSelectedEdge(e); setSelectedNode(null); setList(null); setPathTarget('');
    onSelectEdge?.(e); onSelectNode?.(null);
  };
  const selectedLinks = useMemo<ConnectedRelationship[]>(() => selectedNode
    ? (index.adjacency.get(selectedNode.id) || []).flatMap(edge => {
      const outgoing = edge.source === selectedNode.id;
      const otherNode = index.byId.get(outgoing ? edge.target : edge.source);
      return otherNode ? [{ edge, otherNode, direction: outgoing ? 'outgoing' as const : 'incoming' as const }] : [];
    }) : [], [index, selectedNode]);
  const nodes: Node[] = useMemo(() => layout.nodes.map(n => ({
    id: n.raw.id, type: 'evidenceCard', position: { x: n.x, y: n.y },
    sourcePosition: Position.Right, targetPosition: Position.Left,
    style: { width: n.width, height: n.height },
    data: { rawNode: n.raw, cluster: n.raw.category === 'Cluster', dimmed: Boolean(selectedNode &&
      n.raw.id !== selectedNode.id && !(index.adjacency.get(selectedNode.id) || []).some(e => e.source === n.raw.id || e.target === n.raw.id)),
      active: n.raw.id === selectedNode?.id, detail: zoom > 1.15, overview: zoom < .55 },
  })), [layout, selectedNode, index, zoom]);
  const edges: Edge[] = useMemo(() => !showEdges ? [] : projection.edges.map(e => {
    const count = projection.edgeMembers.get(e.id)?.length || 1;
    const inferred = /candidate|semantic|inferred/i.test(e.category);
    const gap = e.category === 'Expected evidence' || e.data?.is_placeholder_edge;
    const pathEdge = path.some((id, i) => i > 0 &&
      ((id === e.source && path[i - 1] === e.target) || (id === e.target && path[i - 1] === e.source)));
    const active = pathEdge || selectedEdge?.id === e.id || selectedNode?.id === e.source || selectedNode?.id === e.target;
    const stroke = gap ? '#b58a49' : active ? 'var(--accent-primary)' : 'var(--graph-edge-default)';
    const route = routes.get(e.id);
    return { id: e.id, source: e.source, target: e.target, type: 'routed',
      data: { route, labelText: shortRelationship(e.category) + (count > 1 ? ' ×' + count : ''),
        showLabel: labels && (view.kind === 'overview' || active || zoom > .8) },
      markerEnd: e.data?.directional ? { type: MarkerType.ArrowClosed, color: stroke } : undefined,
      style: { stroke, strokeWidth: active ? 2.5 : Math.min(3, 1.3 + Math.log2(count) / 2),
        strokeDasharray: gap ? '2 5' : inferred ? '6 4' : undefined,
        opacity: selectedNode && !active ? .25 : .9 },
      labelStyle: { fontSize: 11, fill: 'var(--text-secondary)' }, labelBgStyle: { fill: 'var(--graph-label-bg)' } };
  }), [showEdges, projection, labels, view.kind, selectedEdge, selectedNode, zoom, path, routes]);
  const toggle = (setter: (value: Set<string>) => void, current: Set<string>, key: string) => {
    const next = new Set(current);
    if (next.has(key)) next.delete(key); else next.add(key);
    setter(next);
  };
  const exportGraph = (nodes = rawNodes, edges = rawEdges) => {
    const blob = new Blob([JSON.stringify({ investigation_id: investigationId, view_mode: 'full',
      exported_at: new Date().toISOString(), disclaimer: props.syntheticNotice || 'Investigative visualization requires human verification.',
      nodes, edges }, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a'); a.href = url; a.download = 'TraceMind_Graph_' + investigationId + '_full.json'; a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const pageView = (page: number) => setView({ ...view, page });
  const openLinks = (links: GraphEdgeData[]) => {
    clear(); setList(links); setListPage(0);
  };
  if (chainMode) return <section>
    <div className="tm-adaptive-toolbar">
      <button onClick={() => setChainMode(false)}>Return to graph</button>
      <button disabled={!chainPage} onClick={() => setChainPage(p => p - 1)}>Previous</button>
      <span>Relationship page {chainPage + 1} / {Math.max(1, Math.ceil(chainEdges.length / 100))}</span>
      <button disabled={(chainPage + 1) * 100 >= chainEdges.length} onClick={() => setChainPage(p => p + 1)}>Next</button>
    </div>
    <AttackChain nodes={chainNodes} edges={chainPageEdges} counts={props.entityCounts} compact={Boolean(compact)}
      expand={onExpand} changeMode={() => setChainMode(false)} exportGraph={exportGraph} />
  </section>;
  return <section className="tm-adaptive-graph glass-surface">
    <header className="tm-adaptive-toolbar">
      <strong>Evidence Relationship Graph</strong>
      <span>{rawNodes.length.toLocaleString()} records · {rawEdges.length.toLocaleString()} relationships</span>
      {compact && onExpand && <button onClick={onExpand}>Expand graph</button>}
      {rawNodes.some(n => n.data?.attack_chain) && <button onClick={() => { setChainPage(0); setChainMode(true); }}>Attack chain</button>}
      <button onClick={() => { setView(overview); setHistory([]); setQuery(''); clear(); }}>Overview</button>
      <button disabled={!history.length} onClick={() => {
        setView(history[history.length - 1]); setHistory(prev => prev.slice(0, -1)); clear();
      }}><ChevronLeft size={14} /> Back</button>
      <label>Group by <select value={dimension} onChange={e => {
        setDimension(e.target.value as GroupDimension); setView(overview); setHistory([]); clear();
      }}>
        <option value="category">Record type</option><option value="source">Evidence source</option>
        <option value="case">Case ID</option><option value="transaction">Transaction ID</option>
      </select></label>
      <label className="tm-adaptive-search"><Search size={14} /><input aria-label="Search all graph records"
        placeholder="Search all records" value={query} onChange={e => setQuery(e.target.value)} /></label>
      <details onToggle={e => setFiltersOpen(e.currentTarget.open)}><summary>Filters</summary>{filtersOpen && <div className="tm-adaptive-filters">
        <b>Record types</b>{nodeTypes.map(c => <label key={c}><input type="checkbox" checked={!hiddenNodes.has(c)}
          onChange={() => toggle(setHiddenNodes, hiddenNodes, c)} />{c}</label>)}
        <b>Relationship types</b>{edgeTypes.map(c => <label key={c}><input type="checkbox" checked={!hiddenEdges.has(c)}
          onChange={() => toggle(setHiddenEdges, hiddenEdges, c)} />{c}</label>)}
        <label>Source filename <input value={sourceDraft} placeholder="All sources" onChange={e => setSourceDraft(e.target.value)} /></label>
        <button onClick={() => setSource(sourceDraft.trim())}>Apply source</button>
        <label>Status <select value={status} onChange={e => setStatus(e.target.value)}><option value="">All</option>
          {['PENDING', 'ACCEPTED', 'CONFIRMED', 'NEW'].map(s => <option key={s}>{s}</option>)}</select></label>
        <label>Min confidence {minConfidence.toFixed(2)} <input type="range" min="0" max=".9" step=".05"
          value={minConfidence} onChange={e => setMinConfidence(Number(e.target.value))} /></label>
        <button onClick={() => { setHiddenNodes(new Set()); setHiddenEdges(new Set()); setSource(''); setSourceDraft(''); setStatus(''); setMinConfidence(0); }}>Clear filters</button>
      </div>}</details>
      <label><input type="checkbox" checked={labels} onChange={e => setLabels(e.target.checked)} />Labels</label>
      <label><input type="checkbox" checked={showEdges} onChange={e => setShowEdges(e.target.checked)} />Edges</label>
      <button onClick={fit} title="Fit to screen"><Maximize2 size={14} /> Fit</button>
      <button onClick={() => { setView(overview); setHistory([]); clear(); }} title="Reset layout">Reset layout</button>
      <button onClick={() => exportGraph()}><Download size={14} /> Export JSON</button>
    </header>
    {query.trim() && <div className="tm-adaptive-results">
      <b>{results.length} matching records</b>
      {results.slice(0, 50).map(n => <button key={n.id} onClick={() => focus(n.id)}>{n.category} · {n.label}</button>)}
      {results.length > 50 && <span>Refine the search to see more results.</span>}
    </div>}
    <div className="tm-adaptive-status">
      <b>{view.kind === 'overview' ? 'Cluster overview' : view.kind === 'group' ? view.key : 'Focused relationships'}</b>
      <span>{projection.total.toLocaleString()} {view.kind === 'overview' ? 'groups' : 'records'} · {projection.scopeEdges.length.toLocaleString()} relationships</span>
      {projection.pages > 1 && <>
        <button aria-label="Previous page" disabled={!projection.page} onClick={() => pageView(projection.page - 1)}><ChevronLeft size={14} /></button>
        <span>{projection.page + 1} / {projection.pages}</span>
        <button aria-label="Next page" disabled={projection.page + 1 >= projection.pages} onClick={() => pageView(projection.page + 1)}><ChevronRight size={14} /></button>
      </>}
      <button onClick={() => openLinks(projection.scopeEdges)}>Browse relationships</button>
      {view.kind === 'focus' && <button onClick={() => focus(view.id, view.depth === 1 ? 2 : 1)}>
        {view.depth === 1 ? 'Expand to 2 levels' : 'Show 1 level'}</button>}
      {projection.omittedBundles > 0 && <span>{projection.omittedBundles} connections hidden by display limit</span>}
    </div>
    <div className="tm-adaptive-body">
      <div ref={canvas} className={'tm-adaptive-canvas' + (compact ? ' is-compact' : '')}>
        {props.loading ? <p>Loading graph…</p> : <ReactFlow nodes={nodes} edges={edges} nodeTypes={graphNodeTypes} edgeTypes={graphEdgeTypes}
          nodesDraggable={false} nodesConnectable={false} onlyRenderVisibleElements
          minZoom={.1} maxZoom={2} onMove={(_, v) => {
            const bucket = v.zoom > 1.15 ? 'detail' : v.zoom > .8 ? 'normal' : 'overview';
            if (zoomBucket.current !== bucket) { zoomBucket.current = bucket; setZoom(v.zoom); }
          }}
          onNodeClick={(_, node) => {
            const raw = node.data.rawNode as GraphNodeData;
            if (raw.category === 'Cluster' && typeof raw.data.cluster_key === 'string') go({ kind: 'group', key: raw.data.cluster_key, page: 0 });
            else selectNode(raw);
          }}
          onEdgeClick={(_, edge) => {
            const members = projection.edgeMembers.get(edge.id) || [];
            if (members.length === 1) selectEdge(members[0]); else openLinks(members);
          }} onPaneClick={clear}>
          <Background gap={20} color="var(--graph-dot-color)" />
          <Controls onZoomIn={() => void zoomIn()} onZoomOut={() => void zoomOut()} onFitView={fit} />
          <MiniMap pannable zoomable className="tm-adaptive-minimap" />
        </ReactFlow>}
      </div>
      {(selectedNode || selectedEdge) && <aside className="tm-adaptive-panel">
        {selectedNode && <div className="tm-adaptive-actions"><button onClick={() => focus(selectedNode.id)}>Focus connections</button>
          <button onClick={() => openLinks(index.adjacency.get(selectedNode.id) || [])}>All relationships ({selectedLinks.length})</button></div>}
        <GraphNodeDetailPanel selectedNode={selectedNode} selectedEdge={selectedEdge} allNodes={rawNodes}
          relationships={selectedLinks.slice(0, 50)} shortestPathIds={path} pathTargetId={pathTarget}
          onSelectPathTarget={setPathTarget} onSelectNode={selectNode} onSelectEdge={selectEdge}
          onOpenEvidence={(id, loc, rid) => openEvidenceViewer(id, loc, rid)}
          onNavigateRoute={navigate} onClose={clear} />
      </aside>}
      {list && <aside className="tm-adaptive-panel tm-adaptive-list">
        <div className="tm-adaptive-actions"><b>Original relationships ({list.length})</b><button onClick={clear}>Close</button></div>
        {list.slice(listPage * 40, (listPage + 1) * 40).map(e => <button key={e.id} onClick={() => selectEdge(e)}>
          {index.byId.get(e.source)?.label || e.source} · {e.category} · {index.byId.get(e.target)?.label || e.target}
        </button>)}
        <div className="tm-adaptive-actions"><button disabled={!listPage} onClick={() => setListPage(p => p - 1)}>Previous</button>
          <button disabled={(listPage + 1) * 40 >= list.length} onClick={() => setListPage(p => p + 1)}>Next</button></div>
      </aside>}
    </div>
    <footer>Clusters summarize records and preserve their original relationships. Select a cluster to explore. Candidate links require verification.</footer>
  </section>;
}
