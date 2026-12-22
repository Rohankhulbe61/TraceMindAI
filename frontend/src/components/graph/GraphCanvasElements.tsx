import { memo } from 'react';
import { BaseEdge, EdgeLabelRenderer, Handle, Position, type Node, type NodeProps, type Edge, type EdgeProps } from '@xyflow/react';
import { User, Mail, FileText, Building2, MapPin, Clock, ArrowLeftRight, Search, ShieldAlert, Network, Layers } from 'lucide-react';
import type { GraphNodeData } from '../../types/api';
import { roundedPath, type RoutedEdge } from './graphRouting';
import './GraphCanvasElements.css';

const icons: Record<string, typeof User> = {
  Person: User, Email: Mail, 'Evidence file': FileText, Organisation: Building2, Organization: Building2,
  Location: MapPin, Event: Clock, Transaction: ArrowLeftRight, Finding: Search,
  'Missing evidence': ShieldAlert, 'IP address': Network, Account: Building2,
};
const accents: Record<string, string> = {
  Person: '#85b8ba', Email: '#83aaca', Transaction: '#83b5a1', Event: '#a6a6cf',
  Organisation: '#9db5c3', Organization: '#9db5c3', Location: '#8cb5aa',
  Finding: '#c9a16a', 'Missing evidence': '#d5a25a',
};
export type CardData = Record<string, unknown> & {
  rawNode: GraphNodeData; dimmed: boolean; active: boolean; cluster: boolean; detail?: boolean; overview?: boolean;
};
export const GraphCard = memo(function GraphCard({ data, sourcePosition, targetPosition }: NodeProps<Node<CardData>>) {
  const n = data.rawNode;
  const Icon = data.cluster ? Layers : icons[n.category] || FileText;
  const status = data.cluster && n.data?.cluster_count ? String(n.data.cluster_count) + ' records'
    : String(n.data?.verification_status || n.data?.resolution_status || '');
  return <div className={['tm-graph-card', data.active && 'is-active', data.dimmed && 'is-dimmed',
    n.category === 'Evidence file' && 'is-file', n.category === 'Missing evidence' && 'is-gap',
    data.overview && 'is-overview'].filter(Boolean).join(' ')}
    title={[n.category, n.label, status, n.data?.description].filter(Boolean).join('\n')}>
    <Handle type="target" position={targetPosition || Position.Left} />
    <div className="tm-graph-card-type" style={{ color: accents[n.category] }}><Icon size={15} /><span>{data.cluster ? 'Cluster' : n.category}</span></div>
    <div className="tm-graph-card-name">{n.label}</div>
    {typeof n.data?.description === 'string' && n.data.description.trim() && <div
      className={'tm-graph-card-description' + (data.detail ? '' : ' is-hidden')}>{n.data.description}</div>}
    {status && <div className="tm-graph-card-status">{status}</div>}
    <Handle type="source" position={sourcePosition || Position.Right} />
  </div>;
});
export const GraphGroup = memo(function GraphGroup({ data }: NodeProps<Node<{ label: string }>>) {
  return <div className="tm-graph-group"><span>{data.label}</span></div>;
});
export type RoutedData = Record<string, unknown> & {
  route: RoutedEdge; labelText: string; showLabel: boolean;
};
export const RoutedRelationship = memo(function RoutedRelationship({ id, data, style, markerEnd }: EdgeProps<Edge<RoutedData>>) {
  if (!data?.route) return null;
  const { route } = data;
  return <>
    <BaseEdge id={id} path={roundedPath(route.points)} style={style} markerEnd={markerEnd} interactionWidth={18} />
    {data.showLabel && route.labelVisible && <EdgeLabelRenderer>
      <div className="tm-graph-edge-label nodrag nopan" style={{
        transform: `translate(-50%, -50%) translate(${route.label.x}px, ${route.label.y}px)`,
      }}>{data.labelText}</div>
    </EdgeLabelRenderer>}
  </>;
});
