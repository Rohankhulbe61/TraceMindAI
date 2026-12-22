import { AttackChain } from './graph/AttackChain';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { layoutGraph, type LayoutMode } from './graph/graphLayout';
import { routeEdges, shortRelationship } from './graph/graphRouting';
import { graphNodeTypes, graphEdgeTypes } from './graph/graphElementTypes';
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
import { AdaptiveEvidenceGraph } from './graph/AdaptiveEvidenceGraph';
import { defaultGraphLimits, isAdaptiveGraph, type GraphLimits } from './graph/adaptiveGraph';

export interface EvidenceGraphCanvasProps {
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
  graphLimits?: GraphLimits;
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
  const { setViewport, zoomIn, zoomOut } = useReactFlow();
  const { openEvidenceViewer } = useWorkspace();
  const navigate = useNavigate();
  const canvasWrapRef = useRef<HTMLDivElement>(null);
  const hoverTimerRef = useRef<number | null>(null);
  const movingRef = useRef(false);
  const zoomLevelRef = useRef<'overview' | 'normal' | 'detail'>('normal');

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
  const viewMode = mode === 'chain' && !structured ? 'full' : mode;
  const [rankdir, setRankdir] = useState<'LR' | 'TB'>('LR');
  const [graphSearch, setGraphSearch] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [layoutMode, setLayoutMode] = useState<LayoutMode>('compact');
  const [radialFocus, setRadialFocus] = useState<string>();
  const pendingFocus = useRef<string | null>(null);
  const [zoomLevel, setZoomLevel] = useState<'overview' | 'normal' | 'detail'>('normal');
  useEffect(() => {
    const timer = window.setTimeout(() => setSearchQuery(graphSearch), 180);
    return () => window.clearTimeout(timer);
  }, [graphSearch]);
  const handleMove = useCallback((_: unknown, viewport: { zoom: number }) => {
    const level = viewport.zoom < 0.55 ? 'overview' : viewport.zoom > 1.15 ? 'detail' : 'normal';
    if (zoomLevelRef.current !== level) {
      zoomLevelRef.current = level;
      setZoomLevel(level);
    }
  }, []);
  const handleMoveStart = useCallback(() => {
    movingRef.current = true;
    if (hoverTimerRef.current !== null) window.clearTimeout(hoverTimerRef.current);
    setHoveredNode(null);
    setHoveredEdge(null);
  }, []);
  const handleMoveEnd = useCallback(() => { movingRef.current = false; }, []);
  useEffect(() => () => {
    if (hoverTimerRef.current !== null) window.clearTimeout(hoverTimerRef.current);
  }, []);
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
                expandedNeighbors.has(n.id)
            )
            .map((n) => n.id)
        );
        filteredEdges.forEach((e) => {
          if (expandedNeighbors.has(e.source)) coreIds.add(e.target);
          if (expandedNeighbors.has(e.target)) coreIds.add(e.source);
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
  ]);

  const effectiveLayout = viewMode === 'clustered' ? 'clustered' : layoutMode;
  const layout = useMemo(() => layoutGraph(filteredNodesAndEdges.workingNodes,
    filteredNodesAndEdges.workingEdges, effectiveLayout, rankdir, radialFocus),
    [filteredNodesAndEdges, effectiveLayout, rankdir, radialFocus]);
  const visibleEdges = filteredNodesAndEdges.workingEdges;
  const routes = useMemo(() => routeEdges(layout.nodes, visibleEdges, rankdir), [layout, visibleEdges, rankdir]);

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
    const q = searchQuery.trim().toLowerCase();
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
  }, [searchQuery, filteredNodesAndEdges.workingNodes, visibleEdges]);

  const flowNodes: Node[] = useMemo(() => {
    const nodes: Node[] = layout.nodes.map(item => {
      const n = item.raw;
      const dimmed = Boolean(
        (focusedHighlightIds && focusedHighlightIds.size && !focusedHighlightIds.has(n.id)) ||
        (activeNeighborSet && !activeNeighborSet.has(n.id)) ||
        (hoverFocusSet && !hoverFocusSet.has(n.id)));
      return {
        id: n.id, type: 'evidenceCard', position: { x: item.x, y: item.y },
        sourcePosition: rankdir === 'LR' ? Position.Right : Position.Bottom,
        targetPosition: rankdir === 'LR' ? Position.Left : Position.Top,
        style: { width: item.width, height: item.height },
        data: { rawNode: n, dimmed, detail: zoomLevel === 'detail', overview: zoomLevel === 'overview',
          cluster: filteredNodesAndEdges.clusterNodeIds.has(n.id),
          active: effectiveSelectedNodeId === n.id || hoveredNode?.id === n.id || shortestPathIds.includes(n.id) },
      };
    });
    const groups: Node[] = layout.groups.map(g => ({
      id: g.id, type: 'layoutGroup', position: { x: g.x, y: g.y },
      style: { width: g.width, height: g.height }, data: { label: g.label },
      selectable: false, draggable: false, connectable: false, zIndex: -1,
    }));
    return [...groups, ...nodes];
  }, [layout, rankdir, focusedHighlightIds, activeNeighborSet, hoverFocusSet,
    filteredNodesAndEdges.clusterNodeIds, effectiveSelectedNodeId, hoveredNode, shortestPathIds, zoomLevel]);

  const flowEdges: Edge[] = useMemo(() => {
    if (!showEdges) return [];
    return visibleEdges.flatMap(e => {
      const route = routes.get(e.id);
      if (!route) return [];
      const selected = effectiveSelectedEdgeId === e.id;
      const hovered = hoveredEdge?.id === e.id;
      const connected = Boolean(effectiveSelectedNodeId && (e.source === effectiveSelectedNodeId || e.target === effectiveSelectedNodeId));
      const hoverConnected = Boolean(hoveredNode && (e.source === hoveredNode.id || e.target === hoveredNode.id));
      const path = shortestPathEdgeSet.has(e.id);
      const gap = e.category === 'Expected evidence' || Boolean(e.data?.is_placeholder_edge);
      const contradiction = /contradict|conflict/i.test(e.data?.relationship_type || e.category);
      const inferred = e.category === 'Candidate match' || e.category === 'Semantically related';
      const active = selected || hovered || connected || hoverConnected || path;
      const dimmed = (hoveredEdge && !hovered) || (hoveredNode && !hoverConnected && !hovered) ||
        (effectiveSelectedNodeId && !connected && !path) ||
        (focusedHighlightIds && focusedHighlightIds.size > 0 && !(focusedHighlightIds.has(e.source) && focusedHighlightIds.has(e.target)));
      const stroke = contradiction ? 'var(--status-critical)' : gap ? '#b58a49' :
        active ? 'var(--accent-primary)' : 'var(--graph-edge-default)';
      return [{
        id: e.id, source: e.source, target: e.target, type: 'routed',
        markerEnd: e.data?.directional ? { type: MarkerType.ArrowClosed, width: 14, height: 14, color: stroke } : undefined,
        style: { stroke, strokeWidth: active ? 2.5 : 1.5, strokeDasharray: gap ? '2 5' : contradiction || inferred ? '6 4' : undefined,
          opacity: dimmed ? 0.22 : 0.9 },
        data: { rawEdge: e, route, labelText: active || zoomLevel === 'detail' ? e.label : shortRelationship(e.label),
          showLabel: active || zoomLevel === 'detail' || (zoomLevel === 'normal' && e.data?.priority === 'high') },
      }];
    });
  }, [showEdges, visibleEdges, routes, effectiveSelectedEdgeId, hoveredEdge, effectiveSelectedNodeId,
    hoveredNode, shortestPathEdgeSet, focusedHighlightIds, zoomLevel]);

  const fitGraph = useCallback((id?: string, automatic = false, reset = false) => {
    const canvas = canvasWrapRef.current;
    const boxes = [...layout.nodes.map(n => ({ ...n, id: n.raw.id })), ...layout.groups];
    const selected = id ? boxes.filter(n => n.id === id) : boxes;
    if (!canvas || !selected.length || !canvas.clientWidth || !canvas.clientHeight) return;
    const left = Math.min(...selected.map(n => n.x));
    const top = Math.min(...selected.map(n => n.y));
    const width = Math.max(...selected.map(n => n.x + n.width)) - left;
    const height = Math.max(...selected.map(n => n.y + n.height)) - top;
    const availableWidth = Math.max(1, canvas.clientWidth - 48);
    const availableHeight = Math.max(1, canvas.clientHeight - 48);
    const zoom = reset ? 1 : Math.min(id ? 1.25 : 1.1, Math.max(automatic ? 0.2 : 0.1,
      Math.min(availableWidth / width, availableHeight / height)));
    void setViewport({ x: (canvas.clientWidth - width * zoom) / 2 - left * zoom,
      y: (canvas.clientHeight - height * zoom) / 2 - top * zoom, zoom }, { duration: 240 });
  }, [layout, setViewport]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      const focus = pendingFocus.current;
      pendingFocus.current = null;
      fitGraph(focus || undefined, !focus);
    }, 120);
    return () => window.clearTimeout(timer);
  }, [fitGraph, investigationId]);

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
      if (!raw || movingRef.current) return;
      const { pos, size } = getRelativePointerPos(evt);
      hoverTimerRef.current = window.setTimeout(() => {
        if (movingRef.current) return;
        setHoveredEdge(null);
        setContainerBounds(size);
        setHoverAnchor(pos);
        setHoveredNode(raw);
      }, 160);
    },
    [getRelativePointerPos]
  );

  const handleNodeMouseLeave = useCallback(() => {
    if (hoverTimerRef.current !== null) window.clearTimeout(hoverTimerRef.current);
    hoverTimerRef.current = window.setTimeout(() => {
      setHoveredNode(null);
    }, 120);
  }, []);

  const handleEdgeMouseEnter = useCallback(
    (evt: React.MouseEvent, edge: Edge) => {
      const raw = edge.data?.rawEdge as GraphEdgeData | undefined;
      if (!raw || movingRef.current) return;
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
    setLayoutMode('compact');
    setRadialFocus(undefined);
    clearSelection();
    setTimeout(() => fitGraph(), 150);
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
                  nodeTypes={graphNodeTypes}
                  edgeTypes={graphEdgeTypes}
                  onMove={handleMove}
                  onMoveStart={handleMoveStart}
                  onMoveEnd={handleMoveEnd}
                  minZoom={0.1}
                  maxZoom={2}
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

            <select aria-label="Graph layout" className="tm-btn-glass px-2 py-1 rounded-lg text-[11px]"
              value={effectiveLayout} onChange={e => {
                const next = e.target.value as LayoutMode;
                setLayoutMode(next);
                if (next === 'clustered') setViewMode('clustered');
                else if (viewMode === 'clustered') setViewMode('full');
              }}>
              <option value="compact">Compact Hierarchical</option>
              <option value="balanced">Balanced Hierarchical</option>
              <option value="clustered">Clustered</option>
              <option value="radial">Radial Focus</option>
              <option value="flow">Investigation Flow</option>
            </select>
            {effectiveSelectedNodeId && <button type="button" className="tm-btn-glass px-2 py-1 rounded-lg text-[11px]"
              onClick={() => {
                if (effectiveLayout === 'radial' && radialFocus === effectiveSelectedNodeId) {
                  fitGraph(effectiveSelectedNodeId);
                  return;
                }
                pendingFocus.current = effectiveSelectedNodeId;
                setRadialFocus(effectiveSelectedNodeId);
                setLayoutMode('radial');
                if (viewMode === 'clustered') setViewMode('full');
              }}>Focus selected</button>}
            {activeSelectedNode && <button type="button" className="tm-btn-glass px-2 py-1 rounded-lg text-[11px]"
              onClick={() => {
                const category = activeSelectedNode.category;
                if (viewMode === 'clustered' && !collapsedClusters[category]) {
                  fitGraph('layout-group:' + category);
                  return;
                }
                pendingFocus.current = 'layout-group:' + category;
                setLayoutMode('clustered');
                setViewMode('clustered');
                setCollapsedClusters(prev => ({ ...prev, [category]: false }));
              }}>Focus cluster</button>}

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
              onClick={() => fitGraph()}
              className="inline-flex items-center gap-1 px-2 py-1 rounded-lg text-[11px] tm-btn-glass cursor-pointer"
              title="Fit graph to view"
              aria-label="Fit graph to view"
            >
              <Maximize2 className="w-3 h-3" />
            </button>
            <button type="button" onClick={() => fitGraph(undefined, false, true)}
              className="tm-btn-glass px-2 py-1 rounded-lg text-[11px]" title="Center graph at 100% zoom">
              Reset viewport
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
              nodeTypes={graphNodeTypes}
              edgeTypes={graphEdgeTypes}
              onMove={handleMove}
              onMoveStart={handleMoveStart}
              onMoveEnd={handleMoveEnd}
              minZoom={0.1}
              maxZoom={2}
              attributionPosition="bottom-left"
            >
              <Background gap={20} size={1} color="var(--graph-dot-color)" />
              <Controls showFitView={false} />
              <MiniMap zoomable pannable className="hidden sm:block" />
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
    {isAdaptiveGraph(props.rawNodes.length, props.rawEdges.length, props.graphLimits || defaultGraphLimits)
      ? <AdaptiveEvidenceGraph key={props.investigationId} {...props} />
      : <InnerGraphCanvas {...props} />}
  </ReactFlowProvider>
);
