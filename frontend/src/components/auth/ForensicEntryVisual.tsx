import React, { useState } from 'react';
import { motion, useReducedMotion } from 'framer-motion';
import { Clock, FileText, Mail, MessageSquare, ShieldAlert, Terminal } from 'lucide-react';

interface GraphNodeDef {
  id: string;
  label: string;
  sublabel: string;
  x: number;
  y: number;
  kind: 'source' | 'entity' | 'alert';
  insight: string;
}

const PREVIEW_NODES: GraphNodeDef[] = [
  {
    id: 'email',
    label: 'email_01.eml',
    sublabel: '09:14 IST',
    x: 78,
    y: 52,
    kind: 'source',
    insight: 'Outbound settlement request referencing TXN-2048 and beneficiary ACC-9941.',
  },
  {
    id: 'auth',
    label: 'auth_logs.csv',
    sublabel: '08:52 IST',
    x: 78,
    y: 186,
    kind: 'source',
    insight: 'External login from 203.0.113.88 prior to corporate VPN session.',
  },
  {
    id: 'txn',
    label: 'TXN-2048',
    sublabel: 'Entity Link',
    x: 245,
    y: 118,
    kind: 'entity',
    insight: 'Cross-source anchor linking email, chat, server telemetry, and ledger export (S = 0.84).',
  },
  {
    id: 'chat',
    label: 'chat_01.txt',
    sublabel: '10:47 IST',
    x: 410,
    y: 52,
    kind: 'source',
    insight: 'Account holder disputes authorization; EvidenceX flags conflicting ₹25k vs ₹35k figure.',
  },
  {
    id: 'gap',
    label: 'Session Gap',
    sublabel: 'Flagged',
    x: 410,
    y: 186,
    kind: 'alert',
    insight: 'Missing endpoint EDR log corroborating session handoff between 08:52 and 09:00 IST.',
  },
];

const PREVIEW_EDGES = [
  { id: 'e1', from: 'email', to: 'txn', label: '0.84' },
  { id: 'e2', from: 'auth', to: 'txn', label: '0.79' },
  { id: 'e3', from: 'txn', to: 'chat', label: 'Conflict' },
  { id: 'e4', from: 'txn', to: 'gap', label: 'Missing' },
];

const TIMELINE_STEPS = [
  { time: '08:52 UTC', event: 'External IP Login', source: 'auth_logs.csv', tone: 'warning' },
  { time: '09:14 UTC', event: 'Disbursement Email', source: 'email_01.eml', tone: 'neutral' },
  { time: '09:23 UTC', event: 'Ledger Mismatch Flagged', source: 'EvidenceX', tone: 'critical' },
  { time: '10:47 UTC', event: 'Analyst Verification', source: 'ECVE Centre', tone: 'verified' },
];

