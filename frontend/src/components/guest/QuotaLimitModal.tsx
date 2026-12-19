import React from 'react';
import { AlertTriangle, Clock, ShieldCheck, X } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';

function formatResetText(resetAt?: string | null, retryAfterSeconds?: number): string | null {
  if (resetAt) {
    const diffSec = Math.max(1, Math.ceil((new Date(resetAt).getTime() - Date.now()) / 1000));
    if (diffSec < 120) return `in about ${diffSec} seconds`;
    const mins = Math.ceil(diffSec / 60);
    if (mins < 120) return `in ${mins} minute(s)`;
    const hrs = Math.ceil(mins / 60);
    return `in approximately ${hrs} hour(s)`;
  }
  if (retryAfterSeconds && retryAfterSeconds > 0) {
    if (retryAfterSeconds < 120) return `in ${retryAfterSeconds} seconds`;
    return `in ${Math.ceil(retryAfterSeconds / 60)} minute(s)`;
  }
  return null;
}

export const QuotaLimitModal: React.FC = () => {
  const { quotaErrorModal, clearQuotaErrorModal } = useAuth();
  if (!quotaErrorModal) return null;

  const resetPhrase = formatResetText(quotaErrorModal.resetAt, quotaErrorModal.retryAfterSeconds);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 backdrop-blur-xs"
      style={{ backgroundColor: 'var(--scrim-bg)' }}
      role="dialog"
      aria-modal="true"
      aria-labelledby="quota-modal-title"
    >
      <div className="w-full max-w-md rounded-2xl p-6 glass-readable space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-3">
            <div
              className="w-10 h-10 rounded-xl flex items-center justify-center shrink-0"
              style={{
                backgroundColor: 'var(--status-warning-bg)',
                border: '1px solid var(--status-warning-border)',
                color: 'var(--status-warning)',
              }}
            >
              <AlertTriangle className="w-5 h-5" />
            </div>
            <div>
              <h2 id="quota-modal-title" className="text-base font-semibold tracking-tight">
                Workspace Resource Limit Reached
              </h2>
              <p className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                {quotaErrorModal.quotaType ? `Quota: ${quotaErrorModal.quotaType}` : 'Cloud resource safeguard'}
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={clearQuotaErrorModal}
            className="p-1.5 rounded-lg hover:bg-[var(--bg-hover)] cursor-pointer"
            aria-label="Close quota notice"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <p className="text-xs leading-relaxed" style={{ color: 'var(--text-primary)' }}>
          {quotaErrorModal.message}
        </p>

        {resetPhrase && (
          <div
            className="rounded-xl p-3 text-xs flex items-center gap-2"
            style={{
              backgroundColor: 'var(--glass-secondary)',
              border: '1px solid var(--border-subtle)',
            }}
          >
            <Clock className="w-4 h-4 shrink-0" style={{ color: 'var(--accent-primary)' }} />
            <span>
              Capacity resets <strong>{resetPhrase}</strong>.
            </span>
          </div>
        )}

        <div
          className="rounded-xl p-3 text-xs flex items-start gap-2"
          style={{
            backgroundColor: 'var(--status-verified-bg)',
            border: '1px solid var(--status-verified-border)',
            color: 'var(--status-verified)',
          }}
        >
          <ShieldCheck className="w-4 h-4 shrink-0 mt-0.5" />
          <span>
            You can continue exploring your existing investigation results, ChronoTrace timelines, EvidenceX
            graphs, verification findings, and generated reports without interruption.
          </span>
        </div>

        <div className="flex justify-end pt-1">
          <button
            type="button"
            onClick={clearQuotaErrorModal}
            className="px-4 py-2 rounded-xl text-xs font-semibold tm-btn-champagne cursor-pointer"
          >
            Continue Exploring Workspace
          </button>
        </div>
      </div>
    </div>
  );
};
