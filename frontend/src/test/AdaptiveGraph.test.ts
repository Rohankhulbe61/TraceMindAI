import { describe, expect, it } from 'vitest';
import { defaultGraphLimits, groupKey, indexGraph, isAdaptiveGraph, projectGraph, searchGraph, shortestGraphPath,
  type GraphView } from '../components/graph/adaptiveGraph';
import { syntheticInvestigation } from './fixtures/adaptiveGraphFixture';

describe('Adaptive investigation graph', () => {
  it('switches according to configurable complexity limits', () => {
    expect(isAdaptiveGraph(50, 70)).toBe(false);
    expect(isAdaptiveGraph(50, 161)).toBe(true);
    expect(isAdaptiveGraph(81, 10)).toBe(true);
    expect(isAdaptiveGraph(50, 70, { ...defaultGraphLimits, detailNodes: 30 })).toBe(true);
  });
  it.each([50, 250, 1000, 5000])('bounds the projection for %i records without changing originals', size => {
    const data = syntheticInvestigation(size);
    const original = JSON.stringify(data);
    const index = indexGraph(data.nodes, data.edges);
    const categories = new Set(data.nodes.map(n => n.category));
    const relationships = new Set(data.edges.map(e => e.category));
    const overview: GraphView = { kind: 'overview', page: 0 };
    for (const dimension of ['category', 'source', 'case', 'transaction'] as const) {
      const result = projectGraph(index, dimension, overview, categories, relationships);
      expect(result.nodes.length).toBeLessThanOrEqual(defaultGraphLimits.pageSize);
      expect(result.edges.length).toBeLessThanOrEqual(defaultGraphLimits.edgeLimit);
      expect([...result.groups.values()].reduce((sum, group) => sum + group.length, 0)).toBe(size);
      for (const members of result.edgeMembers.values()) expect(members.every(e => data.edges.includes(e))).toBe(true);
    }
    const key = groupKey(data.nodes[0], 'category');
    const group = projectGraph(index, 'category', { kind: 'group', key, page: 0 }, categories, relationships);
    expect(group.nodes.every(n => index.byId.get(n.id) === n)).toBe(true);
    expect(searchGraph(index, 'record-' + (size - 1)).some(n => n.id === 'record-' + (size - 1))).toBe(true);
    const focused = projectGraph(index, 'category', { kind: 'focus', id: 'record-0', depth: 1, page: 0 }, categories, relationships);
    expect(focused.nodes[0].id).toBe('record-0');
    expect(shortestGraphPath(index, 'record-0', 'record-1', relationships)).toEqual(['record-0', 'record-1']);
    expect(JSON.stringify(data)).toBe(original);
  });
  it('filters categories, sources, statuses and relationship types before projection', () => {
    const data = syntheticInvestigation(250);
    const index = indexGraph(data.nodes, data.edges);
    const result = projectGraph(index, 'category', { kind: 'overview', page: 0 }, new Set(['Person']),
      new Set(['Mentioned in']), defaultGraphLimits, { source: '', status: 'PENDING', minConfidence: .8 });
    expect([...result.groups.keys()]).toEqual(['Person']);
    expect(result.scopeEdges.every(e => e.category === 'Mentioned in')).toBe(true);
    const source = projectGraph(index, 'source', { kind: 'overview', page: 0 },
      new Set(data.nodes.filter(n => n.category !== 'Missing evidence').map(n => n.category)),
      new Set(['Mentioned in']), defaultGraphLimits, { source: 'record-0.pdf', status: '', minConfidence: 0 });
    expect([...source.groups.keys()]).toEqual(['record-0.pdf']);
  });
});
