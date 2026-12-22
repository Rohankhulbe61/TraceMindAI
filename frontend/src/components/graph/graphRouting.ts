import type { GraphEdgeData } from '../../types/api';
import type { Direction, LayoutNode, Point } from './graphLayout';

type Rect = { x: number; y: number; width: number; height: number; id: string };
export type RoutedEdge = { points: Point[]; label: Point; labelVisible: boolean };
const rectOf = (n: LayoutNode): Rect => ({ ...n, id: n.raw.id });
const intersects = (a: Point, b: Point, r: Rect) => a.x === b.x
  ? a.x > r.x - 4 && a.x < r.x + r.width + 4 && Math.max(a.y, b.y) > r.y - 4 && Math.min(a.y, b.y) < r.y + r.height + 4
  : a.y > r.y - 4 && a.y < r.y + r.height + 4 && Math.max(a.x, b.x) > r.x - 4 && Math.min(a.x, b.x) < r.x + r.width + 4;
const length = (points: Point[]) => points.slice(1).reduce((s, p, i) => s + Math.abs(p.x - points[i].x) + Math.abs(p.y - points[i].y), 0);
export function shortRelationship(label: string) {
  const labels: Record<string, string> = { 'Semantically related': 'Related', 'Expected evidence': 'Expected',
    'Associated with': 'Associated', 'Mentioned in': 'Mentioned', 'Extracted from': 'Extracted',
    'Supported by': 'Supports', 'Candidate match': 'Candidate' };
  return labels[label] || (label.length > 22 ? label.slice(0, 20) + '…' : label);
}

/** Route in a common horizontal coordinate system, then transpose for TB. */
export function routeEdges(nodes: LayoutNode[], edges: GraphEdgeData[], direction: Direction): Map<string, RoutedEdge> {
  const flip = (p: Point): Point => direction === 'LR' ? p : { x: p.y, y: p.x };
  const rects: Rect[] = nodes.map(rectOf).map(r => direction === 'LR' ? r :
    { id: r.id, x: r.y, y: r.x, width: r.height, height: r.width });
  const byId = new Map(rects.map(r => [r.id, r]));
  const top = Math.min(...rects.map(r => r.y), 0), bottom = Math.max(...rects.map(r => r.y + r.height), 0);
  const result = new Map<string, RoutedEdge>();
  const occupied: Rect[] = [];
  const ordered = [...edges].sort((a, b) => Number(b.data?.priority === 'high') - Number(a.data?.priority === 'high') || a.id.localeCompare(b.id));
  for (const [index, e] of ordered.entries()) {
    const s = byId.get(e.source), t = byId.get(e.target);
    if (!s || !t) continue;
    if (s.id === t.id) {
      const points = [
        { x: s.x + s.width, y: s.y + s.height / 2 },
        { x: s.x + s.width + 14, y: s.y + s.height / 2 },
        { x: s.x + s.width + 14, y: s.y - 14 },
        { x: s.x - 14, y: s.y - 14 },
        { x: s.x - 14, y: s.y + s.height / 2 },
        { x: s.x, y: s.y + s.height / 2 },
      ].map(flip);
      result.set(e.id, { points, label: points[2], labelVisible: false });
      continue;
    }
    const start = { x: s.x + s.width, y: s.y + s.height / 2 }, end = { x: t.x, y: t.y + t.height / 2 };
    const obstacles = rects.filter(r => r.id !== s.id && r.id !== t.id);
    const near = (x: number, side: 'right' | 'left') => {
      const values = rects.map(r => side === 'right' ? r.x + r.width + 8 : r.x - 8)
        .filter(v => side === 'right' ? v >= x + 8 : v <= x - 8)
        .sort((a, b) => Math.abs(a - x) - Math.abs(b - x));
      return [...new Set([x + (side === 'right' ? 8 : -8), ...values])].slice(0, 5);
    };
    const xs = near(start.x, 'right'), xt = near(end.x, 'left');
    let best: Point[] = [], bestCost = Infinity;
    const consider = (points: Point[]) => {
      const compact = points.filter((p, i) => !i || p.x !== points[i - 1].x || p.y !== points[i - 1].y);
      let hits = 0;
      for (let i = 1; i < compact.length; i++) for (const r of obstacles) if (intersects(compact[i - 1], compact[i], r)) hits++;
      const cost = hits * 100000 + length(compact) + compact.length * 8;
      if (cost < bestCost) { best = compact; bestCost = cost; }
    };
    for (const x of [...xs, ...xt, (start.x + end.x) / 2]) {
      if (x >= start.x && x <= end.x) consider([start, { x, y: start.y }, { x, y: end.y }, end]);
    }
    // Try nearby horizontal corridors before using the outside of the graph.
    if (bestCost > 100000 || !best.length) {
      const middle = (start.y + end.y) / 2;
      const corridors = [...new Set(rects.flatMap(r => [r.y - 9, r.y + r.height + 9]))]
        .sort((a, b) => Math.abs(a - middle) - Math.abs(b - middle)).slice(0, 8);
      for (const a of xs.slice(0, 3)) for (const b of xt.slice(0, 3))
        for (const y of [...corridors, top - 18 - index % 8 * 8, bottom + 18 + index % 8 * 8]) {
        consider([start, { x: a, y: start.y }, { x: a, y }, { x: b, y }, { x: b, y: end.y }, end]);
      }
    }
    if (!best.length) best = [start, { x: start.x + 8, y: start.y }, { x: start.x + 8, y: end.y }, end];
    const points = best.map(flip);
    const segments = points.slice(1).map((p, i) => ({ x: (p.x + points[i].x) / 2, y: (p.y + points[i].y) / 2,
      length: Math.abs(p.x - points[i].x) + Math.abs(p.y - points[i].y) })).sort((a, b) => b.length - a.length);
    const labelWidth = shortRelationship(e.label).length * 7 + 16;
    let label = segments[0] || points[0], labelVisible = false;
    for (const candidate of segments) {
      const box = { x: candidate.x - labelWidth / 2, y: candidate.y - 11, width: labelWidth, height: 22, id: e.id };
      if (!nodes.some(n => intersects({ x: box.x, y: box.y + 11 }, { x: box.x + box.width, y: box.y + 11 }, rectOf(n)))
        && !occupied.some(r => box.x < r.x + r.width + 4 && box.x + box.width + 4 > r.x && box.y < r.y + r.height + 4 && box.y + box.height + 4 > r.y)) {
        label = candidate; labelVisible = true; occupied.push(box); break;
      }
    }
    result.set(e.id, { points, label, labelVisible });
  }
  return result;
}

export function roundedPath(points: Point[], radius = 7) {
  if (!points.length) return '';
  let path = 'M ' + points[0].x + ' ' + points[0].y;
  for (let i = 1; i < points.length - 1; i++) {
    const a = points[i - 1], b = points[i], c = points[i + 1];
    const ab = Math.hypot(b.x - a.x, b.y - a.y), bc = Math.hypot(c.x - b.x, c.y - b.y);
    const r = Math.min(radius, ab / 2, bc / 2);
    if (!ab || !bc) continue;
    path += ' L ' + (b.x - (b.x - a.x) * r / ab) + ' ' + (b.y - (b.y - a.y) * r / ab)
      + ' Q ' + b.x + ' ' + b.y + ' ' + (b.x + (c.x - b.x) * r / bc) + ' ' + (b.y + (c.y - b.y) * r / bc);
  }
  const end = points[points.length - 1];
  return path + ' L ' + end.x + ' ' + end.y;
}
