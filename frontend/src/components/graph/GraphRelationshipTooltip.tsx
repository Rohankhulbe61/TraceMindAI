import React from 'react';
import { ArrowRight, GitCompare } from 'lucide-react';
import type { GraphEdgeData, GraphNodeData } from '../../types/api';

interface GraphRelationshipTooltipProps {
  edge: GraphEdgeData;
  sourceNode?: GraphNodeData;
  targetNode?: GraphNodeData;
  anchor: { x: number; y: number };
  containerBounds: { width: number; height: number };
}

export const GraphRelationshipTooltip: React.FC<GraphRelationshipTooltipProps> = ({
  edge,
  sourceNode,
  targetNode,
  anchor,
  containerBounds,
}) => {
  const tipW = 276;
  const tipH = 128;
  const left = Math.max(10, Math.min(containerBounds.width - tipW - 10, anchor.x - tipW / 2));
  const top = anchor.y < containerBounds.height * 0.45
    ? Math.min(containerBounds.height - tipH - 10, anchor.y + 16)
    : Math.max(10, anchor.y - tipH - 14);

  const supporting = edge.data?.supporting_evidence || [];
  const sourceNames = Array.from(new Set(supporting.map((s) => s.source_filename).filter(Boolean)));
  const sim = edge.data?.similarity_score;

  return (
    <div
      role="status"
      aria-label={`Relationship ${edge.category}`}
      className="pointer-events-none absolute z-30 w-[276px] rounded-xl p-3 glass-tooltip transition-opacity duration-150"
      style={{
        left,
        top,
        backgroundColor: 'var(--graph-preview-bg)',
        backdropFilter: 'blur(28px) saturate(118%)',
        WebkitBackdropFilter: 'blur(28px) saturate(118%)',
        borderColor: edge.data?.is_placeholder_edge
          ? 'var(--status-critical-border)'
          : 'var(--glass-floating-border)',
      }}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5 text-[10.5px] font-semibold uppercase tracking-wider" style={{ color: 'var(--accent-primary)' }}>
          <GitCompare className="w-3.5 h-3.5 shrink-0" />
          {edge.data?.relationship_type || edge.category}
        </span>
        {typeof sim === 'number' && (
          <span className="text-[10.5px] font-mono tabular-nums tm-pill-warm px-1.5 py-0.5 rounded-full">
            {(sim * 100).toFixed(0)}%
          </span>
        )}
      </div>

      <div className="mt-1.5 flex items-center gap-1.5 text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
        <span className="truncate max-w-[105px]">{sourceNode?.label || edge.source}</span>
        <ArrowRight className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--accent-primary)' }} />
        <span className="truncate max-w-[105px]">{targetNode?.label || edge.target}</span>
      </div>

      <div className="mt-2 pt-1.5 border-t space-y-0.5 text-[11px]" style={{ borderColor: 'var(--divider-subtle)', color: 'var(--text-secondary)' }}>
        {edge.data?.matching_method && (
          <div className="truncate" title={edge.data.matching_method}>
            <span style={{ color: 'var(--text-muted)' }}>Method: </span>
            {edge.data.matching_method}
          </div>
        )}
        {sourceNames.length > 0 && (
          <div className="truncate" title={sourceNames.join(', ')}>
            <span style={{ color: 'var(--text-muted)' }}>Sources: </span>
            {sourceNames.slice(0, 2).join(', ')}{sourceNames.length > 2 ? ` +${sourceNames.length - 2}` : ''}
          </div>
        )}
        {edge.data?.review_status && (
          <div>
            <span style={{ color: 'var(--text-muted)' }}>Status: </span>
            {edge.data.review_status}
          </div>
        )}
      </div>
    </div>
  );
};
