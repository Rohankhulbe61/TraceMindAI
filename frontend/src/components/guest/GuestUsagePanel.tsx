import React from 'react';
import { Clock } from 'lucide-react';
import type { UsageSummary } from '../../types/api';

export function formatRemainingLifetime(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return 'Persistent';
  if (seconds <= 0) return 'Expired';
  const hrs = Math.floor(seconds / 3600);
  const mins = Math.floor((seconds % 3600) / 60);
  if (hrs > 0) return `${hrs}h ${mins}m remaining`;
  return `${Math.max(1, mins)}m remaining`;
}

function formatBytesToMb(bytes: number): string {
  const mb = bytes / (1024 * 1024);
  return mb >= 10 ? mb.toFixed(0) : mb.toFixed(1);
}

interface UsageRowProps {
  label: string;
  usedLabel: string;
  ratio: number;
}

const UsageRow: React.FC<UsageRowProps> = ({ label, usedLabel, ratio }) => {
  const pct = Math.max(0, Math.min(100, Math.round(ratio * 100)));
  const fillColor =
    pct >= 100
      ? 'var(--status-critical)'
      : pct >= 80
        ? 'var(--status-warning)'
        : 'var(--accent-primary)';

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between gap-2 text-[11px]">
        <span style={{ color: 'var(--text-secondary)' }}>{label}</span>
        <span className="font-mono tabular-nums font-medium">{usedLabel}</span>
      </div>
      <div className="h-1.5 rounded-full overflow-hidden" style={{ backgroundColor: 'var(--progress-track)' }}>
        <div
          className="h-full rounded-full transition-all duration-300"
          style={{ width: `${pct}%`, backgroundColor: fillColor }}
        />
      </div>
    </div>
  );
};

export const GuestUsagePanel: React.FC<{
  usage: UsageSummary;
  compact?: boolean;
}> = ({ usage, compact = false }) => {
  const storageUsedMb = formatBytesToMb(usage.storage_used_bytes);
  const storageLimitMb = usage.storage_limit_mb;

  return (
    <div className={compact ? 'space-y-2.5' : 'space-y-3'}>
      {usage.investigations_limit !== null && (
        <UsageRow
          label="Investigations"
          usedLabel={`${usage.investigations_used} / ${usage.investigations_limit}`}
          ratio={usage.investigations_used / usage.investigations_limit}
        />
      )}

      {usage.storage_limit_bytes !== null && storageLimitMb !== null && (
        <UsageRow
          label="Evidence Storage"
          usedLabel={`${storageUsedMb} / ${storageLimitMb} MB`}
          ratio={usage.storage_used_bytes / usage.storage_limit_bytes}
        />
      )}

      <UsageRow
        label="Hourly ML Analyses"
        usedLabel={`${usage.analyses_hour_used} / ${usage.analyses_hour_limit}`}
        ratio={usage.analyses_hour_used / Math.max(1, usage.analyses_hour_limit)}
      />

      <UsageRow
        label="Daily ML Analyses"
        usedLabel={`${usage.analyses_day_used} / ${usage.analyses_day_limit}`}
        ratio={usage.analyses_day_used / Math.max(1, usage.analyses_day_limit)}
      />

      <UsageRow
        label="Reports This Hour"
        usedLabel={`${usage.reports_hour_used} / ${usage.reports_hour_limit}`}
        ratio={usage.reports_hour_used / Math.max(1, usage.reports_hour_limit)}
      />

      {usage.account_type === 'guest' && (
        <div
          className="flex items-center justify-between gap-2 pt-1.5 border-t text-[11px]"
          style={{ borderColor: 'var(--border-subtle)' }}
        >
          <span className="inline-flex items-center gap-1" style={{ color: 'var(--text-secondary)' }}>
            <Clock className="w-3 h-3" style={{ color: 'var(--accent-primary)' }} />
            Workspace Expiry
          </span>
          <span className="font-mono font-medium">{formatRemainingLifetime(usage.remaining_seconds)}</span>
        </div>
      )}
    </div>
  );
};