export const ForensicEntryVisual: React.FC = () => {
  const prefersReducedMotion = useReducedMotion();
  const [selectedNodeId, setSelectedNodeId] = useState<string>('txn');
  const selectedNode = PREVIEW_NODES.find((n) => n.id === selectedNodeId) || PREVIEW_NODES[2];

  const nodeMap = new Map(PREVIEW_NODES.map((n) => [n.id, n]));

  return (
    <div className="space-y-4">
      {/* Interactive Evidence Correlation Graph Card */}
      <div className="rounded-2xl p-4 sm:p-5 tm-surface relative overflow-hidden">
        <div className="flex items-center justify-between gap-2 mb-3">
          <div className="flex items-center gap-2">
            <span
              className="w-2 h-2 rounded-full"
              style={{ backgroundColor: 'var(--accent-primary)' }}
            />
            <span className="text-xs font-semibold tracking-tight">
              Cross-Source Evidence Correlation Graph
            </span>
          </div>
          <span
            className="text-[10.5px] font-mono px-2 py-0.5 rounded-full glass-card"
            style={{ color: 'var(--text-secondary)' }}
          >
            Select a node
          </span>
        </div>

        <div
          className="rounded-xl border relative overflow-hidden"
          style={{
            backgroundColor: 'var(--graph-canvas-bg)',
            borderColor: 'var(--graph-canvas-border)',
          }}
        >
          <svg
            viewBox="0 0 490 238"
            className="w-full h-auto block select-none"
            role="img"
            aria-label="Interactive evidence relationship preview graph"
          >
            {/* Subtle dot grid */}
            <defs>
              <pattern id="tm-entry-grid" width="20" height="20" patternUnits="userSpaceOnUse">
                <circle cx="1.5" cy="1.5" r="1" fill="var(--graph-dot-color)" />
              </pattern>
            </defs>
            <rect width="490" height="238" fill="url(#tm-entry-grid)" />

            {/* Edges */}
            {PREVIEW_EDGES.map((edge, idx) => {
              const src = nodeMap.get(edge.from);
              const dst = nodeMap.get(edge.to);
              if (!src || !dst) return null;
              const isHighlighted = selectedNodeId === edge.from || selectedNodeId === edge.to;
              const midX = (src.x + dst.x) / 2;
              const midY = (src.y + dst.y) / 2;
              return (
                <g key={edge.id}>
                  <motion.line
                    x1={src.x}
                    y1={src.y}
                    x2={dst.x}
                    y2={dst.y}
                    stroke={
                      edge.label === 'Conflict' || edge.label === 'Missing'
                        ? 'var(--status-critical)'
                        : isHighlighted
                          ? 'var(--accent-primary)'
                          : 'var(--graph-edge-default)'
                    }
                    strokeWidth={isHighlighted ? 2.2 : 1.4}
                    strokeDasharray={edge.label === 'Missing' ? '5 4' : undefined}
                    initial={prefersReducedMotion ? false : { pathLength: 0.2, opacity: 0.4 }}
                    animate={{ pathLength: 1, opacity: isHighlighted ? 0.95 : 0.48 }}
                    transition={{ duration: 0.7, delay: idx * 0.08 }}
                  />
                  {!prefersReducedMotion && isHighlighted && (
                    <motion.circle
                      r="3"
                      fill="var(--accent-primary)"
                      initial={{ cx: src.x, cy: src.y, opacity: 0.9 }}
                      animate={{ cx: [src.x, dst.x], cy: [src.y, dst.y], opacity: [0.9, 0.2] }}
                      transition={{ duration: 2.2, repeat: Infinity, ease: 'easeInOut', delay: idx * 0.2 }}
                    />
                  )}
                  <rect
                    x={midX - 22}
                    y={midY - 9}
                    width="44"
                    height="18"
                    rx="6"
                    fill="var(--graph-label-bg)"
                    stroke="var(--border-subtle)"
                    strokeWidth="0.75"
                  />
                  <text
                    x={midX}
                    y={midY + 3.5}
                    textAnchor="middle"
                    fontSize="9.5"
                    fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
                    fill="var(--text-secondary)"
                  >
                    {edge.label}
                  </text>
                </g>
              );
            })}

            {/* Interactive Nodes */}
            {PREVIEW_NODES.map((node) => {
              const isSelected = node.id === selectedNodeId;
              const isAlert = node.kind === 'alert';
              const isEntity = node.kind === 'entity';
              const stroke = isSelected
                ? 'var(--accent-primary)'
                : isAlert
                  ? 'var(--status-critical-border)'
                  : 'var(--graph-node-border)';
              const fill = isEntity
                ? 'var(--graph-node-hub-bg)'
                : isAlert
                  ? 'var(--graph-node-gap-bg)'
                  : 'var(--graph-node-bg)';

              return (
                <g
                  key={node.id}
                  onClick={() => setSelectedNodeId(node.id)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      setSelectedNodeId(node.id);
                    }
                  }}
                  role="button"
                  tabIndex={0}
                  aria-label={`Inspect ${node.label}`}
                  className="cursor-pointer focus:outline-none"
                >
                  <rect
                    x={node.x - 58}
                    y={node.y - 22}
                    width="116"
                    height="44"
                    rx="11"
                    fill={fill}
                    stroke={stroke}
                    strokeWidth={isSelected ? 1.8 : 1}
                  />
                  <text
                    x={node.x}
                    y={node.y - 2}
                    textAnchor="middle"
                    fontSize="11"
                    fontWeight="600"
                    fill="var(--text-primary)"
                  >
                    {node.label}
                  </text>
                  <text
                    x={node.x}
                    y={node.y + 13}
                    textAnchor="middle"
                    fontSize="9.5"
                    fill="var(--text-secondary)"
                  >
                    {node.sublabel}
                  </text>
                </g>
              );
            })}
          </svg>
        </div>

        {/* Selected node insight */}
        <div
          className="mt-3 rounded-xl px-3.5 py-2.5 glass-card flex items-start gap-2.5 text-xs"
          aria-live="polite"
        >
          <div className="w-7 h-7 rounded-lg flex items-center justify-center shrink-0 tm-icon-tile-warm">
            {selectedNode.id === 'email' && <Mail className="w-3.5 h-3.5" />}
            {selectedNode.id === 'auth' && <Terminal className="w-3.5 h-3.5" />}
            {selectedNode.id === 'txn' && <FileText className="w-3.5 h-3.5" />}
            {selectedNode.id === 'chat' && <MessageSquare className="w-3.5 h-3.5" />}
            {selectedNode.id === 'gap' && <ShieldAlert className="w-3.5 h-3.5" />}
          </div>
          <div className="min-w-0">
            <div className="font-semibold text-[12px]">
              {selectedNode.label}{' '}
              <span className="font-normal text-[11px]" style={{ color: 'var(--text-muted)' }}>
                · {selectedNode.sublabel}
              </span>
            </div>
            <p className="text-[11.5px] leading-snug mt-0.5" style={{ color: 'var(--text-secondary)' }}>
              {selectedNode.insight}
            </p>
          </div>
        </div>
      </div>

      {/* Subtle ChronoTrace Timeline Visualization */}
      <div className="rounded-2xl p-4 tm-surface">
        <div className="flex items-center justify-between gap-2 mb-3">
          <div className="flex items-center gap-2 text-xs font-semibold">
            <Clock className="w-3.5 h-3.5" style={{ color: 'var(--accent-primary)' }} />
            <span>ChronoTrace Incident Reconstruction</span>
          </div>
          <span className="text-[10.5px] font-mono" style={{ color: 'var(--text-muted)' }}>
            UTC-Normalized
          </span>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
          {TIMELINE_STEPS.map((step) => {
            const dotColor =
              step.tone === 'critical'
                ? 'var(--status-critical)'
                : step.tone === 'warning'
                  ? 'var(--status-warning)'
                  : step.tone === 'verified'
                    ? 'var(--status-verified)'
                    : 'var(--accent-primary)';
            return (
              <div key={step.time} className="rounded-xl p-2.5 glass-card space-y-1">
                <div className="flex items-center gap-1.5 text-[10.5px] font-mono" style={{ color: 'var(--text-muted)' }}>
                  <span className="w-1.5 h-1.5 rounded-full shrink-0" style={{ backgroundColor: dotColor }} />
                  <span>{step.time}</span>
                </div>
                <div className="text-[11.5px] font-semibold leading-tight truncate">{step.event}</div>
                <div className="text-[10.5px] truncate" style={{ color: 'var(--text-secondary)' }}>
                  {step.source}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};
