import React, { useCallback, useEffect, useMemo, useState } from 'react';
import dagre from '@dagrejs/dagre';
import {
  ReactFlow,
  Background,
  Controls,
  MiniMap,
  MarkerType,
  useReactFlow,
  ReactFlowProvider,
  type Node,
  type Edge,
} from '@xyflow/react';
import {
  Network,
  RotateCcw,
  Maximize2,
  Download,
  Layers,
  GitFork,
  Search,
  Filter,
} from 'lucide-react';
import type { GraphClusterInfo, GraphEdgeData, GraphNodeData } from '../types/api';

interface EvidenceGraphCanvasProps {
  investigationId: string;
  rawNodes: GraphNodeData[];
  rawEdges: GraphEdgeData[];
  clusters?: GraphClusterInfo[];
  syntheticNotice?: string;
  loading?: boolean;
  selectedNodeId?: string | null;
  selectedEdgeId?: string | null;
  onSelectNode: (node: GraphNodeData | null) => void;
  onSelectEdge: (edge: GraphEdgeData | null) => void;
}

const NODE_COLORS: Record<string, { bg: string; border: string; text: string; badge: string }> = {
  'Evidence file': {
    bg: 'var(--bg-elevated)',
    border: 'var(--accent-primary)',
    text: 'var(--text-primary)',
    badge: '#B77966',
  },
  Person: {
    bg: 'var(--status-verified-bg)',
    border: 'var(--status-verified)',
    text: 'var(--text-primary)',
    badge: '#6B9F82',
  },
  Email: {
    bg: 'var(--status-info-bg)',
    border: 'var(--status-info)',
    text: 'var(--text-primary)',
    badge: '#7C96B2',
  },
  Account: {
    bg: 'var(--bg-surface)',
    border: 'var(--border-strong)',
    text: 'var(--text-primary)',
    badge: '#C0B3BA',
  },
  Transaction: {
    bg: 'var(--status-warning-bg)',
    border: 'var(--status-warning)',
    text: 'var(--text-primary)',
    badge: '#D0A46F',
  },
  'IP address': {
    bg: 'var(--bg-elevated)',
    border: 'var(--border-strong)',
    text: 'var(--text-secondary)',
    badge: '#A3949D',
  },
  Event: {
    bg: 'var(--status-info-bg)',
    border: 'var(--accent-secondary)',
    text: 'var(--text-primary)',
    badge: '#D0A46F',
  },
  'Missing evidence': {
    bg: 'var(--status-danger-bg)',
    border: 'var(--status-danger)',
    text: 'var(--text-primary)',
    badge: '#C9686D',
  },
  Cluster: {
    bg: 'var(--bg-surface)',
    border: 'var(--accent-secondary)',
    text: 'var(--text-primary)',
    badge: '#D0A46F',
  },
};

function computeDagreLayout(
  nodesToLayout: GraphNodeData[],
  edgesToLayout: GraphEdgeData[],
  rankdir: 'LR' | 'TB',
  focusedHighlightIds: Set<string> | null,
  selectedNodeId: string | null | undefined,
  clusterSummaryNodes: Set<string>
): Node[] {
  const g = new dagre.graphlib.Graph();
  g.setDefaultEdgeLabel(() => ({}));
  g.setGraph({
    rankdir,
    nodesep: 48,
    ranksep: 105,
    edgesep: 28,
    marginx: 32,
    marginy: 32,
  });

  nodesToLayout.forEach((n) => {
    const isFileOrGap = n.category === 'Evidence file' || n.category === 'Missing evidence' || clusterSummaryNodes.has(n.id);
    g.setNode(n.id, { width: isFileOrGap ? 232 : 202, height: 62 });
  });

  edgesToLayout.forEach((e) => {
    if (g.hasNode(e.source) && g.hasNode(e.target)) {
      g.setEdge(e.source, e.target);
    }
  });

  dagre.layout(g);

  return nodesToLayout.map((n) => {
    const pos = g.node(n.id) || { x: 100, y: 100 };
    const isCluster = clusterSummaryNodes.has(n.id);
    const isPlaceholder = n.category === 'Missing evidence' || Boolean(n.data?.is_placeholder);
    const cfg = NODE_COLORS[isCluster ? 'Cluster' : n.category] || {
      bg: 'var(--bg-surface)',
      border: 'var(--border-strong)',
      text: 'var(--text-primary)',
      badge: '#B77966',
    };
    const isDimmed =
      focusedHighlightIds !== null && focusedHighlightIds.size > 0 && !focusedHighlightIds.has(n.id);
    const isSelected = selectedNodeId === n.id;

    return {
      id: n.id,
      position: { x: pos.x - 105, y: pos.y - 31 },
      data: {
        label: isPlaceholder
          ? `[GAP] ${n.label}`
          : isCluster
            ? `[CLUSTER] ${n.label}`
            : `${n.category}: ${n.label}`,
        rawNode: n,
      },
      style: {
        background: cfg.bg,
        border: `${isSelected ? '2.5px' : '1.5px'} ${isPlaceholder || isCluster ? 'dashed' : 'solid'} ${
          isSelected ? 'var(--accent-secondary)' : cfg.border
        }`,
        color: cfg.text,
        borderRadius: isCluster ? '14px' : '8px',
        padding: '8px 10px',
        fontSize: '11px',
        fontWeight: 600,
        width: n.category === 'Evidence file' || isPlaceholder || isCluster ? 232 : 202,
        opacity: isDimmed ? 0.25 : 1,
        boxShadow: isSelected ? '0 0 0 3px rgba(208, 164, 111, 0.30)' : 'var(--shadow-sm)',
        transition: 'opacity 150ms ease, box-shadow 150ms ease',
      },
    };
  });
}

