import React, { useState } from 'react';
import { AlertCircle, Shield, X } from 'lucide-react';

interface GuestPrivacyModalProps {
  open: boolean;
  onAcknowledge: () => Promise<void>;
  onCancel: () => void;
}

export const GuestPrivacyModal: React.FC<GuestPrivacyModalProps> = ({
  open,
  onAcknowledge,
  onCancel,
}) => {
  const [submitting, setSubmitting] = useState(false);

  if (!open) return null;

  const handleConfirm = async () => {
    setSubmitting(true);
    try {
      await onAcknowledge();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 backdrop-blur-xs"
      style={{ backgroundColor: 'var(--scrim-bg)' }}
      role="dialog"
      aria-modal="true"
      aria-labelledby="guest-privacy-title"
    >
      <div className="w-full max-w-lg rounded-2xl p-6 glass-readable space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl flex items-center justify-center shrink-0 tm-icon-tile-warm">
              <Shield className="w-5 h-5" style={{ color: 'var(--accent-primary)' }} />
            </div>
            <div>
              <h2 id="guest-privacy-title" className="text-base font-semibold tracking-tight">
                Guest Evidence Processing Notice
              </h2>
              <p className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                Required before your first guest evidence upload
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onCancel}
            className="p-1.5 rounded-lg hover:bg-[var(--bg-hover)] cursor-pointer"
            aria-label="Cancel upload"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div
          className="rounded-xl p-3.5 text-xs leading-relaxed"
          style={{
            backgroundColor: 'var(--accent-primary-soft)',
            border: '1px solid var(--accent-primary-border)',
          }}
        >
          TraceMind AI is an investigative assistance prototype. Guest evidence is temporarily stored and
          processed using cloud infrastructure. Please use synthetic or authorized test evidence only.
        </div>

        <ul className="space-y-2 text-xs leading-relaxed list-disc pl-5" style={{ color: 'var(--text-secondary)' }}>
          <li>Your guest workspace is isolated to your temporary anonymous session.</li>
          <li>Uploaded evidence, extracted records, and generated reports expire after 24 hours and are scheduled for automatic deletion.</li>
          <li>Do not submit sensitive personal data, confidential client files, or active real-world case evidence.</li>
          <li>TraceMind AI is not a certified forensic evidence vault or judicial chain-of-custody platform.</li>
        </ul>

        <div
          className="rounded-xl p-2.5 text-[11px] flex items-center gap-2"
          style={{ color: 'var(--text-muted)', backgroundColor: 'var(--glass-secondary)' }}
        >
          <AlertCircle className="w-3.5 h-3.5 shrink-0" />
          <span>By continuing, you confirm your test files are synthetic or appropriately authorized.</span>
        </div>

        <div className="flex flex-wrap justify-end gap-2.5 pt-1">
          <button
            type="button"
            onClick={onCancel}
            disabled={submitting}
            className="px-4 py-2 rounded-xl text-xs font-medium tm-btn-glass cursor-pointer"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={() => void handleConfirm()}
            disabled={submitting}
            className="px-4 py-2 rounded-xl text-xs font-semibold tm-btn-champagne cursor-pointer disabled:opacity-50"
          >
            {submitting ? 'Confirming...' : 'Acknowledge & Upload Evidence'}
          </button>
        </div>
      </div>
    </div>
  );
};
