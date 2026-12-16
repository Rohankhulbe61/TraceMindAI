import React from 'react';
import { FileText, Mail, User, Clock, Building2, Server, ShieldAlert, ArrowUpRight } from 'lucide-react';
import type { GraphNodeData } from '../../types/api';

interface GraphNodePreviewProps {
  node: GraphNodeData;
  connectedNodes: Array<{ node: GraphNodeData; relationship: string }>;
  anchor: { x: number; y: number };
  containerBounds: { width: number; height: number };
  onMouseEnter?: () => void;
  onMouseLeave?: () => void;
  onOpenDetails?: () => void;
}

const PREVIEW_ICON_MAP: Record<string, React.ComponentType<{ className?: string; style?: React.CSSProperties }>> = {
  Person: User,
  Email: Mail,
  'Evidence file': FileText,
  Event: Clock,
  Account: Building2,
  Transaction: Building2,
  'IP address': Server,
  'Missing evidence': ShieldAlert,
};

function renderPreviewIcon(category: string, isGap: boolean) {
  const IconComp = PREVIEW_ICON_MAP[category] || FileText;
  return <IconComp className="w-3.5 h-3.5" style={{ color: isGap ? 'var(--status-critical)' : 'var(--accent-primary)' }} />;
}

export const GraphNodePreview: React.FC<GraphNodePreviewProps> = ({
  node,
  connectedNodes,
  anchor,
  containerBounds,
  onMouseEnter,
  onMouseLeave,
  onOpenDetails,
}) => {
  const d = node.data || {};
  const isGap = node.category === 'Missing evidence' || Boolean(d.is_placeholder);

  const bubbleW = 268;
  const bubbleH = 165;
  const placeBelow = anchor.y < containerBounds.height * 0.45;
  const left = Math.max(10, Math.min(containerBounds.width - bubbleW - 10, anchor.x - bubbleW / 2));
  const top = placeBelow
    ? Math.min(containerBounds.height - bubbleH - 10, anchor.y + 24)
    : Math.max(10, anchor.y - bubbleH - 18);

  const pointerLeft = Math.max(18, Math.min(bubbleW - 24, anchor.x - left - 5));

  const mentions = Array.isArray(d.mentions) ? (d.mentions as Array<Record<string, unknown>>) : [];
  const sourceFiles = Array.isArray(d.source_files) ? (d.source_files as string[]) : [];
  const relatedEntityLabels = Array.from(
    new Set(
      connectedNodes
        .filter((c) => c.node.category !== 'Evidence file')
        .map((c) => c.node.label)
    )
  ).slice(0, 3);

  return (
    <div
      role="status"
      aria-label={`Preview for ${node.label}`}
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
      className="absolute z-30 w-[268px] rounded-xl p-3 glass-tooltip transition-opacity duration-150 select-none"
      style={{
        left,
        top,
        backgroundColor: 'var(--graph-preview-bg)',
        backdropFilter: 'blur(28px) saturate(118%)',
        WebkitBackdropFilter: 'blur(28px) saturate(118%)',
        borderColor: isGap ? 'var(--status-critical-border)' : 'var(--glass-floating-border)',
      }}
    >
      {/* Translucent pointer notch toward hovered node */}
      <div
        className="w-2.5 h-2.5 rotate-45 absolute"
        style={{
          left: pointerLeft,
          ...(placeBelow ? { top: -5 } : { bottom: -5 }),
          backgroundColor: 'var(--graph-preview-bg)',
          backdropFilter: 'blur(28px)',
          borderLeft: placeBelow ? '1px solid var(--glass-floating-border)' : 'none',
          borderTop: placeBelow ? '1px solid var(--glass-floating-border)' : 'none',
          borderRight: !placeBelow ? '1px solid var(--glass-floating-border)' : 'none',
          borderBottom: !placeBelow ? '1px solid var(--glass-floating-border)' : 'none',
        }}
      />

      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <div className={`w-7 h-7 rounded-lg flex items-center justify-center shrink-0 ${isGap ? 'tm-icon-tile' : 'tm-icon-tile-warm'}`}>
            {renderPreviewIcon(node.category, isGap)}
          </div>
          <div className="min-w-0">
            <div className="text-[10px] uppercase tracking-wider font-semibold" style={{ color: 'var(--accent-primary)' }}>
              {node.category}
            </div>
            <div className="text-xs font-semibold truncate" style={{ color: 'var(--text-primary)' }} title={node.label}>
              {node.label}
            </div>
          </div>
        </div>
        {onOpenDetails && (
          <button
            type="button"
            onClick={onOpenDetails}
            className="p-1 rounded hover:bg-[var(--bg-hover)] cursor-pointer shrink-0"
            style={{ color: 'var(--text-secondary)' }}
            title="Inspect node details"
            aria-label="Inspect node details"
          >
            <ArrowUpRight className="w-3.5 h-3.5" />
          </button>
        )}
      </div>

      <div className="mt-2.5 pt-2 border-t space-y-1 text-[11px]" style={{ borderColor: 'var(--divider-subtle)', color: 'var(--text-secondary)' }}>
        {node.category === 'Evidence file' && (
          <>
            {d.file_format && (
              <div className="flex justify-between gap-2">
                <span style={{ color: 'var(--text-muted)' }}>Format</span>
                <span className="font-mono" style={{ color: 'var(--text-primary)' }}>{String(d.file_format)}</span>
              </div>
            )}
            {d.evidence_id && (
              <div className="flex justify-between gap-2">
                <span style={{ color: 'var(--text-muted)' }}>Evidence ID</span>
                <span className="font-mono">{String(d.evidence_id)}</span>
              </div>
            )}
            {d.verification_status && (
              <div className="flex justify-between gap-2">
                <span style={{ color: 'var(--text-muted)' }}>Integrity / Status</span>
                <span>{String(d.verification_status)}</span>
              </div>
            )}
          </>
        )}

        {node.category === 'Event' && (
          <>
            {d.original_timestamp && (
              <div className="flex justify-between gap-2">
                <span style={{ color: 'var(--text-muted)' }}>Timestamp</span>
                <span className="font-mono truncate max-w-[150px]">{String(d.original_timestamp)}</span>
              </div>
            )}
            {d.source_filename && (
              <div className="flex justify-between gap-2">
                <span style={{ color: 'var(--text-muted)' }}>Source log</span>
                <span className="truncate max-w-[150px]">{String(d.source_filename)}</span>
              </div>
            )}
            {d.timestamp_status && (
              <div className="flex justify-between gap-2">
                <span style={{ color: 'var(--text-muted)' }}>Status</span>
                <span>{String(d.timestamp_status).replace(/_/g, ' ')}</span>
              </div>
            )}
          </>
        )}

        {isGap && (
          <>
            {d.gap_category && (
              <div className="flex justify-between gap-2">
                <span style={{ color: 'var(--text-muted)' }}>Gap Category</span>
                <span className="truncate max-w-[140px]">{String(d.gap_category).replace(/_/g, ' ')}</span>
              </div>
            )}
            {d.severity && (
              <div className="flex justify-between gap-2">
                <span style={{ color: 'var(--text-muted)' }}>Severity</span>
                <span>{String(d.severity)}</span>
              </div>
            )}
            {d.resolution_status && (
              <div className="flex justify-between gap-2">
                <span style={{ color: 'var(--text-muted)' }}>Review</span>
                <span>{String(d.resolution_status)}</span>
              </div>
            )}
          </>
        )}

        {node.category !== 'Evidence file' && node.category !== 'Event' && !isGap && (
          <>
            <div className="flex justify-between gap-2">
              <span style={{ color: 'var(--text-muted)' }}>Associated records</span>
              <span className="tabular-nums font-medium" style={{ color: 'var(--text-primary)' }}>
                {mentions.length || connectedNodes.length}
              </span>
            </div>
            {sourceFiles.length > 0 && (
              <div className="flex justify-between gap-2">
                <span style={{ color: 'var(--text-muted)' }}>Source files</span>
                <span className="truncate max-w-[145px]" title={sourceFiles.join(', ')}>
                  {sourceFiles.slice(0, 2).join(', ')}{sourceFiles.length > 2 ? ` +${sourceFiles.length - 2}` : ''}
                </span>
              </div>
            )}
            {relatedEntityLabels.length > 0 && (
              <div className="flex justify-between gap-2">
                <span style={{ color: 'var(--text-muted)' }}>Connected</span>
                <span className="truncate max-w-[145px]" title={relatedEntityLabels.join(', ')}>
                  {relatedEntityLabels.join(', ')}
                </span>
              </div>
            )}
          </>
        )}

        <div className="flex justify-between gap-2 pt-0.5 text-[10px]" style={{ color: 'var(--text-muted)' }}>
          <span>{connectedNodes.length} connection(s)</span>
          <span>Click node to inspect</span>
        </div>
      </div>
    </div>
  );
};
