import type { GraphEdgeData, GraphNodeData } from '../../types/api';

export type LayoutMode = 'compact' | 'balanced' | 'clustered' | 'radial' | 'flow';
export type Direction = 'LR' | 'TB';
export type LayoutNode = { raw: GraphNodeData; x: number; y: number; width: number; height: number };
export type LayoutGroup = { id: string; label: string; x: number; y: number; width: number; height: number };
export type LayoutResult = { nodes: LayoutNode[]; groups: LayoutGroup[] };
export type Point = { x: number; y: number };

const rank: Record<string, number> = {
  'Evidence file': 0, Email: 1, Person: 1, Organisation: 1, Organization: 1, Location: 1,
  Account: 1, 'IP address': 1, 'Case ID': 1, Transaction: 2, Amount: 2, Event: 2,
  Finding: 3, 'Missing evidence': 3,
};
export function nodeSize(n: GraphNodeData) {
  const width = Math.min(266, Math.max(170, 54 + Math.min(n.label.length, 30) * 6.8));
  const lines = n.label.length > (width - 30) / 7 ? 2 : 1;
  const status = Boolean(n.data?.verification_status || n.data?.resolution_status || n.data?.cluster_count);
  const description = typeof n.data?.description === 'string' && Boolean(n.data.description.trim());
  return { width: Math.round(width), height: 43 + lines * 19 + (status ? 17 : 0) + (description ? 36 : 0) };
}
function stable(a: GraphNodeData, b: GraphNodeData) {
  return (rank[a.category] ?? 1) - (rank[b.category] ?? 1)
    || a.category.localeCompare(b.category) || a.label.localeCompare(b.label) || a.id.localeCompare(b.id);
}
function eventTime(n: GraphNodeData): number {
  const value = String(n.data?.normalized_timestamp || n.data?.timestamp || n.data?.original_timestamp || '');
  if (!value || n.data?.timestamp_status === 'INVALID') return Infinity;
  const numeric = /^(\d{1,2})[/-](\d{1,2})[/-](\d{4})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(AM|PM)?)?$/i.exec(value);
  if (numeric) {
    const [, day, month, year, hour = '0', minute = '0', second = '0', meridian] = numeric;
    let h = Number(hour);
    if (meridian) h = h % 12 + (meridian.toUpperCase() === 'PM' ? 12 : 0);
    const time = Date.UTC(Number(year), Number(month) - 1, Number(day), h, Number(minute), Number(second));
    return Number.isFinite(time) ? time : Infinity;
  }
  const time = Date.parse(value);
  return Number.isFinite(time) ? time : Infinity;
}

