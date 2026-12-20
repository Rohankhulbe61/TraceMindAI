import { AttackChain } from './graph/AttackChain';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import dagre from '@dagrejs/dagre';
import {
  ReactFlow,
  Background,
  Controls,
  MiniMap,
  MarkerType,
  Position,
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
  User,
  Mail,
  MessageSquare,
  FileText,
  Server,
  Laptop,
  Clock,
  ShieldAlert,
  Building2,
  ZoomIn,
  ZoomOut,
  Eye,
  EyeOff,
  X,
} from 'lucide-react';
import { useWorkspace } from '../context/WorkspaceContext';
import type { GraphClusterInfo, GraphEdgeData, GraphNodeData } from '../types/api';
import { GraphNodePreview } from './graph/GraphNodePreview';
import { GraphRelationshipTooltip } from './graph/GraphRelationshipTooltip';
import { GraphNodeDetailPanel, type ConnectedRelationship } from './graph/GraphNodeDetailPanel';

interface EvidenceGraphCanvasProps {
  investigationId: string;
  rawNodes: GraphNodeData[];
  entityCounts?: Record<string, number>;
  rawEdges: GraphEdgeData[];
  clusters?: GraphClusterInfo[];
  syntheticNotice?: string;
  loading?: boolean;
  compact?: boolean;
  selectedNodeId?: string | null;
  selectedEdgeId?: string | null;
  onSelectNode?: (node: GraphNodeData | null) => void;
  onSelectEdge?: (edge: GraphEdgeData | null) => void;
  onExpand?: () => void;
}

/* Theme-aware Frosted Node Tokens (Red reserved strictly for Missing Evidence gaps) */
const NODE_COLORS: Record<string, { bg: string; border: string; text: string }> = {
  'Evidence file': {
    bg: 'var(--graph-node-hub-bg)',
    border: 'var(--accent-primary-border)',
    text: 'var(--text-primary)',
  },
  Person: {
    bg: 'var(--graph-node-bg)',
    border: 'var(--border-strong)',
    text: 'var(--text-primary)',
  },
  Email: {
    bg: 'var(--graph-node-bg)',
    border: 'var(--border-subtle)',
    text: 'var(--text-primary)',
  },
  Account: {
    bg: 'var(--graph-node-bg)',
    border: 'var(--border-subtle)',
    text: 'var(--text-primary)',
  },
  Transaction: {
    bg: 'var(--graph-node-hub-bg)',
    border: 'var(--accent-primary-border)',
    text: 'var(--text-primary)',
  },
  'IP address': {
    bg: 'var(--graph-node-bg)',
    border: 'var(--border-subtle)',
    text: 'var(--text-secondary)',
  },
  Event: {
    bg: 'var(--graph-node-bg)',
    border: 'var(--accent-primary-border)',
    text: 'var(--text-primary)',
  },
  'Missing evidence': {
    bg: 'var(--graph-node-gap-bg)',
    border: 'var(--status-critical-border)',
    text: 'var(--text-primary)',
  },
  Cluster: {
    bg: 'var(--graph-node-hub-bg)',
    border: 'var(--accent-primary-border)',
    text: 'var(--text-primary)',
  },
};

function pickRadialIcon(n: GraphNodeData) {
  const lbl = n.label.toLowerCase();
  if (n.category === 'Missing evidence') return ShieldAlert;
  if (n.category === 'Person') return User;
  if (n.category === 'Email' || lbl.endsWith('.eml') || lbl.includes('email')) return Mail;
  if (lbl.includes('chat') || lbl.includes('msg')) return MessageSquare;
  if (n.category === 'IP address' || lbl.includes('server')) return Server;
  if (lbl.includes('auth') || lbl.includes('login')) return Laptop;
  if (n.category === 'Event') return Clock;
  if (n.category === 'Account' || n.category === 'Transaction') return Building2;
  return FileText;
}

function computeShortestBfsPath(
  edges: GraphEdgeData[],
  startId: string,
  targetId: string
): string[] {
  if (!startId || !targetId || startId === targetId) return [];
  const adj = new Map<string, string[]>();
  edges.forEach((e) => {
    if (!adj.has(e.source)) adj.set(e.source, []);
    if (!adj.has(e.target)) adj.set(e.target, []);
    adj.get(e.source)!.push(e.target);
    adj.get(e.target)!.push(e.source);
  });
  const visited = new Set<string>([startId]);
  const parent = new Map<string, string>();
  const queue: string[] = [startId];
  while (queue.length > 0) {
    const cur = queue.shift()!;
    if (cur === targetId) {
      const path: string[] = [];
      let trace: string | undefined = targetId;
      while (trace) {
        path.unshift(trace);
        trace = parent.get(trace);
      }
      return path;
    }
    for (const nxt of adj.get(cur) || []) {
      if (!visited.has(nxt)) {
        visited.add(nxt);
        parent.set(nxt, cur);
        queue.push(nxt);
      }
    }
  }
  return [];
}

function computeDagrePositions(
  nodesToLayout: GraphNodeData[],
  edgesToLayout: GraphEdgeData[],
  rankdir: 'LR' | 'TB',
  clusterSummaryNodes: Set<string>
): Array<{ id: string; raw: GraphNodeData; x: number; y: number; width: number; isCluster: boolean; isPlaceholder: boolean }> {
  const chain = nodesToLayout.some(n => n.data?.attack_chain);
  const g = new dagre.graphlib.Graph();
  g.setDefaultEdgeLabel(() => ({}));
  g.setGraph({
    rankdir,
    nodesep: chain ? 18 : 48,
    ranksep: chain ? 68 : 105,
    edgesep: chain ? 12 : 28,
    marginx: 32,
    marginy: 32,
  });

  nodesToLayout.forEach((n) => {
    const isWide = n.category === 'Evidence file' || n.category === 'Missing evidence' || clusterSummaryNodes.has(n.id);
    g.setNode(n.id, { width: isWide ? 232 : 202, height: chain ? 48 : 62 });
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
    const width = n.category === 'Evidence file' || isPlaceholder || isCluster ? 232 : 202;
    return {
      id: n.id,
      raw: n,
      x: pos.x - width / 2,
      y: pos.y - 31,
      width,
      isCluster,
      isPlaceholder,
    };
  });
}

