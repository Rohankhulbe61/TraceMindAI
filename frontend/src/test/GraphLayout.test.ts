import { describe, expect, it } from 'vitest';
import { layoutGraph, overlaps, type LayoutMode } from '../components/graph/graphLayout';
import { routeEdges, roundedPath } from '../components/graph/graphRouting';
import type { GraphNodeData, GraphEdgeData } from '../types/api';

// Geometry-only fixtures exercise layout limits without supplying investigation evidence.
const nodes = (count: number): GraphNodeData[] => Array.from({ length: count }, (_, i) => ({
  id: String(i), label: i % 4 ? 'Node ' + i : 'Long identifier '.repeat(8),
  category: ['Evidence file', 'Person', 'Transaction', 'Missing evidence', 'Finding'][i % 5], data: {},
}));
const edges = (count: number): GraphEdgeData[] => Array.from({ length: Math.max(0, count - 1) }, (_, i) => ({
  id: 'edge-' + i, source: String(i), target: String(i + 1), label: 'Mentioned in',
  category: 'Mentioned in', data: {},
}));

describe('Evidence graph geometry', () => {
  it.each<LayoutMode>(['compact', 'balanced', 'clustered', 'radial', 'flow'])(
    'positions every node without overlap in %s in both directions', mode => {
      for (const direction of ['LR', 'TB'] as const) {
        const input = nodes(137);
        const result = layoutGraph(input, edges(input.length), mode, direction, '4');
        expect(result.nodes).toHaveLength(input.length);
        expect(new Set(result.nodes.map(n => n.raw.id)).size).toBe(input.length);
        for (let i = 0; i < result.nodes.length; i++) {
          for (let j = i + 1; j < result.nodes.length; j++) {
            expect(overlaps(result.nodes[i], result.nodes[j])).toBe(false);
          }
        }
        expect(layoutGraph(input, edges(input.length), mode, direction, '4')).toEqual(result);
        if (mode === 'clustered') expect(result.groups).toHaveLength(5);
      }
    },
  );

  it('handles empty, disconnected and dense inputs without changing evidence', () => {
    expect(layoutGraph([], [], 'compact', 'LR').nodes).toEqual([]);
    const input = nodes(80);
    const links = edges(80).filter((_, i) => i % 3 !== 0);
    links.push({ ...links[0], id: 'self', target: links[0].source });
    const original = JSON.stringify({ input, links });
    const layout = layoutGraph(input, links, 'compact', 'LR');
    const routes = routeEdges(layout.nodes, links, 'LR');
    expect(routes.size).toBe(links.length);
    for (const route of routes.values()) {
      expect(roundedPath(route.points)).not.toMatch(/NaN|Infinity/);
      route.points.slice(1).forEach((p, i) => {
        expect(p.x === route.points[i].x || p.y === route.points[i].y).toBe(true);
      });
    }
    expect(JSON.stringify({ input, links })).toBe(original);
  });

  it('routes around an intervening node', () => {
    const input = nodes(3);
    const placed = input.map((raw, i) => ({ raw, x: i * 300, y: 0, width: 200, height: 80 }));
    const link = { ...edges(2)[0], target: '2' };
    const route = routeEdges(placed, [link], 'LR').get(link.id)!;
    expect(route.points.some(p => p.y < 0 || p.y > 80)).toBe(true);
  });
});