const InnerGraphCanvas: React.FC<EvidenceGraphCanvasProps> = ({
  investigationId,
  rawNodes,
  rawEdges,
  syntheticNotice,
  loading,
  selectedNodeId,
  selectedEdgeId,
  onSelectNode,
  onSelectEdge,
}) => {
  const { fitView } = useReactFlow();

  const [viewMode, setViewMode] = useState<'focused' | 'clustered' | 'full'>('focused');
  const [rankdir, setRankdir] = useState<'LR' | 'TB'>('LR');
  const [graphSearch, setGraphSearch] = useState('');
  const [hiddenCategories, setHiddenCategories] = useState<Record<string, boolean>>({});
  const [relTypeFilter, setRelTypeFilter] = useState('');
  const [sourceFilter, setSourceFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [minConfidence, setMinConfidence] = useState(0);
  const [collapsedClusters, setCollapsedClusters] = useState<Record<string, boolean>>({
    'IP address': true,
    Event: true,
  });
  const [expandedNeighbors, setExpandedNeighbors] = useState<Set<string>>(new Set());

  const categories = useMemo(() => {
    const s = new Set<string>();
    rawNodes.forEach((n) => s.add(n.category));
    return Array.from(s);
  }, [rawNodes]);

  const relationshipTypes = useMemo(() => {
    const s = new Set<string>();
    rawEdges.forEach((e) => s.add(e.category));
    return Array.from(s);
  }, [rawEdges]);

  const sourceFiles = useMemo(() => {
    const s = new Set<string>();
    rawNodes.forEach((n) => {
      if (n.category === 'Evidence file') s.add(n.label);
    });
    return Array.from(s);
  }, [rawNodes]);

  // Step 1: Apply semantic/attribute filters to real edges & nodes
  const filteredNodesAndEdges = useMemo(() => {
    const nodeAllowed = new Set<string>();
    rawNodes.forEach((n) => {
      if (hiddenCategories[n.category]) return;
      if (sourceFilter) {
        const files = (n.data?.source_files as string[] | undefined) || [];
        const singleFile = String(n.data?.source_filename || '');
        const isTargetFile = n.category === 'Evidence file' && n.label === sourceFilter;
        const isGap = n.category === 'Missing evidence';
        if (!isTargetFile && !files.includes(sourceFilter) && singleFile !== sourceFilter && !isGap) {
          return;
        }
      }
      if (statusFilter) {
        const st = String(n.data?.verification_status || n.data?.resolution_status || '').toUpperCase();
        if (st !== statusFilter && n.category !== 'Evidence file') return;
      }
      nodeAllowed.add(n.id);
    });

    const filteredEdges = rawEdges.filter((e) => {
      if (!nodeAllowed.has(e.source) || !nodeAllowed.has(e.target)) return false;
      if (relTypeFilter && e.category !== relTypeFilter) return false;
      const sc = e.data?.similarity_score;
      if (minConfidence > 0 && typeof sc === 'number' && sc < minConfidence) return false;
      if (statusFilter && String(e.data?.review_status || '').toUpperCase() !== statusFilter) return false;
      return true;
    });

    // Progressive / Clustered view simplification
    let workingNodes = rawNodes.filter((n) => nodeAllowed.has(n.id));
    let workingEdges = filteredEdges;
    const clusterNodeIds = new Set<string>();

    if (viewMode === 'focused') {
      const coreIds = new Set(
        workingNodes
          .filter(
            (n) =>
              n.data?.is_core ||
              n.category === 'Evidence file' ||
              n.category === 'Missing evidence' ||
              expandedNeighbors.has(n.id) ||
              selectedNodeId === n.id
          )
          .map((n) => n.id)
      );
      // Include immediate neighbors of expanded or selected nodes
      filteredEdges.forEach((e) => {
        if (expandedNeighbors.has(e.source) || selectedNodeId === e.source) coreIds.add(e.target);
        if (expandedNeighbors.has(e.target) || selectedNodeId === e.target) coreIds.add(e.source);
      });
      workingNodes = workingNodes.filter((n) => coreIds.has(n.id));
      workingEdges = filteredEdges.filter((e) => coreIds.has(e.source) && coreIds.has(e.target));
    } else if (viewMode === 'clustered') {
      const collapsedNodeMap = new Map<string, string>();
      const clusterAggNodes: GraphNodeData[] = [];
      const countsByCat: Record<string, GraphNodeData[]> = {};

      workingNodes.forEach((n) => {
        if (n.category !== 'Evidence file' && n.category !== 'Missing evidence' && collapsedClusters[n.category]) {
          countsByCat[n.category] = countsByCat[n.category] || [];
          countsByCat[n.category].push(n);
          collapsedNodeMap.set(n.id, `cluster-node:${n.category}`);
        }
      });

      Object.entries(countsByCat).forEach(([cat, items]) => {
        const cid = `cluster-node:${cat}`;
        clusterNodeIds.add(cid);
        clusterAggNodes.push({
          id: cid,
          category: cat,
          label: `${cat} Cluster (${items.length})`,
          data: {
            cluster_category: cat,
            cluster_count: items.length,
            member_labels: items.slice(0, 10).map((i) => i.label),
          },
        });
      });

      const uncollapsedNodes = workingNodes.filter((n) => !collapsedNodeMap.has(n.id));
      workingNodes = [...uncollapsedNodes, ...clusterAggNodes];

      const remappedSeen = new Set<string>();
      const remappedEdges: GraphEdgeData[] = [];
      filteredEdges.forEach((e) => {
        const src = collapsedNodeMap.get(e.source) || e.source;
        const tgt = collapsedNodeMap.get(e.target) || e.target;
        if (src === tgt) return;
        const sig = `${src}::${tgt}::${e.category}`;
        if (remappedSeen.has(sig)) return;
        remappedSeen.add(sig);
        remappedEdges.push({
          ...e,
          id: `c-${sig}`,
          source: src,
          target: tgt,
        });
      });
      workingEdges = remappedEdges;
    }

    return { workingNodes, workingEdges, clusterNodeIds };
  }, [
    rawNodes,
    rawEdges,
    hiddenCategories,
    sourceFilter,
    statusFilter,
    relTypeFilter,
    minConfidence,
    viewMode,
    collapsedClusters,
    expandedNeighbors,
    selectedNodeId,
  ]);

  // Search highlight & focus dimming
  const focusedHighlightIds = useMemo(() => {
    const q = graphSearch.trim().toLowerCase();
    if (!q) return null;
    const matched = new Set<string>();
    filteredNodesAndEdges.workingNodes.forEach((n) => {
      if (n.label.toLowerCase().includes(q) || n.category.toLowerCase().includes(q)) {
        matched.add(n.id);
      }
    });
    filteredNodesAndEdges.workingEdges.forEach((e) => {
      if (matched.has(e.source)) matched.add(e.target);
      if (matched.has(e.target)) matched.add(e.source);
    });
    return matched;
  }, [graphSearch, filteredNodesAndEdges]);

  const flowNodes = useMemo(
    () =>
      computeDagreLayout(
        filteredNodesAndEdges.workingNodes,
        filteredNodesAndEdges.workingEdges,
        rankdir,
        focusedHighlightIds,
        selectedNodeId,
        filteredNodesAndEdges.clusterNodeIds
      ),
    [filteredNodesAndEdges, rankdir, focusedHighlightIds, selectedNodeId]
  );

  const flowEdges: Edge[] = useMemo(
    () =>
      filteredNodesAndEdges.workingEdges.map((e) => {
        const isSelected = selectedEdgeId === e.id;
        const isGapEdge = e.category === 'Expected evidence' || Boolean(e.data?.is_placeholder_edge);
        const isCandidate = e.category === 'Candidate match';
        const isHighPriority = isSelected || e.data?.priority === 'high' || isGapEdge || isCandidate;
        const isDimmed =
          focusedHighlightIds !== null &&
          focusedHighlightIds.size > 0 &&
          !(focusedHighlightIds.has(e.source) && focusedHighlightIds.has(e.target));

        const stroke = isGapEdge
          ? '#C9686D'
          : isCandidate
            ? '#D0A46F'
            : e.category === 'Semantically related'
              ? '#B77966'
              : e.category === 'Associated with'
                ? '#7C96B2'
                : e.category === 'Extracted from'
                  ? '#D0A46F'
                  : '#A3949D';

        return {
          id: e.id,
          source: e.source,
          target: e.target,
          type: 'smoothstep',
          label: isHighPriority ? e.label : undefined,
          animated: isCandidate || (e.category === 'Semantically related' && isSelected),
          markerEnd: e.data?.directional ? { type: MarkerType.ArrowClosed, width: 14, height: 14, color: stroke } : undefined,
          style: {
            stroke,
            strokeWidth: isSelected ? 2.8 : isHighPriority ? 1.9 : 1.1,
            strokeDasharray: isGapEdge || isCandidate ? '5 4' : undefined,
            opacity: isDimmed ? 0.16 : 0.9,
          },
          labelStyle: { fontSize: 10, fill: 'var(--text-secondary)', fontWeight: 600 },
          data: { rawEdge: e },
        };
      }),
    [filteredNodesAndEdges.workingEdges, selectedEdgeId, focusedHighlightIds]
  );

  useEffect(() => {
    const t = setTimeout(() => {
      fitView({ padding: 0.18, duration: 250 });
    }, 60);
    return () => clearTimeout(t);
  }, [rankdir, viewMode, fitView, investigationId]);

  const handleNodeClick = useCallback(
    (_: React.MouseEvent, node: Node) => {
      const raw = node.data?.rawNode as GraphNodeData | undefined;
      if (!raw) return;
      if (raw.id.startsWith('cluster-node:')) {
        const cat = String(raw.data?.cluster_category || raw.category);
        setCollapsedClusters((prev) => ({ ...prev, [cat]: false }));
        return;
      }
      onSelectEdge(null);
      onSelectNode(raw);
    },
    [onSelectEdge, onSelectNode]
  );

  const handleEdgeClick = useCallback(
    (_: React.MouseEvent, edge: Edge) => {
      const raw = edge.data?.rawEdge as GraphEdgeData | undefined;
      if (raw) {
        onSelectNode(null);
        onSelectEdge(raw);
      }
    },
    [onSelectEdge, onSelectNode]
  );

  const handleExpandSelectedNeighbors = () => {
    if (!selectedNodeId) return;
    setExpandedNeighbors((prev) => {
      const next = new Set(prev);
      next.add(selectedNodeId);
      return next;
    });
  };

  const resetFilters = () => {
    setHiddenCategories({});
    setRelTypeFilter('');
    setSourceFilter('');
    setStatusFilter('');
    setMinConfidence(0);
    setGraphSearch('');
    setExpandedNeighbors(new Set());
    setViewMode('focused');
  };

  const exportGraphJson = () => {
    const payload = {
      investigation_id: investigationId,
      view_mode: viewMode,
      exported_at: new Date().toISOString(),
      disclaimer:
        syntheticNotice ||
        'Investigative visualization export; algorithmic links and gap placeholders require human verification.',
      legend: {
        solid_node: 'Extracted evidence file, entity, or timeline event',
        dashed_red_node: 'Missing evidence / evidence gap placeholder',
        dashed_edge: 'Proposed candidate match or expected missing evidence link',
      },
      nodes: filteredNodesAndEdges.workingNodes,
      edges: filteredNodesAndEdges.workingEdges,
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `TraceMind_Graph_${investigationId}_${viewMode}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="rounded-lg overflow-hidden flex flex-col tm-surface">
      {/* Top Toolbar */}
      <div
        className="px-4 py-3 border-b space-y-2.5"
        style={{ backgroundColor: 'var(--bg-elevated)', borderColor: 'var(--border-subtle)' }}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-sm font-semibold">
            <Network className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
            Evidence Relationship Graph
            <span className="text-[11px] font-normal px-2 py-0.5 rounded tm-surface" style={{ color: 'var(--text-secondary)' }}>
              {flowNodes.length} nodes / {flowEdges.length} edges
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {(['focused', 'clustered', 'full'] as const).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setViewMode(m)}
                className="px-2.5 py-1 rounded text-[11px] font-medium cursor-pointer"
                style={
                  viewMode === m
                    ? { backgroundColor: 'var(--accent-primary)', color: 'var(--accent-primary-contrast)' }
                    : { backgroundColor: 'var(--bg-surface)', color: 'var(--text-secondary)', border: '1px solid var(--border-subtle)' }
                }
              >
                {m === 'focused' ? 'Focused Core' : m === 'clustered' ? 'Clustered' : 'All Nodes'}
              </button>
            ))}

            <button
              type="button"
              onClick={() => setRankdir((d) => (d === 'LR' ? 'TB' : 'LR'))}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded text-[11px] tm-surface cursor-pointer"
              title="Toggle hierarchical orientation"
            >
              <GitFork className="w-3 h-3" />
              {rankdir === 'LR' ? 'Left→Right' : 'Top→Bottom'}
            </button>

            {selectedNodeId && viewMode === 'focused' && (
              <button
                type="button"
                onClick={handleExpandSelectedNeighbors}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded text-[11px] font-medium cursor-pointer"
                style={{ backgroundColor: 'var(--accent-secondary)', color: 'var(--accent-secondary-contrast)' }}
              >
                <Layers className="w-3 h-3" />
                Expand Neighbours
              </button>
            )}

            <button
              type="button"
              onClick={() => fitView({ padding: 0.16, duration: 250 })}
              className="inline-flex items-center gap-1 px-2 py-1 rounded text-[11px] tm-surface cursor-pointer"
              title="Fit graph to view"
            >
              <Maximize2 className="w-3 h-3" />
            </button>
            <button
              type="button"
              onClick={resetFilters}
              className="inline-flex items-center gap-1 px-2 py-1 rounded text-[11px] tm-surface cursor-pointer"
              title="Reset filters & layout"
            >
              <RotateCcw className="w-3 h-3" />
            </button>
            <button
              type="button"
              onClick={exportGraphJson}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded text-[11px] tm-surface cursor-pointer"
              title="Export visible graph JSON with legend & disclaimer"
            >
              <Download className="w-3 h-3" />
              Export JSON
            </button>
          </div>
        </div>

        {/* Filter Row */}
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="relative min-w-[170px] flex-1 max-w-[240px]">
            <Search className="w-3.5 h-3.5 absolute left-2.5 top-2" style={{ color: 'var(--text-muted)' }} />
            <input
              type="text"
              value={graphSearch}
              onChange={(e) => setGraphSearch(e.target.value)}
              placeholder="Highlight node in graph..."
              className="w-full pl-8 pr-2 py-1 text-xs rounded tm-input"
            />
          </div>

          <select
            value={relTypeFilter}
            onChange={(e) => setRelTypeFilter(e.target.value)}
            className="px-2 py-1 text-xs rounded tm-input"
            aria-label="Filter by relationship type"
          >
            <option value="">All Relationships</option>
            {relationshipTypes.map((rt) => (
              <option key={rt} value={rt}>{rt}</option>
            ))}
          </select>

          <select
            value={sourceFilter}
            onChange={(e) => setSourceFilter(e.target.value)}
            className="px-2 py-1 text-xs rounded tm-input max-w-[180px]"
            aria-label="Filter by evidence source"
          >
            <option value="">All Sources</option>
            {sourceFiles.map((sf) => (
              <option key={sf} value={sf}>{sf}</option>
            ))}
          </select>

          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="px-2 py-1 text-xs rounded tm-input"
            aria-label="Filter by verification status"
          >
            <option value="">All Statuses</option>
            <option value="PENDING">Pending</option>
            <option value="ACCEPTED">Accepted</option>
            <option value="CONFIRMED">Confirmed</option>
            <option value="NEW">New Gap</option>
          </select>

          <label className="inline-flex items-center gap-1.5 text-[11px]" style={{ color: 'var(--text-secondary)' }}>
            <Filter className="w-3 h-3" />
            Min Conf: {minConfidence.toFixed(2)}
            <input
              type="range"
              min={0}
              max={0.9}
              step={0.05}
              value={minConfidence}
              onChange={(e) => setMinConfidence(parseFloat(e.target.value))}
              className="w-16"
            />
          </label>
        </div>

        {/* Category Pills + Cluster Collapse Controls */}
        <div className="flex flex-wrap gap-1.5 items-center">
          {categories.map((cat) => {
            const hidden = Boolean(hiddenCategories[cat]);
            const isClusterCollapsed = viewMode === 'clustered' && collapsedClusters[cat];
            return (
              <div key={cat} className="inline-flex items-center rounded tm-surface overflow-hidden">
                <button
                  type="button"
                  onClick={() => setHiddenCategories((prev) => ({ ...prev, [cat]: !prev[cat] }))}
                  className={`px-2 py-0.5 text-[11px] font-medium cursor-pointer transition-opacity ${
                    hidden ? 'opacity-35 line-through' : ''
                  }`}
                >
                  {cat}
                </button>
                {viewMode === 'clustered' && cat !== 'Evidence file' && cat !== 'Missing evidence' && (
                  <button
                    type="button"
                    onClick={() => setCollapsedClusters((prev) => ({ ...prev, [cat]: !prev[cat] }))}
                    className="px-1.5 py-0.5 text-[10px] border-l cursor-pointer"
                    style={{ borderColor: 'var(--border-subtle)', color: 'var(--accent-secondary)' }}
                    title={isClusterCollapsed ? `Expand ${cat} cluster` : `Collapse ${cat} cluster`}
                  >
                    {isClusterCollapsed ? '+Expand' : '−Group'}
                  </button>
                )}
              </div>
            );
          })}
        </div>
      </div>

      {/* Canvas */}
      <div className="h-[360px] sm:h-[440px] lg:h-[520px] w-full touch-pan-y" style={{ backgroundColor: 'var(--bg-secondary)' }}>
        {loading ? (
          <div className="h-full flex items-center justify-center text-sm" style={{ color: 'var(--text-secondary)' }}>
            Computing hierarchical forensic graph...
          </div>
        ) : flowNodes.length === 0 ? (
          <div className="h-full flex items-center justify-center text-sm px-6 text-center" style={{ color: 'var(--text-muted)' }}>
            No graph nodes match the active filters. Click Reset Filters or Run AI Analysis.
          </div>
        ) : (
          <ReactFlow
            nodes={flowNodes}
            edges={flowEdges}
            onNodeClick={handleNodeClick}
            onEdgeClick={handleEdgeClick}
            panOnDrag
            zoomOnPinch
            fitView
            minZoom={0.2}
            maxZoom={2}
            attributionPosition="bottom-left"
          >
            <Background gap={18} size={1} color="var(--grid-line)" />
            <Controls />
            <MiniMap zoomable pannable className="hidden sm:block" />
          </ReactFlow>
        )}
      </div>

      {/* Compact Legend & Synthetic Disclaimer */}
      <div
        className="px-4 py-2 border-t flex flex-wrap items-center justify-between gap-2 text-[11px]"
        style={{ backgroundColor: 'var(--bg-elevated)', borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}
      >
        <div className="flex flex-wrap items-center gap-3">
          <span>Solid Node: Observed Evidence / Entity</span>
          <span style={{ color: 'var(--status-danger)' }}>Dashed Red Node: Missing Evidence Gap Placeholder</span>
          <span style={{ color: 'var(--accent-secondary)' }}>Dashed Copper Edge: Unconfirmed Entity Candidate</span>
        </div>
        <span>{syntheticNotice || 'Investigative visualization — requires human verification.'}</span>
      </div>
    </div>
  );
};

export const EvidenceGraphCanvas: React.FC<EvidenceGraphCanvasProps> = (props) => (
  <ReactFlowProvider>
    <InnerGraphCanvas {...props} />
  </ReactFlowProvider>
);