function computeRadialPositions(
  rawNodes: GraphNodeData[],
  rawEdges: GraphEdgeData[]
): {
  centerId: string | null;
  satellites: Array<{ raw: GraphNodeData; x: number; y: number; size: number; isHub: boolean }>;
  edges: GraphEdgeData[];
} {
  if (rawNodes.length === 0) return { centerId: null, satellites: [], edges: [] };

  const deg: Record<string, number> = {};
  rawEdges.forEach((e) => {
    deg[e.source] = (deg[e.source] || 0) + 1;
    deg[e.target] = (deg[e.target] || 0) + 1;
  });

  const sorted = [...rawNodes].sort((a, b) => {
    const scoreA = (deg[a.id] || 0) + (a.category === 'Person' ? 6 : a.category === 'Transaction' ? 4 : 0);
    const scoreB = (deg[b.id] || 0) + (b.category === 'Person' ? 6 : b.category === 'Transaction' ? 4 : 0);
    return scoreB - scoreA;
  });

  const centerRaw = sorted[0];
  const neighborIds = new Set<string>();
  rawEdges.forEach((e) => {
    if (e.source === centerRaw.id) neighborIds.add(e.target);
    if (e.target === centerRaw.id) neighborIds.add(e.source);
  });

  const directNeighbors = sorted.filter((n) => n.id !== centerRaw.id && neighborIds.has(n.id));
  const otherCore = sorted.filter((n) => n.id !== centerRaw.id && !neighborIds.has(n.id));
  const ringPool = [...directNeighbors, ...otherCore];

  const satellites: GraphNodeData[] = [];
  const usedCats = new Set<string>();
  for (const n of ringPool) {
    if (satellites.length >= 6) break;
    if (!usedCats.has(n.category) || satellites.length >= 4) {
      satellites.push(n);
      usedCats.add(n.category);
    }
  }
  for (const n of ringPool) {
    if (satellites.length >= 6) break;
    if (!satellites.some((s) => s.id === n.id)) satellites.push(n);
  }

  const cx = 220;
  const cy = 122;
  const rx = 136;
  const ry = 86;
  const totalRing = Math.max(1, satellites.length);

  const items: Array<{ raw: GraphNodeData; x: number; y: number; size: number; isHub: boolean }> = [
    { raw: centerRaw, x: cx - 32, y: cy - 32, size: 64, isHub: true },
  ];

  const radialEdges: GraphEdgeData[] = [];
  const satIds = new Set(satellites.map((s) => s.id));
  satellites.forEach((sat, idx) => {
    const angle = (-Math.PI / 2) + (idx * 2 * Math.PI) / totalRing + 0.35;
    items.push({
      raw: sat,
      x: cx + rx * Math.cos(angle) - 22,
      y: cy + ry * Math.sin(angle) - 22,
      size: 44,
      isHub: false,
    });
    const realEdge = rawEdges.find(
      (e) =>
        (e.source === centerRaw.id && e.target === sat.id) ||
        (e.target === centerRaw.id && e.source === sat.id)
    );
    radialEdges.push(
      realEdge || {
        id: `radial-${centerRaw.id}-${sat.id}`,
        source: centerRaw.id,
        target: sat.id,
        category: sat.category === 'Missing evidence' ? 'Expected evidence' : 'Associated with',
        label: sat.category === 'Missing evidence' ? 'Expected evidence' : 'Connected entity',
        data: {
          relationship_type: sat.category === 'Missing evidence' ? 'Expected evidence' : 'Connected in case graph',
          is_placeholder_edge: sat.category === 'Missing evidence',
        },
      }
    );
  });

  rawEdges.forEach((e) => {
    if (satIds.has(e.source) && satIds.has(e.target) && radialEdges.length < 12) {
      if (!radialEdges.some((re) => re.id === e.id)) {
        radialEdges.push(e);
      }
    }
  });

  return { centerId: centerRaw.id, satellites: items, edges: radialEdges };
}

