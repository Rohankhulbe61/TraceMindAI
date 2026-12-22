import type { GraphEdgeData, GraphNodeData } from '../../types/api';

export type GroupDimension = 'category' | 'source' | 'case' | 'transaction';
export type GraphView = { kind: 'overview'; page: number } | { kind: 'group'; key: string; page: number } |
  { kind: 'focus'; id: string; depth: number; page: number };
export type GraphLimits = { detailNodes: number; detailEdges: number; pageSize: number; edgeLimit: number };
export type GraphFilters = { source: string; status: string; minConfidence: number };
export const defaultGraphLimits: GraphLimits = { detailNodes: 80, detailEdges: 160, pageSize: 40, edgeLimit: 120 };
export const isAdaptiveGraph = (nodes: number, edges: number, limits: GraphLimits = defaultGraphLimits) =>
  nodes > limits.detailNodes || edges > limits.detailEdges;

const field = (n: GraphNodeData, keys: string[]) => {
  for (const key of keys) {
    const value = n.data?.[key];
    if (typeof value === 'string' && value.trim()) return value.trim();
  }
  return '';
};
export function groupKey(n: GraphNodeData, dimension: GroupDimension): string {
  if (dimension === 'category') return n.category || 'Unclassified';
  if (dimension === 'source') return field(n, ['source_filename']) ||
    (Array.isArray(n.data?.source_files) ? String(n.data.source_files[0] || '') : '') ||
    (n.category === 'Evidence file' ? n.label : '') || field(n, ['evidence_id']) || 'Unassigned source';
  if (dimension === 'case') return field(n, ['case_id', 'case_reference']) ||
    (n.category === 'Case ID' ? n.label : '') || 'Unassigned case';
  return field(n, ['transaction_id', 'transaction_reference']) ||
    (n.category === 'Transaction' ? n.label : '') || 'Unassigned transaction';
}
export function indexGraph(nodes: GraphNodeData[], edges: GraphEdgeData[]) {
  const byId = new Map(nodes.map(n => [n.id, n]));
  const adjacency = new Map<string, GraphEdgeData[]>();
  for (const e of edges) {
    for (const id of new Set([e.source, e.target])) {
      const list = adjacency.get(id);
      if (list) list.push(e);
      else adjacency.set(id, [e]);
    }
  }
  const searchText = new Map(nodes.map(n => [n.id, [n.id, n.label, n.category,
    field(n, ['source_filename']), Array.isArray(n.data?.source_files) ? n.data.source_files.join(' ') : '',
    field(n, ['case_id', 'case_reference']),
    field(n, ['transaction_id', 'transaction_reference']), field(n, ['description']),
    field(n, ['finding_id', 'event_id', 'evidence_id'])].join(' ').toLowerCase()]));
  let prefix = 'adaptive:';
  while (nodes.some(n => n.id.startsWith(prefix)) || edges.some(e => e.id.startsWith(prefix))) prefix = ':' + prefix;
  return { nodes, edges, byId, adjacency, searchText, prefix };
}
export type GraphIndex = ReturnType<typeof indexGraph>;
function matchesNodeFilters(n: GraphNodeData, filters?: GraphFilters) {
  if (filters?.source) {
    const files = Array.isArray(n.data?.source_files) ? n.data.source_files : [];
    if (n.category === 'Evidence file' && n.label !== filters.source) return false;
    if (n.category !== 'Evidence file' && n.category !== 'Missing evidence'
      && n.data?.source_filename !== filters.source && !files.includes(filters.source)) return false;
  }
  const status = String(n.data?.verification_status || n.data?.resolution_status || '').toUpperCase();
  return !filters?.status || !status || status === filters.status || n.category === 'Evidence file';
}
export function searchGraph(index: GraphIndex, query: string, categories?: Set<string>, filters?: GraphFilters): GraphNodeData[] {
  const terms = query.toLowerCase().trim().split(/\s+/).filter(Boolean);
  if (!terms.length) return [];
  return index.nodes.filter(n => (!categories || categories.has(n.category)) && matchesNodeFilters(n, filters) &&
    terms.every(t => index.searchText.get(n.id)?.includes(t)));
}
export function shortestGraphPath(index: GraphIndex, start: string, end: string, relationships: Set<string>) {
  if (!start || !end || start === end) return [];
  const parent = new Map<string, string | null>([[start, null]]);
  const queue = [start];
  for (let i = 0; i < queue.length; i++) {
    const current = queue[i];
    if (current === end) {
      const path: string[] = [];
      for (let at: string | null = end; at !== null; at = parent.get(at) ?? null) path.push(at);
      return path.reverse();
    }
    for (const edge of index.adjacency.get(current) || []) {
      if (!relationships.has(edge.category)) continue;
      const next = edge.source === current ? edge.target : edge.source;
      if (index.byId.has(next) && !parent.has(next)) { parent.set(next, current); queue.push(next); }
    }
  }
  return [];
}
export function projectGraph(index: GraphIndex, dimension: GroupDimension, view: GraphView,
  categories: Set<string>, relationships: Set<string>, limits: GraphLimits = defaultGraphLimits,
  filters?: GraphFilters) {
  const allowed = index.nodes.filter(n => categories.has(n.category) && matchesNodeFilters(n, filters));
  const allowedIds = new Set(allowed.map(n => n.id));
  const links = index.edges.filter(e => allowedIds.has(e.source) && allowedIds.has(e.target) && relationships.has(e.category)
    && (!filters?.status || String(e.data?.review_status || '').toUpperCase() === filters.status)
    && (!filters?.minConfidence || typeof e.data?.similarity_score !== 'number' || e.data.similarity_score >= filters.minConfidence));
  const groups = new Map<string, GraphNodeData[]>();
  for (const n of allowed) {
    const key = groupKey(n, dimension);
    const members = groups.get(key);
    if (members) members.push(n);
    else groups.set(key, [n]);
  }
  const orderedGroups = [...groups.keys()].sort((a, b) => a.localeCompare(b));
  let scope = allowed;
  let keys: string[] = [];
  if (view.kind === 'group') scope = groups.get(view.key) || [];
  if (view.kind === 'focus') {
    const found = new Set<string>();
    if (allowedIds.has(view.id)) found.add(view.id);
    let frontier = [...found];
    for (let level = 0; level < view.depth; level++) {
      const next: string[] = [];
      for (const id of frontier) for (const e of index.adjacency.get(id) || []) {
        if (!relationships.has(e.category) || !allowedIds.has(e.source) || !allowedIds.has(e.target)) continue;
        const other = e.source === id ? e.target : e.source;
        if (!found.has(other)) { found.add(other); next.push(other); }
      }
      frontier = next;
    }
    scope = [...found].map(id => index.byId.get(id)!).filter(Boolean);
  }
  const scopeIds = new Set(scope.map(n => n.id));
  const scopeEdges = view.kind === 'overview' ? links : links.filter(e => scopeIds.has(e.source) || scopeIds.has(e.target));
  const pageSize = Math.max(1, Math.min(limits.pageSize, limits.detailNodes));
  const total = view.kind === 'overview' ? orderedGroups.length : scope.length;
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const page = Math.min(Math.max(0, view.page), pages - 1);
  const display: GraphNodeData[] = [];
  const representative = new Map<string, string>();
  if (view.kind === 'overview') {
    keys = orderedGroups.slice(page * pageSize, (page + 1) * pageSize);
    for (const key of keys) {
      const id = index.prefix + 'group:' + dimension + ':' + encodeURIComponent(key);
      const members = groups.get(key)!;
      display.push({ id, category: 'Cluster', label: key, data: { cluster_count: members.length,
        cluster_key: key } });
      for (const n of members) representative.set(n.id, id);
    }
  } else {
    const ordered = [...scope].sort((a, b) => {
      if (view.kind === 'focus') {
        if (a.id === view.id) return -1;
        if (b.id === view.id) return 1;
      }
      return a.label.localeCompare(b.label) || a.id.localeCompare(b.id);
    });
    display.push(...ordered.slice(page * pageSize, (page + 1) * pageSize));
    for (const n of display) representative.set(n.id, n.id);
  }
  const bundles = new Map<string, { edge: GraphEdgeData; members: GraphEdgeData[] }>();
  for (const e of scopeEdges) {
    const source = representative.get(e.source), target = representative.get(e.target);
    if (!source || !target || (view.kind === 'overview' && source === target)) continue;
    const key = view.kind === 'overview' ? JSON.stringify([source, target, e.category,
      e.data?.relationship_type || '', Boolean(e.data?.is_placeholder_edge)]) : e.id;
    const existing = bundles.get(key);
    if (existing) { existing.members.push(e); continue; }
    const edge = view.kind === 'overview' ? { id: index.prefix + 'edge:' + key, source, target,
      category: e.category, label: e.label, data: { relationship_type: e.data?.relationship_type,
        is_placeholder_edge: e.data?.is_placeholder_edge, directional: e.data?.directional } } : e;
    bundles.set(key, { edge, members: [e] });
  }
  const allBundles = [...bundles.values()].sort((a, b) =>
    Number(b.members[0].data?.priority === 'high') - Number(a.members[0].data?.priority === 'high') ||
    b.members.length - a.members.length || a.edge.id.localeCompare(b.edge.id));
  const shown = allBundles.slice(0, Math.max(1, limits.edgeLimit));
  return { nodes: display, edges: shown.map(b => b.edge),
    edgeMembers: new Map(shown.map(b => [b.edge.id, b.members])), groups, scope, scopeEdges,
    page, pages, total, omittedBundles: allBundles.length - shown.length };
}
