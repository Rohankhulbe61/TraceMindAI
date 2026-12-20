import React from 'react';

type Tone = 'verified' | 'warning' | 'critical' | 'info' | 'neutral';

const VALUE_TONES: Record<string, Tone> = {
  // Operational / Healthy / Low Severity / Verified
  OPERATIONAL: 'verified',
  HEALTHY: 'verified',
  ACCEPTED: 'verified',
  VALID: 'verified',
  ACTIVE: 'verified',
  PROCESSED: 'verified',
  EXTRACTED: 'verified',
  LOCAL: 'verified',
  VERIFIED: 'verified',
  CORRECTED: 'verified',
  RESOLVED_BY_CORRECTION: 'verified',
  CONFIRMED: 'verified',
  RESOLVED: 'verified',
  READY_FOR_REVIEW: 'verified',
  LOW: 'verified',

  // Medium Severity / Degraded / Warning / Active Attention
  MEDIUM: 'warning',
  DEGRADED: 'warning',
  STANDBY: 'warning',
  ATTENTION: 'warning',
  DISCREPANCY_FLAGGED: 'warning',
  INVESTIGATIVE_HYPOTHESIS: 'warning',
  PARTIAL: 'warning',
  SKIPPED: 'warning',
  DUPLICATE: 'warning',
  REVIEW_RECOMMENDED: 'warning',
  EVIDENCE_GAP: 'warning',
  UNDER_REVIEW: 'warning',

  // Critical / High Severity / Offline / Rejected
  CRITICAL: 'critical',
  HIGH: 'critical',
  OFFLINE: 'critical',
  UNREACHABLE: 'critical',
  REJECTED: 'critical',
  FAILED: 'critical',
  SIGNIFICANT_EVIDENCE_GAPS: 'critical',
  MODIFIED: 'critical',
  CONSISTENCY_FINDING: 'critical',

  // Neutral / Pending Review / Unknown / Informational
  PENDING: 'neutral',
  NEW: 'neutral',
  INCONCLUSIVE: 'neutral',
  UNKNOWN: 'neutral',
  NOT_CHECKED: 'neutral',
  OBSERVED_FACT: 'neutral',
  CORRELATED_FINDING: 'info',
  MISSING_TIMESTAMP: 'neutral',
  CLOUD: 'info',
  CONTAINER: 'info',
  CONTAINER_PRESERVED: 'info',
  EXPLAINED: 'info',
  ENTITY_CANDIDATE: 'info',
  ARCHIVED: 'neutral',
};

const TONE_VARS: Record<Tone, { bg: string; fg: string; border: string }> = {
  verified: {
    bg: 'var(--status-verified-bg)',
    fg: 'var(--status-verified)',
    border: 'var(--status-verified-border)',
  },
  warning: {
    bg: 'var(--status-warning-bg)',
    fg: 'var(--status-warning)',
    border: 'var(--status-warning-border)',
  },
  critical: {
    bg: 'var(--status-critical-bg)',
    fg: 'var(--status-critical)',
    border: 'var(--status-critical-border)',
  },
  info: {
    bg: 'var(--status-info-bg)',
    fg: 'var(--status-info)',
    border: 'var(--status-info-border)',
  },
  neutral: {
    bg: 'var(--status-neutral-bg)',
    fg: 'var(--status-neutral)',
    border: 'var(--status-neutral-border)',
  },
};

export const StatusBadge: React.FC<{ value: string; label?: string }> = ({ value, label }) => {
  const tone = VALUE_TONES[value.toUpperCase()] || 'neutral';
  const colors = TONE_VARS[tone];
  const display = label || value.replace(/_/g, ' ');
  return (
    <span
      style={{
        backgroundColor: colors.bg,
        color: colors.fg,
        border: `1px solid ${colors.border}`,
      }}
      className="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-medium whitespace-nowrap"
    >
      {display}
    </span>
  );
};
