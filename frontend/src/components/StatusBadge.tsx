import React from 'react';

type Tone = 'verified' | 'warning' | 'critical' | 'info' | 'neutral';

const VALUE_TONES: Record<string, Tone> = {
  ACCEPTED: 'verified',
  VALID: 'verified',
  ACTIVE: 'verified',
  PROCESSED: 'verified',
  EXTRACTED: 'verified',
  LOCAL: 'verified',
  VERIFIED: 'verified',
  CONFIRMED: 'verified',
  RESOLVED: 'verified',
  READY_FOR_REVIEW: 'verified',

  PENDING: 'warning',
  NEW: 'warning',
  DISCREPANCY_FLAGGED: 'warning',
  INVESTIGATIVE_HYPOTHESIS: 'warning',
  HIGH: 'warning',
  PARTIAL: 'warning',
  REVIEW_RECOMMENDED: 'warning',
  EVIDENCE_GAP: 'warning',

  REJECTED: 'critical',
  FAILED: 'critical',
  SIGNIFICANT_EVIDENCE_GAPS: 'critical',
  MODIFIED: 'critical',
  CONSISTENCY_FINDING: 'critical',

  CORRELATED_FINDING: 'info',
  MEDIUM: 'info',
  CLOUD: 'info',
  UNDER_REVIEW: 'info',
  EXPLAINED: 'info',
  ENTITY_CANDIDATE: 'info',

  INCONCLUSIVE: 'neutral',
  OBSERVED_FACT: 'neutral',
  MISSING_TIMESTAMP: 'neutral',
  LOW: 'neutral',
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
  const tone = VALUE_TONES[value] || 'neutral';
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
