import React from 'react';
import {
  X,
  Eye,
  ArrowRight,
  GitBranch,
  FileText,
  ExternalLink,
  AlertTriangle,
  Link2,
} from 'lucide-react';
import type { GraphEdgeData, GraphNodeData } from '../../types/api';
import { StatusBadge } from '../StatusBadge';

export interface ConnectedRelationship {
  edge: GraphEdgeData;
  otherNode: GraphNodeData;
  direction: 'outgoing' | 'incoming';
}

interface GraphNodeDetailPanelProps {
  selectedNode: GraphNodeData | null;
  selectedEdge: GraphEdgeData | null;
  allNodes: GraphNodeData[];
  relationships: ConnectedRelationship[];
  shortestPathIds: string[];
  pathTargetId: string;
  onSelectPathTarget: (targetId: string) => void;
  onSelectNode: (node: GraphNodeData) => void;
  onSelectEdge: (edge: GraphEdgeData) => void;
  onOpenEvidence: (evidenceId: string, location?: string, recordId?: string) => void;
  onNavigateRoute: (route: string) => void;
  onClose: () => void;
}

export const GraphNodeDetailPanel: React.FC<GraphNodeDetailPanelProps> = ({
  selectedNode,
  selectedEdge,
  allNodes,
  relationships,
  shortestPathIds,
  pathTargetId,
  onSelectPathTarget,
  onSelectNode,
  onSelectEdge,
  onOpenEvidence,
  onNavigateRoute,
  onClose,
}) => {
  if (!selectedNode && !selectedEdge) return null;

  const nodeById = new Map(allNodes.map((n) => [n.id, n]));

  const renderNodePanel = (node: GraphNodeData) => {
    const d = node.data || {};
    const isGap = node.category === 'Missing evidence' || Boolean(d.is_placeholder);
    const mentions = Array.isArray(d.mentions)
      ? (d.mentions as Array<{ record_id?: string; evidence_id?: string; source_filename?: string; location?: string; excerpt?: string }>)
      : [];
    const supportingGapSources = Array.isArray(d.supporting_sources)
      ? (d.supporting_sources as Array<{ record_id?: string; evidence_id?: string; source_filename?: string; location?: string; excerpt?: string }>)
      : [];
    const evidenceRefs = mentions.length > 0 ? mentions : supportingGapSources;
    const directEvidenceId = typeof d.evidence_id === 'string' ? d.evidence_id : evidenceRefs[0]?.evidence_id;
    const statusStr = String(d.verification_status || d.resolution_status || d.timestamp_status || '');

    return (
      <div className="flex flex-col h-full">
        {/* Header */}
        <div
          className="px-4 py-3.5 border-b flex items-start justify-between gap-3"
          style={{ borderColor: 'var(--divider-subtle)' }}
        >
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[10.5px] uppercase tracking-wider font-semibold" style={{ color: 'var(--accent-primary)' }}>
                {node.category}
              </span>
              {statusStr && <StatusBadge value={statusStr} />}
            </div>
            <h3 className="text-sm sm:text-base font-semibold break-words leading-snug" style={{ color: 'var(--text-primary)' }}>
              {node.label}
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close contextual panel"
            className="p-1.5 rounded-lg hover:bg-[var(--bg-hover)] cursor-pointer shrink-0"
            style={{ color: 'var(--text-secondary)' }}
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Scrollable Body */}
        <div className="flex-1 overflow-y-auto p-4 space-y-4 text-xs">
          {/* Overview */}
          <section className="rounded-xl p-3 glass-card space-y-2">
            <div className="text-[10.5px] uppercase tracking-wider font-semibold" style={{ color: 'var(--text-muted)' }}>
              Overview
            </div>
            <div className="space-y-1.5">
              {typeof d.evidence_id === 'string' && (
                <div className="flex justify-between gap-2">
                  <span style={{ color: 'var(--text-muted)' }}>Evidence ID</span>
                  <span className="font-mono" style={{ color: 'var(--text-primary)' }}>{d.evidence_id}</span>
                </div>
              )}
              {typeof d.source_filename === 'string' && (
                <div className="flex justify-between gap-2">
                  <span style={{ color: 'var(--text-muted)' }}>Source</span>
                  <span className="truncate max-w-[200px]" title={d.source_filename}>{d.source_filename}</span>
                </div>
              )}
              {typeof d.file_format === 'string' && (
                <div className="flex justify-between gap-2">
                  <span style={{ color: 'var(--text-muted)' }}>File Format</span>
                  <span className="font-mono">{d.file_format}</span>
                </div>
              )}
              {typeof d.file_size === 'number' && (
                <div className="flex justify-between gap-2">
                  <span style={{ color: 'var(--text-muted)' }}>File Size</span>
                  <span className="tabular-nums">{(d.file_size / 1024).toFixed(1)} KiB</span>
                </div>
              )}
              {typeof d.sha256_hash === 'string' && (
                <div>
                  <div style={{ color: 'var(--text-muted)' }}>SHA-256 Digest</div>
                  <div className="font-mono text-[10.5px] break-all mt-0.5" style={{ color: 'var(--text-secondary)' }}>
                    {d.sha256_hash}
                  </div>
                </div>
              )}
              {typeof d.normalized_value === 'string' && (
                <div className="flex justify-between gap-2">
                  <span style={{ color: 'var(--text-muted)' }}>Normalized Value</span>
                  <span className="font-mono truncate max-w-[180px]">{d.normalized_value}</span>
                </div>
              )}
              {typeof d.original_timestamp === 'string' && (
                <div className="flex justify-between gap-2">
                  <span style={{ color: 'var(--text-muted)' }}>Timestamp</span>
                  <span className="font-mono">{d.original_timestamp}</span>
                </div>
              )}
              {typeof d.description === 'string' && d.description !== node.label && (
                <p className="leading-relaxed pt-1" style={{ color: 'var(--text-secondary)' }}>
                  {d.description}
                </p>
              )}
              {isGap && typeof d.expected_evidence_type === 'string' && (
                <div
                  className="mt-1 p-2.5 rounded-lg space-y-1"
                  style={{
                    backgroundColor: 'var(--status-danger-bg)',
                    border: '1px dashed var(--status-danger-border)',
                  }}
                >
                  <div className="font-semibold flex items-center gap-1.5" style={{ color: 'var(--status-critical)' }}>
                    <AlertTriangle className="w-3.5 h-3.5" />
                    Missing Evidence Placeholder
                  </div>
                  <div>Expected: {d.expected_evidence_type}</div>
                </div>
              )}
            </div>
          </section>

          {/* Shortest Path Explorer */}
          <section className="rounded-xl p-3 glass-card space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[10.5px] uppercase tracking-wider font-semibold inline-flex items-center gap-1.5" style={{ color: 'var(--text-muted)' }}>
                <GitBranch className="w-3.5 h-3.5" style={{ color: 'var(--accent-primary)' }} />
                Shortest Visible Path
              </span>
              {pathTargetId && (
                <button
                  type="button"
                  onClick={() => onSelectPathTarget('')}
                  className="text-[10.5px] cursor-pointer hover:underline"
                  style={{ color: 'var(--accent-primary)' }}
                >
                  Clear path
                </button>
              )}
            </div>
            <select
              value={pathTargetId}
              onChange={(e) => onSelectPathTarget(e.target.value)}
              aria-label="Highlight shortest path to target node"
              className="w-full rounded-lg px-2.5 py-1.5 text-xs tm-input"
            >
              <option value="">Select target node to highlight shortest path...</option>
              {allNodes
                .filter((n) => n.id !== node.id)
                .slice(0, 60)
                .map((n) => (
                  <option key={n.id} value={n.id}>
                    {n.category}: {n.label}
                  </option>
                ))}
            </select>
            {pathTargetId && (
              <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                {shortestPathIds.length >= 2 ? (
                  <div className="flex flex-wrap items-center gap-1 pt-1">
                    {shortestPathIds.map((pid, idx) => (
                      <React.Fragment key={pid}>
                        <span
                          className="px-1.5 py-0.5 rounded font-medium border"
                          style={{
                            backgroundColor: 'var(--bg-elevated)',
                            borderColor: 'var(--border-subtle)',
                            color: 'var(--text-primary)',
                          }}
                        >
                          {nodeById.get(pid)?.label || pid}
                        </span>
                        {idx < shortestPathIds.length - 1 && (
                          <ArrowRight className="w-3 h-3" style={{ color: 'var(--accent-primary)' }} />
                        )}
                      </React.Fragment>
                    ))}
                  </div>
                ) : (
                  <span style={{ color: 'var(--text-muted)' }}>No visible path exists under current filters.</span>
                )}
              </div>
            )}
          </section>

          {/* Relationships */}
          <section className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-[10.5px] uppercase tracking-wider font-semibold" style={{ color: 'var(--text-muted)' }}>
                Relationships ({relationships.length})
              </span>
            </div>
            {relationships.length === 0 ? (
              <p className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                No visible relationships in the current filter view.
              </p>
            ) : (
              <div className="space-y-1.5">
                {relationships.map(({ edge, otherNode, direction }) => (
                  <div
                    key={`${edge.id}-${otherNode.id}`}
                    className="rounded-xl p-2.5 glass-card flex items-center justify-between gap-2"
                  >
                    <button
                      type="button"
                      onClick={() => onSelectNode(otherNode)}
                      className="min-w-0 flex-1 text-left cursor-pointer hover:opacity-90"
                    >
                      <div className="flex items-center gap-1.5 text-[10.5px]" style={{ color: 'var(--accent-primary)' }}>
                        <span>{direction === 'outgoing' ? '→' : '←'} {edge.data?.relationship_type || edge.category}</span>
                        <span style={{ color: 'var(--text-muted)' }}>({otherNode.category})</span>
                      </div>
                      <div className="font-medium truncate mt-0.5" style={{ color: 'var(--text-primary)' }}>
                        {otherNode.label}
                      </div>
                    </button>
                    <button
                      type="button"
                      onClick={() => onSelectEdge(edge)}
                      className="p-1.5 rounded-lg hover:bg-[var(--bg-hover)] cursor-pointer shrink-0"
                      style={{ color: 'var(--text-muted)' }}
                      title="Inspect relationship edge"
                      aria-label={`Inspect relationship with ${otherNode.label}`}
                    >
                      <Link2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Evidence References */}
          {evidenceRefs.length > 0 && (
            <section className="space-y-2">
              <div className="text-[10.5px] uppercase tracking-wider font-semibold" style={{ color: 'var(--text-muted)' }}>
                Evidence References ({evidenceRefs.length})
              </div>
              <div className="space-y-2">
                {evidenceRefs.slice(0, 6).map((ref, idx) => (
                  <div key={`${ref.record_id || ref.evidence_id || idx}`} className="rounded-xl p-2.5 glass-card space-y-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium truncate" style={{ color: 'var(--text-primary)' }}>
                        {ref.source_filename || ref.evidence_id}
                      </span>
                      {ref.location && (
                        <span className="font-mono text-[10px]" style={{ color: 'var(--text-muted)' }}>
                          {ref.location}
                        </span>
                      )}
                    </div>
                    {ref.excerpt && (
                      <p className="text-[11px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                        “{ref.excerpt}”
                      </p>
                    )}
                    {ref.evidence_id && (
                      <button
                        type="button"
                        onClick={() => onOpenEvidence(ref.evidence_id!, ref.location, ref.record_id)}
                        className="inline-flex items-center gap-1 text-[11px] font-medium cursor-pointer hover:underline"
                        style={{ color: 'var(--accent-primary)' }}
                      >
                        <Eye className="w-3 h-3" />
                        Open source record
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}
        </div>

        {/* Sticky Footer Actions */}
        <div
          className="px-4 py-3 border-t flex flex-wrap gap-2"
          style={{ borderColor: 'var(--divider-subtle)' }}
        >
          {directEvidenceId && (
            <button
              type="button"
              onClick={() => onOpenEvidence(directEvidenceId, typeof d.location === 'string' ? d.location : undefined, typeof d.record_id === 'string' ? d.record_id : undefined)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold cursor-pointer tm-btn-champagne"
            >
              <FileText className="w-3.5 h-3.5" />
              Open Source Evidence
            </button>
          )}
          <button
            type="button"
            onClick={() =>
              onNavigateRoute(
                isGap
                  ? '/gaps'
                  : node.category === 'Event'
                    ? '/chronotrace'
                    : '/intelligence'
              )
            }
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium tm-btn-glass cursor-pointer"
          >
            <ExternalLink className="w-3.5 h-3.5" />
            {isGap ? 'Open Evidence Gaps' : node.category === 'Event' ? 'Open ChronoTrace' : 'View Full Details'}
          </button>
        </div>
      </div>
    );
  };

  const renderEdgePanel = (edge: GraphEdgeData) => {
    const src = nodeById.get(edge.source);
    const tgt = nodeById.get(edge.target);
    const supporting = edge.data?.supporting_evidence || [];

    return (
      <div className="flex flex-col h-full">
        <div
          className="px-4 py-3.5 border-b flex items-start justify-between gap-3"
          style={{ borderColor: 'var(--divider-subtle)' }}
        >
          <div className="min-w-0 space-y-1">
            <div className="text-[10.5px] uppercase tracking-wider font-semibold" style={{ color: 'var(--accent-primary)' }}>
              Relationship Edge
            </div>
            <h3 className="text-sm sm:text-base font-semibold leading-snug" style={{ color: 'var(--text-primary)' }}>
              {edge.data?.relationship_type || edge.category}
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close relationship panel"
            className="p-1.5 rounded-lg hover:bg-[var(--bg-hover)] cursor-pointer shrink-0"
            style={{ color: 'var(--text-secondary)' }}
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-4 text-xs">
          <div className="rounded-xl p-3 glass-card space-y-2">
            <div className="text-[10.5px] uppercase tracking-wider font-semibold" style={{ color: 'var(--text-muted)' }}>
              Connected Nodes
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {src && (
                <button
                  type="button"
                  onClick={() => onSelectNode(src)}
                  className="px-2.5 py-1.5 rounded-lg glass-card hover:border-[var(--accent-primary-border)] cursor-pointer font-medium"
                >
                  {src.label}
                </button>
              )}
              <ArrowRight className="w-3.5 h-3.5" style={{ color: 'var(--accent-primary)' }} />
              {tgt && (
                <button
                  type="button"
                  onClick={() => onSelectNode(tgt)}
                  className="px-2.5 py-1.5 rounded-lg glass-card hover:border-[var(--accent-primary-border)] cursor-pointer font-medium"
                >
                  {tgt.label}
                </button>
              )}
            </div>
            {edge.data?.event_ids?.length ? (
              <div className="break-words">
                <strong>{edge.data.finding_id} · {edge.data.event_ids.length} supporting events</strong>
                <div className="mt-1 font-mono">{edge.data.event_ids.join(', ')}</div>
              </div>
            ) : null}
            {edge.data?.matching_method && (
              <div className="pt-1">
                <span style={{ color: 'var(--text-muted)' }}>Methodology: </span>
                <span style={{ color: 'var(--text-secondary)' }}>{edge.data.matching_method}</span>
              </div>
            )}
            {typeof edge.data?.similarity_score === 'number' && (
              <div>
                <span style={{ color: 'var(--text-muted)' }}>Algorithmic Score: </span>
                <span className="font-mono" style={{ color: 'var(--accent-primary)' }}>
                  {edge.data.similarity_score.toFixed(3)}
                </span>
              </div>
            )}
            {edge.data?.review_status && (
              <div className="pt-0.5">
                <StatusBadge value={edge.data.review_status} />
              </div>
            )}
          </div>

          {supporting.length > 0 && (
            <div className="space-y-2">
              <div className="text-[10.5px] uppercase tracking-wider font-semibold" style={{ color: 'var(--text-muted)' }}>
                Supporting Evidence ({supporting.length})
              </div>
              {supporting.map((s, idx) => (
                <div key={`${s.record_id || s.evidence_id || idx}`} className="rounded-xl p-2.5 glass-card space-y-1.5">
                  <div className="font-medium">{s.source_filename} ({s.location})</div>
                  {s.excerpt && <p style={{ color: 'var(--text-secondary)' }}>“{s.excerpt}”</p>}
                  {s.evidence_id && (
                    <button
                      type="button"
                      onClick={() => onOpenEvidence(s.evidence_id, s.location, s.record_id)}
                      className="inline-flex items-center gap-1 text-[11px] font-medium cursor-pointer hover:underline"
                      style={{ color: 'var(--accent-primary)' }}
                    >
                      <Eye className="w-3 h-3" />
                      Open source evidence
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="px-4 py-3 border-t flex gap-2" style={{ borderColor: 'var(--divider-subtle)' }}>
          <button
            type="button"
            onClick={() => onNavigateRoute(edge.data?.gap_id ? '/gaps' : '/verification')}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium tm-btn-glass cursor-pointer"
          >
            <ExternalLink className="w-3.5 h-3.5" />
            {edge.data?.gap_id ? 'Inspect in Gap Analysis' : 'Review in ECVE'}
          </button>
        </div>
      </div>
    );
  };

  return (
    <>
      {/* Mobile / Tablet backdrop scrim */}
      <div
        className="lg:hidden fixed inset-0 z-40"
        style={{ backgroundColor: 'var(--scrim-bg)' }}
        onClick={onClose}
        aria-hidden="true"
      />

      {/* Responsive Contextual Glass Panel: 42% Side Panel on Desktop, Bottom Sheet on Mobile */}
      <aside
        aria-label="Graph selection detail panel"
        onClick={(e) => e.stopPropagation()}
        className="fixed inset-x-0 bottom-0 z-50 max-h-[78vh] rounded-t-2xl border-t overflow-hidden flex flex-col safe-pb glass-readable lg:static lg:inset-auto lg:z-auto lg:w-[42%] lg:max-w-[460px] lg:min-w-[300px] lg:max-h-none lg:h-full lg:rounded-none lg:border-t-0 lg:border-l shrink-0"
        style={{
          borderColor: 'var(--glass-readable-border)',
        }}
      >
        <div className="lg:hidden w-10 h-1 rounded-full mx-auto my-2 shrink-0" style={{ backgroundColor: 'var(--border-strong)' }} />
        <div className="flex-1 overflow-hidden flex flex-col">
          {selectedNode ? renderNodePanel(selectedNode) : selectedEdge ? renderEdgePanel(selectedEdge) : null}
        </div>
      </aside>
    </>
  );
};
