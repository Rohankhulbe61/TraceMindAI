import type { GraphEdgeData, GraphNodeData } from '../../types/api';

/** Deterministic synthetic records for tests and performance measurements only. */
export function syntheticInvestigation(size: number) {
  const nodes: GraphNodeData[] = [];
  const edges: GraphEdgeData[] = [];
  for (let i = 0; i < size; i++) {
    const bucket = i % 20;
    const category = bucket < 6 ? 'Evidence file' : bucket < 10 ? 'Person' : bucket < 13 ? 'Transaction'
      : bucket < 16 ? 'Event' : bucket < 18 ? 'Email' : bucket === 18 ? 'Finding' : 'Missing evidence';
    const label = category === 'Evidence file' ? 'record-' + i + '.pdf' : category + ' ' + i;
    nodes.push({ id: 'record-' + i, category, label, data: {
      source_filename: 'record-' + (Math.floor(i / 20) * 20) + '.pdf',
      case_id: 'CASE-' + Math.floor(i / 100), transaction_id: 'TX-' + Math.floor(i / 20),
      verification_status: 'PENDING', description: category + ' from source ' + Math.floor(i / 20),
    } });
  }
  for (let i = 1; i < size; i++) {
    const source = Math.floor(i / 20) * 20;
    if (source !== i) edges.push({ id: 'mention-' + i, source: 'record-' + source, target: 'record-' + i,
      category: 'Mentioned in', label: 'Mentioned in', data: { directional: true, priority: 'medium' } });
    if (i > 20 && i % 3 === 0) edges.push({ id: 'candidate-' + i, source: 'record-' + i,
      target: 'record-' + (i - 20), category: 'Candidate match', label: 'Candidate match',
      data: { similarity_score: .75, priority: 'low' } });
  }
  return { nodes, edges };
}