/** Layout coordinates only. Edges in the result are always the original evidence edges. */
export function layoutGraph(raw: GraphNodeData[], edges: GraphEdgeData[], mode: LayoutMode,
  direction: Direction, focusId?: string): LayoutResult {
  if (!raw.length) return { nodes: [], groups: [] };
  const sorted = [...raw].sort(stable);
  const sizes = new Map(sorted.map(n => [n.id, nodeSize(n)]));
  if (mode === 'clustered') {
    const categories = new Map<string, GraphNodeData[]>();
    for (const n of sorted) categories.set(n.category, [...(categories.get(n.category) || []), n]);
    const blocks = [...categories].map(([label, members]) => {
      const cols = Math.min(3, Math.ceil(Math.sqrt(members.length)));
      const cellW = Math.max(...members.map(n => sizes.get(n.id)!.width)) + 18;
      const cellH = Math.max(...members.map(n => sizes.get(n.id)!.height)) + 14;
      return { label, members, cols, cellW, cellH, width: cols * cellW + 20,
        height: Math.ceil(members.length / cols) * cellH + 42 };
    });
    const nodes: LayoutNode[] = [], groups: LayoutGroup[] = [];
    const columns = direction === 'LR' ? Math.min(3, Math.ceil(Math.sqrt(blocks.length))) : 2;
    let y = 0;
    for (let i = 0; i < blocks.length; i += columns) {
      const row = blocks.slice(i, i + columns);
      let x = 0;
      for (const block of row) {
        groups.push({ id: 'layout-group:' + block.label, label: block.label, x, y, width: block.width, height: block.height });
        block.members.forEach((n, j) => nodes.push({ raw: n, x: x + 10 + (j % block.cols) * block.cellW,
          y: y + 32 + Math.floor(j / block.cols) * block.cellH, ...sizes.get(n.id)! }));
        x += block.width + 38;
      }
      y += Math.max(...row.map(b => b.height)) + 38;
    }
    return { nodes, groups };
  }
  if (mode === 'radial') {
    const center = sorted.find(n => n.id === focusId) || sorted[0];
    const neighbors = new Set<string>();
    edges.forEach(e => { if (e.source === center.id) neighbors.add(e.target); if (e.target === center.id) neighbors.add(e.source); });
    const rest = sorted.filter(n => n.id !== center.id).sort((a, b) =>
      Number(neighbors.has(b.id)) - Number(neighbors.has(a.id)) || stable(a, b));
    const nodes: LayoutNode[] = [{ raw: center, x: -sizes.get(center.id)!.width / 2,
      y: -sizes.get(center.id)!.height / 2, ...sizes.get(center.id)! }];
    let slot = 0;
    for (const n of rest) {
      const size = sizes.get(n.id)!;
      let candidate: LayoutNode;
      do {
        const ring = Math.floor(Math.sqrt(slot / 8)) + 1;
        const first = 8 * (ring - 1) ** 2, count = 8 * (2 * ring - 1);
        const angle = (slot - first) * Math.PI * 2 / count;
        const radius = ring * 310;
        candidate = { raw: n, x: Math.cos(angle) * radius - size.width / 2,
          y: Math.sin(angle) * radius - size.height / 2, ...size };
        slot++;
      } while (nodes.some(p => overlaps(p, candidate, 18)) && slot < 100000);
      nodes.push(candidate);
    }
    return { nodes, groups: [] };
  }
  const layers = new Map<number, GraphNodeData[]>();
  sorted.forEach(n => {
    const r = rank[n.category] ?? 1;
    layers.set(r, [...(layers.get(r) || []), n]);
  });
  const keys = [...layers.keys()].sort((a, b) => a - b);
  const neighbors = new Map<string, string[]>();
  for (const e of edges) {
    neighbors.set(e.source, [...(neighbors.get(e.source) || []), e.target]);
    neighbors.set(e.target, [...(neighbors.get(e.target) || []), e.source]);
  }
  // Barycentric ordering reduces crossings without adding layout relationships.
  if (mode !== 'flow') {
    for (let pass = 0; pass < 4; pass++) {
      const order = new Map<string, number>();
      keys.forEach(k => layers.get(k)!.forEach((n, i) => order.set(n.id, i)));
      const sweep = pass % 2 ? [...keys].reverse() : keys;
      for (const k of sweep) {
        const score = (n: GraphNodeData) => {
          const values = (neighbors.get(n.id) || []).filter(id => order.has(id)).map(id => order.get(id)!);
          return values.length ? values.reduce((a, b) => a + b, 0) / values.length : order.get(n.id)!;
        };
        layers.get(k)!.sort((a, b) => score(a) - score(b) || stable(a, b));
      }
    }
  } else {
    for (const layer of layers.values()) layer.sort((a, b) =>
      (eventTime(a) - eventTime(b)) || stable(a, b));
  }
  const gap = mode === 'balanced' ? 28 : 14;
  const rankGap = mode === 'balanced' ? 88 : mode === 'flow' ? 76 : 52;
  const horizontal = direction === 'LR';
  // Pack consecutive hierarchy levels into lanes. Small levels share a lane so
  // isolated findings do not create a full additional column.
  const ordered = keys.flatMap(k => layers.get(k)!);
  const averageWidth = ordered.reduce((s, n) => s + sizes.get(n.id)!.width, 0) / ordered.length;
  const averageHeight = ordered.reduce((s, n) => s + sizes.get(n.id)!.height, 0) / ordered.length;
  const aspect = mode === 'balanced' ? 1.5 : 1.9;
  const capacity = Math.max(1, Math.ceil(Math.sqrt(ordered.length *
    (horizontal ? averageWidth / averageHeight / aspect : averageHeight / averageWidth * aspect))));
  const lanes = Array.from({ length: Math.ceil(ordered.length / capacity) }, (_, i) =>
    ordered.slice(i * capacity, (i + 1) * capacity));
  const chunks = lanes.map(lane => [lane]);
  const span = (chunk: GraphNodeData[]) => chunk.reduce((sum, n) =>
    sum + (horizontal ? sizes.get(n.id)!.height : sizes.get(n.id)!.width) + gap, -gap);
  const spans = chunks.map(parts => Math.max(...parts.map(span)));
  const maxSpan = Math.max(...spans);
  let along = 0;
  const nodes: LayoutNode[] = [];
  chunks.forEach((_parts, i) => {
    chunks[i].forEach((layer, part) => {
      const depth = Math.max(...layer.map(n => horizontal ? sizes.get(n.id)!.width : sizes.get(n.id)!.height));
      let cross = (maxSpan - span(layer)) / 2;
      layer.forEach(n => {
        const size = sizes.get(n.id)!;
        nodes.push({ raw: n, x: horizontal ? along + (depth - size.width) / 2 : cross,
          y: horizontal ? cross : along + (depth - size.height) / 2, ...size });
        cross += (horizontal ? size.height : size.width) + gap;
      });
      along += depth + (part === chunks[i].length - 1 ? rankGap : 20);
    });
  });
  return { nodes, groups: [] };
}

export function overlaps(a: { x: number; y: number; width: number; height: number },
  b: { x: number; y: number; width: number; height: number }, gap = 0) {
  return a.x < b.x + b.width + gap && a.x + a.width + gap > b.x
    && a.y < b.y + b.height + gap && a.y + a.height + gap > b.y;
}