const InnerGraphCanvas: React.FC<EvidenceGraphCanvasProps> = ({
  investigationId,
  rawNodes,
  rawEdges,
  entityCounts,
  syntheticNotice,
  loading,
  compact = false,
  selectedNodeId: controlledNodeId,
  selectedEdgeId: controlledEdgeId,
  onSelectNode,
  onSelectEdge,
  onExpand,
}) => {
  const { fitView, zoomIn, zoomOut } = useReactFlow();
  const { openEvidenceViewer } = useWorkspace();
  const navigate = useNavigate();
  const canvasWrapRef = useRef<HTMLDivElement>(null);
  const hoverTimerRef = useRef<number | null>(null);

  const [internalSelectedNode, setInternalSelectedNode] = useState<GraphNodeData | null>(null);
  const [internalSelectedEdge, setInternalSelectedEdge] = useState<GraphEdgeData | null>(null);

  const activeSelectedNode = useMemo(() => {
    if (controlledNodeId !== undefined) {
      return rawNodes.find((n) => n.id === controlledNodeId) || null;
    }
    return internalSelectedNode;
  }, [controlledNodeId, internalSelectedNode, rawNodes]);

  const activeSelectedEdge = useMemo(() => {
    if (controlledEdgeId !== undefined) {
      return rawEdges.find((e) => e.id === controlledEdgeId) || null;
    }
    return internalSelectedEdge;
  }, [controlledEdgeId, internalSelectedEdge, rawEdges]);

  const effectiveSelectedNodeId = activeSelectedNode?.id || null;
  const effectiveSelectedEdgeId = activeSelectedEdge?.id || null;

  const [hoveredNode, setHoveredNode] = useState<GraphNodeData | null>(null);
  const [hoverAnchor, setHoverAnchor] = useState<{ x: number; y: number }>({ x: 160, y: 120 });
  const [hoveredEdge, setHoveredEdge] = useState<GraphEdgeData | null>(null);
  const [edgeHoverAnchor, setEdgeHoverAnchor] = useState<{ x: number; y: number }>({ x: 160, y: 120 });
  const [containerBounds, setContainerBounds] = useState<{ width: number; height: number }>({ width: 560, height: 280 });

  const structured = rawNodes.some(node => node.data?.attack_chain);
  const [mode, setViewMode] = useState<'chain' | 'focused' | 'clustered' | 'full'>('chain');
  const viewMode = mode === 'chain' && !structured ? 'focused' : mode;
  const [rankdir, setRankdir] = useState<'LR' | 'TB'>('LR');
  const [graphSearch, setGraphSearch] = useState('');
  const [showEdges, setShowEdges] = useState(true);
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
  const [pathTargetState, setPathTargetState] = useState<{ ownerKey: string; targetId: string }>({
    ownerKey: '',
    targetId: '',
  });
  const pathKey = `${investigationId}:${effectiveSelectedNodeId || ''}`;
  const pathTargetId = pathTargetState.ownerKey === pathKey ? pathTargetState.targetId : '';
  const setPathTargetId = useCallback(
    (tid: string) => setPathTargetState({ ownerKey: pathKey, targetId: tid }),
    [pathKey]
  );

  const clearSelection = useCallback(() => {
    setInternalSelectedNode(null);
    setInternalSelectedEdge(null);
    setPathTargetState({ ownerKey: '', targetId: '' });
    onSelectEdge?.(null);
    onSelectNode?.(null);
  }, [onSelectEdge, onSelectNode]);

  useEffect(() => {
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setHoveredNode(null);
        setHoveredEdge(null);
        clearSelection();
      }
    };
    window.addEventListener('keydown', onEsc);
    return () => window.removeEventListener('keydown', onEsc);
  }, [clearSelection]);

  const selectNode = useCallback(
    (node: GraphNodeData | null) => {
      setInternalSelectedEdge(null);
      setInternalSelectedNode(node);
      onSelectEdge?.(null);
      onSelectNode?.(node);
    },
    [onSelectEdge, onSelectNode]
  );

  const selectEdge = useCallback(
    (edge: GraphEdgeData | null) => {
      setInternalSelectedNode(null);
      setInternalSelectedEdge(edge);
      onSelectNode?.(null);
      onSelectEdge?.(edge);
    },
    [onSelectEdge, onSelectNode]
  );

  const nodeById = useMemo(() => new Map(rawNodes.map((n) => [n.id, n])), [rawNodes]);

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
        if (st && st !== statusFilter && n.category !== 'Evidence file') return;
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

    let workingNodes = rawNodes.filter((n) => nodeAllowed.has(n.id));
    let workingEdges = filteredEdges;
    const clusterNodeIds = new Set<string>();

    if (!compact || structured) {
      if (viewMode === 'focused' || viewMode === 'chain') {
        const coreIds = new Set(
          workingNodes
            .filter(
              (n) =>
                n.data?.is_core ||
                n.category === 'Evidence file' ||
                n.category === 'Missing evidence' ||
                expandedNeighbors.has(n.id) ||
                effectiveSelectedNodeId === n.id
            )
            .map((n) => n.id)
        );
        filteredEdges.forEach((e) => {
          if (expandedNeighbors.has(e.source) || effectiveSelectedNodeId === e.source) coreIds.add(e.target);
          if (expandedNeighbors.has(e.target) || effectiveSelectedNodeId === e.target) coreIds.add(e.source);
        });
        workingNodes = workingNodes.filter((n) => coreIds.has(n.id));
        workingEdges = filteredEdges.filter((e) => coreIds.has(e.source) && coreIds.has(e.target));
      } else if (viewMode === 'clustered') {
        const collapsedNodeMap = new Map<string, string>();
        const clusterAggNodes: GraphNodeData[] = [];
        const countsByCat: Record<string, GraphNodeData[]> = {};

        workingNodes.forEach((n) => {
          if (n.category !== 'Evidence file' && n.category !== 'Missing evidence' && collapsedClusters[n.category]) {
            const group = String(n.data?.subnet || n.category);
            (countsByCat[group] ??= []).push(n);
            collapsedNodeMap.set(n.id, `cluster-node:${group}`);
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
              cluster_category: items[0].category,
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
    }

    return { workingNodes, workingEdges, clusterNodeIds };
  }, [
    compact,
    rawNodes,
    rawEdges,
    hiddenCategories,
    sourceFilter,
    statusFilter,
    relTypeFilter,
    minConfidence,
    structured,
    viewMode,
    collapsedClusters,
    expandedNeighbors,
    effectiveSelectedNodeId,
  ]);

  const radialBase = useMemo(
    () => (compact && !structured ? computeRadialPositions(filteredNodesAndEdges.workingNodes, filteredNodesAndEdges.workingEdges) : null),
    [compact, structured, filteredNodesAndEdges]
  );

  const dagreBase = useMemo(
    () =>
      !compact && viewMode !== 'chain'
        ? computeDagrePositions(
            filteredNodesAndEdges.workingNodes,
            filteredNodesAndEdges.workingEdges,
            rankdir,
            filteredNodesAndEdges.clusterNodeIds
          )
        : null,
    [compact, filteredNodesAndEdges, rankdir, viewMode]
  );

  const visibleEdges = useMemo(
    () => (compact && radialBase ? radialBase.edges : filteredNodesAndEdges.workingEdges),
    [compact, radialBase, filteredNodesAndEdges.workingEdges]
  );

  const shortestPathIds = useMemo(() => {
    if (!effectiveSelectedNodeId || !pathTargetId) return [];
    return computeShortestBfsPath(visibleEdges, effectiveSelectedNodeId, pathTargetId);
  }, [visibleEdges, effectiveSelectedNodeId, pathTargetId]);

  const shortestPathEdgeSet = useMemo(() => {
    const s = new Set<string>();
    for (let i = 0; i < shortestPathIds.length - 1; i++) {
      const a = shortestPathIds[i];
      const b = shortestPathIds[i + 1];
      const e = visibleEdges.find((ed) => (ed.source === a && ed.target === b) || (ed.source === b && ed.target === a));
      if (e) s.add(e.id);
    }
    return s;
  }, [shortestPathIds, visibleEdges]);

  const activeNeighborSet = useMemo(() => {
    if (!effectiveSelectedNodeId) return null;
    const set = new Set<string>([effectiveSelectedNodeId]);
    visibleEdges.forEach((e) => {
      if (e.source === effectiveSelectedNodeId) set.add(e.target);
      if (e.target === effectiveSelectedNodeId) set.add(e.source);
    });
    shortestPathIds.forEach((id) => set.add(id));
    return set;
  }, [effectiveSelectedNodeId, shortestPathIds, visibleEdges]);

  const hoverFocusSet = useMemo(() => {
    if (hoveredNode) {
      const set = new Set<string>([hoveredNode.id]);
      visibleEdges.forEach((e) => {
        if (e.source === hoveredNode.id) set.add(e.target);
        if (e.target === hoveredNode.id) set.add(e.source);
      });
      return set;
    }
    if (hoveredEdge) {
      return new Set<string>([hoveredEdge.source, hoveredEdge.target]);
    }
    return null;
  }, [hoveredNode, hoveredEdge, visibleEdges]);

  const focusedHighlightIds = useMemo(() => {
    const q = graphSearch.trim().toLowerCase();
    if (!q) return null;
    const matched = new Set<string>();
    filteredNodesAndEdges.workingNodes.forEach((n) => {
      if (n.label.toLowerCase().includes(q) || n.category.toLowerCase().includes(q)) {
        matched.add(n.id);
      }
    });
    visibleEdges.forEach((e) => {
      if (matched.has(e.source)) matched.add(e.target);
      if (matched.has(e.target)) matched.add(e.source);
    });
    return matched;
  }, [graphSearch, filteredNodesAndEdges.workingNodes, visibleEdges]);

  // Style nodes cleanly without recalculating Dagre/Radial positions on hover or selection
  const flowNodes: Node[] = useMemo(() => {
    const isDimCheck = (id: string) => {
      if (focusedHighlightIds && focusedHighlightIds.size > 0 && !focusedHighlightIds.has(id)) return true;
      if (activeNeighborSet && !activeNeighborSet.has(id)) return true;
      if (hoverFocusSet && !hoverFocusSet.has(id)) return true;
      return false;
    };

    if (compact && radialBase) {
      return radialBase.satellites.map((item) => {
        const n = item.raw;
        const Icon = pickRadialIcon(n);
        const isGap = n.category === 'Missing evidence';
        const isSelected = effectiveSelectedNodeId === n.id;
        const isHovered = hoveredNode?.id === n.id;
        const isPathNode = shortestPathIds.includes(n.id);
        const isDimmed = isDimCheck(n.id);

        return {
          id: n.id,
          position: { x: item.x, y: item.y },
          data: {
            rawNode: n,
            label: (
              <div className="w-full h-full flex items-center justify-center">
                <Icon
                  className={item.isHub ? 'w-6 h-6' : 'w-4 h-4'}
                  style={{
                    color: item.isHub || isSelected || isHovered || isPathNode ? 'var(--accent-primary)' : isGap ? 'var(--status-critical)' : 'var(--graph-node-icon)',
                  }}
                />
              </div>
            ),
          },
          style: {
            width: item.size,
            height: item.size,
            borderRadius: '9999px',
            backgroundColor: item.isHub
              ? 'var(--graph-node-hub-bg)'
              : isGap
                ? 'var(--graph-node-gap-bg)'
                : 'var(--graph-node-bg)',
            backdropFilter: 'blur(16px)',
            border: `${isSelected || isHovered || isPathNode ? '2px' : '1.5px'} ${isGap ? 'dashed' : 'solid'} ${
              isSelected || isHovered || isPathNode
                ? 'var(--accent-primary)'
                : item.isHub
                  ? 'var(--accent-primary-border)'
                  : isGap
                    ? 'var(--status-critical-border)'
                    : 'var(--graph-node-border)'
            }`,
            boxShadow: isSelected
              ? 'var(--graph-node-selected-shadow)'
              : 'var(--graph-node-shadow)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            padding: 0,
            cursor: 'pointer',
            opacity: isDimmed ? 0.36 : 1,
            transition: 'opacity 150ms ease, border-color 150ms ease, box-shadow 150ms ease',
          },
        };
      });
    }

    if (!dagreBase) return [];
    return dagreBase.map((item) => {
      const n = item.raw;
      const cfg = NODE_COLORS[item.isCluster ? 'Cluster' : n.category] || {
        bg: 'var(--graph-node-bg)',
        border: 'var(--graph-node-border)',
        text: 'var(--text-primary)',
      };
      const isSelected = effectiveSelectedNodeId === n.id;
      const isHovered = hoveredNode?.id === n.id;
      const isPathNode = shortestPathIds.includes(n.id);
      const isDimmed = isDimCheck(n.id);

      return {
        id: n.id,
        position: { x: item.x, y: item.y },
        sourcePosition: rankdir === 'LR' ? Position.Right : Position.Bottom,
        targetPosition: rankdir === 'LR' ? Position.Left : Position.Top,
        data: {
          label: item.isPlaceholder
            ? `[GAP] ${n.label}`
            : item.isCluster
              ? `[CLUSTER] ${n.label}`
              : n.data.attack_chain ? n.label : `${n.category}: ${n.label}`,
          rawNode: n,
        },
        style: {
          background: cfg.bg,
          backdropFilter: 'blur(16px)',
          border: `${isSelected || isHovered || isPathNode ? '2px' : '1px'} ${item.isPlaceholder || item.isCluster ? 'dashed' : 'solid'} ${
            isSelected || isHovered || isPathNode ? 'var(--accent-primary)' : cfg.border
          }`,
          color: cfg.text,
          borderRadius: item.isCluster ? '12px' : '10px',
          padding: '8px 10px',
          fontSize: n.data.attack_chain ? '15px' : '11px',
          overflowWrap: 'anywhere',
          fontWeight: 600,
          width: item.width,
          opacity: isDimmed ? 0.34 : 1,
          boxShadow: isSelected
            ? 'var(--graph-node-selected-shadow)'
            : 'var(--graph-node-shadow)',
          transition: 'opacity 150ms ease, box-shadow 150ms ease',
        },
      };
    });
  }, [rankdir, viewMode, compact, radialBase, dagreBase, focusedHighlightIds, activeNeighborSet, hoverFocusSet, effectiveSelectedNodeId, hoveredNode, shortestPathIds]);

  const flowEdges: Edge[] = useMemo(() => {
    if (!showEdges) return [];
    const hoveredEdgeId = hoveredEdge?.id || null;
    const hoveredNodeId = hoveredNode?.id || null;

    return visibleEdges.map((e) => {
      const isSelected = effectiveSelectedEdgeId === e.id;
      const isEdgeHovered = hoveredEdgeId === e.id;
      const isConnectedToHover =
        hoveredNodeId !== null && (e.source === hoveredNodeId || e.target === hoveredNodeId);
      const isPathEdge = shortestPathEdgeSet.has(e.id);
      const isConnectedToSel =
        effectiveSelectedNodeId !== null && (e.source === effectiveSelectedNodeId || e.target === effectiveSelectedNodeId);
      const isGapEdge = e.category === 'Expected evidence' || Boolean(e.data?.is_placeholder_edge);
      const isCandidate = e.category === 'Candidate match';
      const isHighPriority =
        isSelected || isEdgeHovered || isConnectedToHover || isPathEdge || isConnectedToSel || e.data?.priority === 'high' || isGapEdge || isCandidate;

      let dimmed = false;
      if (hoveredEdgeId && !isEdgeHovered) dimmed = true;
      else if (hoveredNodeId && !isConnectedToHover) dimmed = true;
      else if (focusedHighlightIds && focusedHighlightIds.size > 0 && !(focusedHighlightIds.has(e.source) && focusedHighlightIds.has(e.target))) {
        dimmed = true;
      } else if (effectiveSelectedNodeId && !isConnectedToSel && !isPathEdge) {
        dimmed = true;
      }

      const stroke = isGapEdge
        ? 'var(--status-critical)'
        : isEdgeHovered || isConnectedToHover || isSelected || isPathEdge || isConnectedToSel || isCandidate || e.category === 'Semantically related' || e.category === 'Extracted from'
          ? 'var(--accent-primary)'
          : e.category === 'Associated with'
            ? 'var(--graph-edge-assoc)'
            : 'var(--graph-edge-default)';

      return {
        id: e.id,
        source: e.source,
        target: e.target,
        type: compact ? 'straight' : 'smoothstep',
        label: !compact && (isHighPriority || viewMode === 'chain') ? e.label : undefined,
        animated: isPathEdge || isCandidate,
        markerEnd: e.data?.directional ? { type: MarkerType.ArrowClosed, width: 14, height: 14, color: stroke } : undefined,
        style: {
          stroke,
          strokeWidth: isEdgeHovered || isSelected || isPathEdge ? 2.6 : isConnectedToHover || isConnectedToSel ? 2.2 : isHighPriority ? 1.65 : 1.2,
          strokeDasharray: isGapEdge || isCandidate ? '5 4' : undefined,
          opacity: dimmed ? 0.18 : 0.92,
          transition: 'opacity 140ms ease, stroke-width 140ms ease',
        },
        labelStyle: { fontSize: 10, fill: 'var(--text-secondary)', fontWeight: 600 },
        labelBgStyle: { fill: 'var(--graph-label-bg)' },
        data: { rawEdge: e },
      };
    });
  }, [
    showEdges,
    viewMode,
    hoveredEdge,
    hoveredNode,
    visibleEdges,
    effectiveSelectedEdgeId,
    shortestPathEdgeSet,
    effectiveSelectedNodeId,
    focusedHighlightIds,
    compact,
  ]);

  useEffect(() => {
    const t = setTimeout(() => {
      fitView({ padding: structured ? 0.23 : compact ? 0.24 : 0.18, duration: 240 });
    }, 60);
    return () => clearTimeout(t);
  }, [rankdir, viewMode, fitView, investigationId, compact, structured]);

  const getRelativePointerPos = useCallback((evt: React.MouseEvent) => {
    const rect = canvasWrapRef.current?.getBoundingClientRect();
    if (!rect) return { pos: { x: 160, y: 120 }, size: { width: 560, height: 280 } };
    return {
      pos: { x: evt.clientX - rect.left, y: evt.clientY - rect.top },
      size: { width: rect.width || 560, height: rect.height || 280 },
    };
  }, []);

  const handleNodeMouseEnter = useCallback(
    (evt: React.MouseEvent, node: Node) => {
      if (hoverTimerRef.current) {
        window.clearTimeout(hoverTimerRef.current);
        hoverTimerRef.current = null;
      }
      const raw = node.data?.rawNode as GraphNodeData | undefined;
      if (!raw) return;
      const { pos, size } = getRelativePointerPos(evt);
      setHoveredEdge(null);
      setContainerBounds(size);
      setHoverAnchor(pos);
      setHoveredNode(raw);
    },
    [getRelativePointerPos]
  );

  const handleNodeMouseLeave = useCallback(() => {
    hoverTimerRef.current = window.setTimeout(() => {
      setHoveredNode(null);
    }, 120);
  }, []);

  const handleEdgeMouseEnter = useCallback(
    (evt: React.MouseEvent, edge: Edge) => {
      const raw = edge.data?.rawEdge as GraphEdgeData | undefined;
      if (!raw) return;
      const { pos, size } = getRelativePointerPos(evt);
      setHoveredNode(null);
      setContainerBounds(size);
      setEdgeHoverAnchor(pos);
      setHoveredEdge(raw);
    },
    [getRelativePointerPos]
  );

  const handleEdgeMouseLeave = useCallback(() => {
    setHoveredEdge(null);
  }, []);

  const handleNodeClick = useCallback(
    (_: React.MouseEvent, node: Node) => {
      const raw = node.data?.rawNode as GraphNodeData | undefined;
      if (!raw) return;
      if (raw.id.startsWith('cluster-node:')) {
        const cat = String(raw.data?.cluster_category || raw.category);
        setCollapsedClusters((prev) => ({ ...prev, [cat]: false }));
        return;
      }
      setHoveredNode(null);
      selectNode(raw);
    },
    [selectNode]
  );

  const handleEdgeClick = useCallback(
    (_: React.MouseEvent, edge: Edge) => {
      const raw = edge.data?.rawEdge as GraphEdgeData | undefined;
      if (raw) {
        setHoveredEdge(null);
        selectEdge(raw);
      }
    },
    [selectEdge]
  );

  const hoveredConnectedNodes = useMemo(() => {
    if (!hoveredNode) return [];
    const list: Array<{ node: GraphNodeData; relationship: string }> = [];
    visibleEdges.forEach((e) => {
      if (e.source === hoveredNode.id) {
        const other = nodeById.get(e.target);
        if (other) list.push({ node: other, relationship: e.category });
      } else if (e.target === hoveredNode.id) {
        const other = nodeById.get(e.source);
        if (other) list.push({ node: other, relationship: e.category });
      }
    });
    return list;
  }, [hoveredNode, nodeById, visibleEdges]);

  const selectedRelationships = useMemo<ConnectedRelationship[]>(() => {
    if (!activeSelectedNode) return [];
    const items: ConnectedRelationship[] = [];
    visibleEdges.forEach((e) => {
      if (e.source === activeSelectedNode.id) {
        const other = nodeById.get(e.target);
        if (other) items.push({ edge: e, otherNode: other, direction: 'outgoing' });
      } else if (e.target === activeSelectedNode.id) {
        const other = nodeById.get(e.source);
        if (other) items.push({ edge: e, otherNode: other, direction: 'incoming' });
      }
    });
    return items;
  }, [activeSelectedNode, nodeById, visibleEdges]);

  const categoryLegend = Object.entries(entityCounts ?? {}).map(([label, count]) => ({
    label, count, color: 'var(--accent-primary)',
    catKey: ({ PERSON: structured ? 'Account' : 'Person', HOST: 'Host', IP: 'IP address', IP_ADDRESS: 'IP address', DOMAIN: 'Domain', FILE_PATH: 'File' } as Record<string, string>)[label] ?? label,
  }));

  const resetAll = () => {
    setHiddenCategories({});
    setRelTypeFilter('');
    setSourceFilter('');
    setStatusFilter('');
    setMinConfidence(0);
    setGraphSearch('');
    setShowEdges(true);
    setExpandedNeighbors(new Set());
    setViewMode('chain');
    clearSelection();
    setTimeout(() => fitView({ padding: compact ? 0.24 : 0.18, duration: 240 }), 50);
  };

  const exportGraphJson = (nodes = filteredNodesAndEdges.workingNodes, edges = visibleEdges) => {
    const payload = {
      investigation_id: investigationId,
      view_mode: viewMode,
      exported_at: new Date().toISOString(),
      disclaimer:
        syntheticNotice ||
        'Investigative visualization export; algorithmic links and gap placeholders require human verification.',
      nodes,
      edges,
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `TraceMind_Graph_${investigationId}_${viewMode}.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  const isDetailOpen = Boolean(activeSelectedNode || activeSelectedEdge);

  if (viewMode === 'chain') {
    return <AttackChain key={investigationId} nodes={rawNodes} edges={rawEdges} counts={entityCounts}
      compact={compact} expand={onExpand} changeMode={setViewMode} exportGraph={exportGraphJson} />;
  }
  if (compact) {
    return (
      <div className="rounded-2xl overflow-hidden flex flex-col glass-surface h-full">
        {/* Compact Header with Useful Graph Quick Controls */}
        <div className="px-5 pt-4 pb-2 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2.5 min-w-0">
            <h2 className="text-[15px] font-semibold tracking-tight truncate">{structured ? 'Attack chain' : 'Evidence Relationship Graph'}</h2>
            {activeSelectedNode && (
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10.5px] tm-pill-warm max-w-[160px]">
                <span className="truncate">{activeSelectedNode.label}</span>
                <button
                  type="button"
                  onClick={clearSelection}
                  aria-label="Clear selected node"
                  className="hover:opacity-80 cursor-pointer"
                >
                  <X className="w-3 h-3" />
                </button>
              </span>
            )}
          </div>

          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => zoomIn({ duration: 180 })}
              className="w-7 h-7 rounded-lg glass-card flex items-center justify-center cursor-pointer hover:border-[var(--border-strong)]"
              style={{ color: 'var(--text-secondary)' }}
              title="Zoom in"
              aria-label="Zoom in graph"
            >
              <ZoomIn className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={() => zoomOut({ duration: 180 })}
              className="w-7 h-7 rounded-lg glass-card flex items-center justify-center cursor-pointer hover:border-[var(--border-strong)]"
              style={{ color: 'var(--text-secondary)' }}
              title="Zoom out"
              aria-label="Zoom out graph"
            >
              <ZoomOut className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setShowEdges((v) => !v)}
              className="w-7 h-7 rounded-lg glass-card flex items-center justify-center cursor-pointer hover:border-[var(--border-strong)]"
              style={{ color: showEdges ? 'var(--accent-primary)' : 'var(--text-muted)' }}
              title={showEdges ? 'Hide relationship edges' : 'Show relationship edges'}
              aria-label="Toggle relationship edges"
            >
              {showEdges ? <Eye className="w-3.5 h-3.5" /> : <EyeOff className="w-3.5 h-3.5" />}
            </button>
            <button
              type="button"
              onClick={resetAll}
              className="w-7 h-7 rounded-lg glass-card flex items-center justify-center cursor-pointer hover:border-[var(--border-strong)]"
              style={{ color: 'var(--text-secondary)' }}
              title="Reset graph view"
              aria-label="Reset graph view"
            >
              <RotateCcw className="w-3.5 h-3.5" />
            </button>
            {onExpand && (
              <button
                type="button"
                onClick={onExpand}
                className="w-7 h-7 rounded-lg glass-card flex items-center justify-center cursor-pointer hover:border-[var(--border-strong)]"
                style={{ color: 'var(--text-secondary)' }}
                title="Open full TraceMind Core graph"
                aria-label="Expand evidence relationship graph"
              >
                <Maximize2 className="w-3.5 h-3.5" />
              </button>
            )}
          </div>
        </div>

        {/* Body: Interactive Radial Canvas + Optional Contextual Detail Panel + Right Legend */}
        <div className="px-4 pb-4 pt-1 flex-1 flex flex-col sm:flex-row items-stretch gap-3 min-h-[205px]">
          <div
            className="flex-1 rounded-xl overflow-hidden flex relative min-h-[200px]"
            style={{
              backgroundColor: 'var(--graph-canvas-bg)',
              backdropFilter: 'blur(18px)',
              WebkitBackdropFilter: 'blur(18px)',
              border: '1px solid var(--graph-canvas-border)',
              boxShadow: 'var(--graph-canvas-shadow)',
            }}
          >
            <div ref={canvasWrapRef} className="flex-1 relative min-w-0">
              {loading ? (
                <div className="h-full flex items-center justify-center text-xs" style={{ color: 'var(--text-secondary)' }}>
                  Mapping evidence entities...
                </div>
              ) : flowNodes.length === 0 ? (
                <div className="h-full flex items-center justify-center text-xs px-4 text-center" style={{ color: 'var(--text-muted)' }}>
                  No entities mapped yet. Run AI Analysis to build the relationship graph.
                </div>
              ) : (
                <ReactFlow
                  nodes={flowNodes}
                  edges={flowEdges}
                  onNodeClick={handleNodeClick}
                  onEdgeClick={handleEdgeClick}
                  onNodeMouseEnter={handleNodeMouseEnter}
                  onNodeMouseLeave={handleNodeMouseLeave}
                  onEdgeMouseEnter={handleEdgeMouseEnter}
                  onEdgeMouseLeave={handleEdgeMouseLeave}
                  onPaneClick={clearSelection}
                  fitView
                  minZoom={0.05}
                  fitViewOptions={{ padding: 0.24 }}
                  nodesDraggable={false}
                  zoomOnScroll={false}
                  panOnDrag
                  proOptions={{ hideAttribution: true }}
                >
                  <Background gap={22} size={1} color="var(--graph-dot-color)" />
                </ReactFlow>
              )}

              {hoveredNode && (
                <GraphNodePreview
                  node={hoveredNode}
                  connectedNodes={hoveredConnectedNodes}
                  anchor={hoverAnchor}
                  containerBounds={containerBounds}
                  onMouseEnter={() => {
                    if (hoverTimerRef.current) {
                      window.clearTimeout(hoverTimerRef.current);
                      hoverTimerRef.current = null;
                    }
                  }}
                  onMouseLeave={() => setHoveredNode(null)}
                  onOpenDetails={() => selectNode(hoveredNode)}
                />
              )}

              {hoveredEdge && !hoveredNode && (
                <GraphRelationshipTooltip
                  edge={hoveredEdge}
                  sourceNode={nodeById.get(hoveredEdge.source)}
                  targetNode={nodeById.get(hoveredEdge.target)}
                  anchor={edgeHoverAnchor}
                  containerBounds={containerBounds}
                />
              )}
            </div>

            {isDetailOpen && (
              <GraphNodeDetailPanel
                selectedNode={activeSelectedNode}
                selectedEdge={activeSelectedEdge}
                allNodes={filteredNodesAndEdges.workingNodes}
                relationships={selectedRelationships}
                shortestPathIds={shortestPathIds}
                pathTargetId={pathTargetId}
                onSelectPathTarget={setPathTargetId}
                onSelectNode={(n) => selectNode(n)}
                onSelectEdge={(e) => selectEdge(e)}
                onOpenEvidence={(eid, loc, rid) => openEvidenceViewer(eid, loc, rid)}
                onNavigateRoute={(route) => navigate(route)}
                onClose={clearSelection}
              />
            )}
          </div>

          {!isDetailOpen && (
            <div className="flex sm:flex-col justify-center flex-wrap gap-x-4 gap-y-2 sm:w-36 px-2 py-1 shrink-0">
              {categoryLegend.map((item) => {
                const isHidden = Boolean(hiddenCategories[item.catKey]);
                return (
                  <button
                    key={item.label}
                    type="button"
                    onClick={() => setHiddenCategories((prev) => ({ ...prev, [item.catKey]: !prev[item.catKey] }))}
                    className={`flex items-center gap-2 text-xs text-left cursor-pointer hover:opacity-85 ${isHidden ? 'opacity-40 line-through' : ''}`}
                    title={`Toggle ${item.label} visibility`}
                  >
                    <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: item.color }} />
                    <span className="truncate" style={{ color: 'var(--text-secondary)' }}>
                      {item.label} <span className="tabular-nums">({item.count})</span>
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="rounded-2xl overflow-hidden flex flex-col glass-surface">
      {/* Top Toolbar */}
      <div
        className="px-4 py-3 border-b space-y-2.5"
        style={{ backgroundColor: 'var(--graph-toolbar-bg)', borderColor: 'var(--border-subtle)' }}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 text-sm font-semibold">
            <Network className="w-4 h-4" style={{ color: 'var(--accent-primary)' }} />
            Evidence Relationship Graph
            <span className="text-[11px] font-mono font-normal px-2 py-0.5 rounded-lg glass-card" style={{ color: 'var(--text-secondary)' }}>
              {flowNodes.length} nodes / {flowEdges.length} edges
            </span>
            {activeSelectedNode && (
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-normal tm-pill-warm">
                Selected: {activeSelectedNode.label}
                <button type="button" onClick={clearSelection} aria-label="Clear selection" className="cursor-pointer">
                  <X className="w-3 h-3" />
                </button>
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {(['chain', 'focused', 'clustered', 'full'] as const).filter(m => structured ? m !== 'focused' : m !== 'chain').map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setViewMode(m)}
                className="px-2.5 py-1 rounded-lg text-[11px] font-medium cursor-pointer"
                style={
                  viewMode === m
                    ? { backgroundColor: 'var(--accent-primary)', color: 'var(--accent-primary-contrast)' }
                    : { backgroundColor: 'var(--bg-input)', color: 'var(--text-secondary)', border: '1px solid var(--border-subtle)' }
                }
              >
                {m === 'chain' ? 'Attack chain' : m === 'focused' ? 'Focused Core' : m === 'clustered' ? 'Clustered' : 'All Nodes'}
              </button>
            ))}

            <button
              type="button"
              onClick={() => setRankdir((d) => (d === 'LR' ? 'TB' : 'LR'))}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] tm-btn-glass cursor-pointer"
              title="Toggle hierarchical orientation"
            >
              <GitFork className="w-3 h-3" />
              {rankdir === 'LR' ? 'Left→Right' : 'Top→Bottom'}
            </button>

            <button
              type="button"
              onClick={() => setShowEdges((v) => !v)}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] tm-btn-glass cursor-pointer"
              title={showEdges ? 'Hide relationship edges' : 'Show relationship edges'}
            >
              {showEdges ? <Eye className="w-3 h-3" /> : <EyeOff className="w-3 h-3" />}
              {showEdges ? 'Edges On' : 'Edges Off'}
            </button>

            {effectiveSelectedNodeId && viewMode === 'focused' && (
              <button
                type="button"
                onClick={() =>
                  setExpandedNeighbors((prev) => {
                    const next = new Set(prev);
                    next.add(effectiveSelectedNodeId);
                    return next;
                  })
                }
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-semibold cursor-pointer tm-btn-champagne"
              >
                <Layers className="w-3 h-3" />
                Expand Neighbours
              </button>
            )}

            <button
              type="button"
              onClick={() => zoomIn({ duration: 180 })}
              className="inline-flex items-center gap-1 px-2 py-1 rounded-lg text-[11px] tm-btn-glass cursor-pointer"
              title="Zoom in"
              aria-label="Zoom in"
            >
              <ZoomIn className="w-3 h-3" />
            </button>
            <button
              type="button"
              onClick={() => zoomOut({ duration: 180 })}
              className="inline-flex items-center gap-1 px-2 py-1 rounded-lg text-[11px] tm-btn-glass cursor-pointer"
              title="Zoom out"
              aria-label="Zoom out"
            >
              <ZoomOut className="w-3 h-3" />
            </button>
            <button
              type="button"
              onClick={() => fitView({ padding: 0.16, duration: 240 })}
              className="inline-flex items-center gap-1 px-2 py-1 rounded-lg text-[11px] tm-btn-glass cursor-pointer"
              title="Fit graph to view"
              aria-label="Fit graph to view"
            >
              <Maximize2 className="w-3 h-3" />
            </button>
            <button
              type="button"
              onClick={resetAll}
              className="inline-flex items-center gap-1 px-2 py-1 rounded-lg text-[11px] tm-btn-glass cursor-pointer"
              title="Reset filters & graph position"
              aria-label="Reset graph"
            >
              <RotateCcw className="w-3 h-3" />
            </button>
            <button
              type="button"
              onClick={() => exportGraphJson()}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] tm-btn-glass cursor-pointer"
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
              placeholder="Search within graph..."
              aria-label="Search nodes within graph"
              className="w-full pl-8 pr-2 py-1 text-xs rounded-lg tm-input"
            />
          </div>

          <select
            value={relTypeFilter}
            onChange={(e) => setRelTypeFilter(e.target.value)}
            className="px-2 py-1 text-xs rounded-lg tm-input"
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
            className="px-2 py-1 text-xs rounded-lg tm-input max-w-[180px]"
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
            className="px-2 py-1 text-xs rounded-lg tm-input"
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
              className="w-16 accent-[var(--accent-primary)]"
            />
          </label>
        </div>

        {/* Node Category Toggles */}
        <div className="flex flex-wrap gap-1.5 items-center">
          {categories.map((cat) => {
            const hidden = Boolean(hiddenCategories[cat]);
            const isClusterCollapsed = viewMode === 'clustered' && collapsedClusters[cat];
            return (
              <div key={cat} className="inline-flex items-center rounded-lg glass-card overflow-hidden">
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
                    style={{ borderColor: 'var(--border-subtle)', color: 'var(--accent-primary)' }}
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

      {/* Main Split Area: Interactive Graph (58% when detail open / 100% otherwise) + Contextual 42% Side Panel */}
      <div className="flex h-[440px] sm:h-[520px] lg:h-[640px] w-full overflow-hidden">
        <div
          ref={canvasWrapRef}
          className="flex-1 h-full relative min-w-0 touch-pan-y"
          style={{
            backgroundColor: 'var(--graph-canvas-bg)',
            boxShadow: 'var(--graph-canvas-shadow)',
          }}
        >
          {loading ? (
            <div className="h-full flex items-center justify-center text-sm" style={{ color: 'var(--text-secondary)' }}>
              Computing hierarchical forensic graph...
            </div>
          ) : flowNodes.length === 0 ? (
            <div className="h-full flex items-center justify-center text-sm px-6 text-center" style={{ color: 'var(--text-muted)' }}>
              No graph nodes match the active filters. Click Reset or Run AI Analysis.
            </div>
          ) : (
            <ReactFlow
              nodes={flowNodes}
              edges={flowEdges}
              onNodeClick={handleNodeClick}
              onEdgeClick={handleEdgeClick}
              onNodeMouseEnter={handleNodeMouseEnter}
              onNodeMouseLeave={handleNodeMouseLeave}
              onEdgeMouseEnter={handleEdgeMouseEnter}
              onEdgeMouseLeave={handleEdgeMouseLeave}
              onPaneClick={clearSelection}
              panOnDrag
              zoomOnPinch
              fitView
              fitViewOptions={{ padding: structured ? 0.22 : 0.1 }}
              minZoom={0.08}
              maxZoom={2}
              attributionPosition="bottom-left"
            >
              <Background gap={20} size={1} color="var(--graph-dot-color)" />
              <Controls />
              {!structured && <MiniMap zoomable pannable className="hidden sm:block" />}
            </ReactFlow>
          )}

          {hoveredNode && (
            <GraphNodePreview
              node={hoveredNode}
              connectedNodes={hoveredConnectedNodes}
              anchor={hoverAnchor}
              containerBounds={containerBounds}
              onMouseEnter={() => {
                if (hoverTimerRef.current) {
                  window.clearTimeout(hoverTimerRef.current);
                  hoverTimerRef.current = null;
                }
              }}
              onMouseLeave={() => setHoveredNode(null)}
              onOpenDetails={() => selectNode(hoveredNode)}
            />
          )}

          {hoveredEdge && !hoveredNode && (
            <GraphRelationshipTooltip
              edge={hoveredEdge}
              sourceNode={nodeById.get(hoveredEdge.source)}
              targetNode={nodeById.get(hoveredEdge.target)}
              anchor={edgeHoverAnchor}
              containerBounds={containerBounds}
            />
          )}
        </div>

        {isDetailOpen && (
          <GraphNodeDetailPanel
            selectedNode={activeSelectedNode}
            selectedEdge={activeSelectedEdge}
            allNodes={filteredNodesAndEdges.workingNodes}
            relationships={selectedRelationships}
            shortestPathIds={shortestPathIds}
            pathTargetId={pathTargetId}
            onSelectPathTarget={setPathTargetId}
            onSelectNode={(n) => selectNode(n)}
            onSelectEdge={(e) => selectEdge(e)}
            onOpenEvidence={(eid, loc, rid) => openEvidenceViewer(eid, loc, rid)}
            onNavigateRoute={(route) => navigate(route)}
            onClose={clearSelection}
          />
        )}
      </div>

      {/* Legend & Disclaimer Footer */}
      <div
        className="px-4 py-2 border-t flex flex-wrap items-center justify-between gap-2 text-[11px]"
        style={{ backgroundColor: 'var(--graph-toolbar-bg)', borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}
      >
        <div className="flex flex-wrap items-center gap-3">
          <span>Distinct entities · {categoryLegend.map(item => `${item.label} ${item.count}`).join(' · ')}</span>
          <span style={{ color: 'var(--accent-primary)' }}>Champagne Border/Edge: Selected, Path, or Correlation</span>
          <span style={{ color: 'var(--status-critical)' }}>Dashed Red: Missing Evidence Gap Placeholder</span>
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
