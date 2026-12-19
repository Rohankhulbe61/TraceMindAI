import React, { useEffect, useState } from 'react';
import { Clock, RefreshCw, XCircle } from 'lucide-react';
import type { AnalysisJob } from '../types/api';

function LiveTimer({ sinceIso }: { sinceIso: string }) {
  const [seconds, setSeconds] = useState(() =>
    Math.max(0, Math.floor((Date.now() - new Date(sinceIso).getTime()) / 1000))
  );
  useEffect(() => {
    const t = window.setInterval(() => {
      setSeconds(Math.max(0, Math.floor((Date.now() - new Date(sinceIso).getTime()) / 1000)));
    }, 1000);
    return () => window.clearInterval(t);
  }, [sinceIso]);
  return <>{seconds}s</>;
}

const STAGE_DESCRIPTIONS: Record<string, string> = {
  QUEUED: 'Waiting for available ML worker capacity...',
  STARTING: 'Initializing investigation pipeline...',
  ANALYZING_PIPELINE:
    'Running NLP entity extraction, MiniLM embeddings, ChronoTrace, EvidenceX & gap detection...',
};

export const AnalysisQueueBanner: React.FC<{
  job: AnalysisJob | null;
  onCancel?: () => void;
}> = ({ job, onCancel }) => {
  if (!job) return null;
  if (job.status !== 'QUEUED' && job.status !== 'RUNNING') return null;

  const isQueued = job.status === 'QUEUED';
  const since = job.started_at || job.created_at;

  return (
    <div
      className="rounded-xl p-3.5 tm-surface flex flex-wrap items-center justify-between gap-3 text-xs"
      style={{ borderColor: 'var(--accent-primary-border)' }}
      role="status"
      aria-live="polite"
    >
      <div className="flex items-center gap-2.5 min-w-0">
        {isQueued ? (
          <Clock className="w-4 h-4 shrink-0" style={{ color: 'var(--status-warning)' }} />
        ) : (
          <RefreshCw className="w-4 h-4 shrink-0 animate-spin" style={{ color: 'var(--accent-primary)' }} />
        )}
        <div className="min-w-0">
          <div className="font-semibold flex flex-wrap items-center gap-2">
            <span>
              {isQueued
                ? 'Your investigation has been queued for analysis.'
                : 'ML Analysis Running'}
            </span>
            {isQueued && job.queue_position !== null && (
              <span className="px-2 py-0.5 rounded-full text-[10.5px] font-mono tm-pill-warm">
                Queue #{job.queue_position}
              </span>
            )}
            <span className="font-mono text-[10.5px]" style={{ color: 'var(--text-muted)' }}>
              {job.stage}
            </span>
          </div>
          <div className="text-[11px] mt-0.5 truncate" style={{ color: 'var(--text-secondary)' }}>
            {STAGE_DESCRIPTIONS[job.stage] || 'Processing investigation evidence...'}
          </div>
        </div>
      </div>

      <div className="flex items-center gap-3 shrink-0">
        <span className="font-mono tabular-nums text-[11.5px]" style={{ color: 'var(--text-secondary)' }}>
          {isQueued ? 'Waiting: ' : 'Elapsed: '}
          <LiveTimer sinceIso={since} />
        </span>

        {isQueued && onCancel && (
          <button
            type="button"
            onClick={onCancel}
            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-[11px] font-medium tm-btn-glass cursor-pointer"
          >
            <XCircle className="w-3.5 h-3.5" />
            Cancel
          </button>
        )}
      </div>
    </div>
  );
};
