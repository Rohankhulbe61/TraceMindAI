import { apiTime } from '../lib/apiTime';
import React, { useCallback, useEffect, useState } from 'react';
import { BookOpen, RefreshCw, Save, ShieldCheck, AlertTriangle } from 'lucide-react';
import { api } from '../api/client';
import { useWorkspace } from '../context/WorkspaceContext';
import { StatusBadge } from '../components/StatusBadge';
import type { InvestigationNarrative, ReadinessAssessment } from '../types/api';

export const NarrativeBuilderPage: React.FC = () => {
  const { activeInvestigationId, notify } = useWorkspace();
  const [narrative, setNarrative] = useState<InvestigationNarrative | null>(null);
  const [readiness, setReadiness] = useState<ReadinessAssessment | null>(null);
  const [editedSummary, setEditedSummary] = useState('');
  const [reviewerNotes, setReviewerNotes] = useState('');
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);

  const loadData = useCallback(async () => {
    if (!activeInvestigationId) {
      setNarrative(null);
      setReadiness(null);
      return;
    }
    setLoading(true);
    try {
      const [nar, rdy] = await Promise.all([
        api.getNarrative(activeInvestigationId),
        api.getReadiness(activeInvestigationId),
      ]);
      setNarrative(nar);
      setReadiness(rdy);
      setEditedSummary(nar.edited_summary || '');
      setReviewerNotes(nar.reviewer_notes || '');
    } catch (err) {
      notify('error', `Failed to load narrative: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setLoading(false);
    }
  }, [activeInvestigationId, notify]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const handleSave = async () => {
    if (!activeInvestigationId) return;
    setSaving(true);
    try {
      const updated = await api.updateNarrative(activeInvestigationId, {
        edited_summary: editedSummary,
        reviewer_notes: reviewerNotes,
      });
      setNarrative(updated);
      notify('success', 'Saved narrative edits and review notes (original evidence remains unaltered).');
    } catch (err) {
      notify('error', `Save failed: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setSaving(false);
    }
  };

  const handleRegenerate = async () => {
    if (!activeInvestigationId) return;
    setSaving(true);
    try {
      const regenerated = await api.regenerateNarrative(activeInvestigationId);
      setNarrative(regenerated);
      setEditedSummary(regenerated.edited_summary || '');
      notify('success', 'Regenerated source-linked investigative narrative from analyzed records.');
    } catch (err) {
      notify('error', `Regeneration failed: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setSaving(false);
    }
  };

  const questions = narrative?.sections_json.key_cited_records
    ? (narrative.facts_vs_correlations_json.unresolved_gaps ?? []).map(gap => ({ type: String(gap.severity), question: String(gap.title) }))
    : narrative?.sections_json.unresolved_questions ?? [];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Investigation Narrative Builder & Readiness</h1>
          <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
            Evidence-linked investigative summary strictly separating Observed Facts, Algorithmic Correlations, Hypotheses, and Unresolved Gaps.
          </p>
        </div>

        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={handleRegenerate}
            disabled={!activeInvestigationId || saving}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-md text-xs font-medium tm-btn-glass cursor-pointer disabled:opacity-50"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            Regenerate Draft
          </button>
          <button
            type="button"
            onClick={handleSave}
            disabled={!activeInvestigationId || saving}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-md text-xs font-semibold cursor-pointer disabled:opacity-50 tm-btn-champagne"
          >
            <Save className="w-3.5 h-3.5" />
            Save Narrative & Notes
          </button>
        </div>
      </div>

      {/* Readiness Assessment Card */}
      {readiness && (
        <div className="rounded-lg p-5 space-y-3 tm-surface">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-sm font-semibold">
              <ShieldCheck className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
              Investigation Readiness Assessment: {readiness.readiness_label}
            </div>
            <div className="flex items-center gap-2">
              <span className="font-mono text-xs px-2 py-0.5 rounded tm-elevated">{readiness.readiness_score}/100</span>
              <StatusBadge value={readiness.readiness_level} />
            </div>
          </div>
          {readiness.capped_by && <p className="text-xs">Capped by {readiness.capped_by}. Uncapped rating — {readiness.uncapped_level?.toLowerCase().replaceAll('_', ' ')}.</p>}
          <p className="text-xs" style={{ color: 'var(--text-secondary)' }}>{readiness.explanation}</p>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5 text-xs">
            {Object.entries(readiness.factors_json).filter(([k]) => k !== 'uncapped_level_index').map(([k, v]) => (
              <div key={k} className="p-2.5 rounded tm-elevated">
                <div className="text-[11px] truncate" style={{ color: 'var(--text-muted)' }}>{k.replace(/_/g, ' ')}</div>
                <div className="font-bold text-sm tabular-nums mt-0.5">{v}</div>
              </div>
            ))}
          </div>
        </div>
      )}

      {loading ? (
        <div className="rounded-lg p-8 text-center text-sm tm-surface" style={{ color: 'var(--text-secondary)' }}>
          Building source-cited investigative narrative...
        </div>
      ) : !narrative ? (
        <div className="rounded-lg p-8 text-center text-sm tm-surface" style={{ color: 'var(--text-muted)' }}>
          Select an investigation and run AI analysis to generate the narrative builder.
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          {/* Editable Investigator Narrative & Notes */}
          <div className="lg:col-span-7 space-y-4">
            <div className="rounded-lg p-4 space-y-2.5 tm-surface">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold flex items-center gap-2">
                  <BookOpen className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
                  Editable Investigative Narrative (Original Evidence Unaltered)
                </h2>
                <span className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                  Updated: {apiTime(narrative.updated_at).toLocaleString(undefined, { timeZoneName: 'short' })}
                </span>
              </div>
              {narrative.sections_json.event_totals && (
                <div className="flex flex-wrap gap-2 text-xs">
                  <strong>{narrative.sections_json.stages?.length ?? 0} stages</strong>
                  {Object.entries(narrative.sections_json.event_totals).map(([category, count]) => (
                    <span className="tm-elevated px-2 rounded" key={category}>{count} {category.toLowerCase().replaceAll('_', ' ')} events</span>
                  ))}
                </div>
              )}
              <textarea
                rows={16}
                value={editedSummary}
                onChange={(e) => setEditedSummary(e.target.value)}
                className="w-full p-3 text-xs font-mono rounded-md tm-input leading-relaxed"
                aria-label="Editable investigative narrative"
              />
            </div>

            {narrative.sections_json.key_cited_records?.length ? (
              <details className="rounded-lg p-4 tm-surface text-xs">
                <summary className="cursor-pointer">Key cited records ({narrative.sections_json.key_cited_records.length})</summary>
                {narrative.sections_json.key_cited_records.map((record, index) => (
                  <p key={index} className="mt-2 break-words"><strong>{record.event_id}</strong> {record.excerpt}</p>
                ))}
              </details>
            ) : null}
            <div className="rounded-lg p-4 space-y-2 tm-surface">
              <h3 className="text-xs font-semibold">Investigator Review Notes & Open Caveats</h3>
              <textarea
                rows={4}
                value={reviewerNotes}
                onChange={(e) => setReviewerNotes(e.target.value)}
                placeholder="Add supervisory review caveats, missing record requests, or corroboration tasks..."
                className="w-full p-2.5 text-xs rounded-md tm-input"
                aria-label="Investigator review notes"
              />
            </div>
          </div>

          {/* Epistemic Separation Sidebar */}
          <div className="lg:col-span-5 space-y-4">
            <div className="rounded-lg p-4 space-y-3 tm-surface max-h-[650px] overflow-y-auto">
              <h2 className="text-sm font-semibold border-b pb-2" style={{ borderColor: 'var(--border-subtle)' }}>
                Epistemic Breakdown (Facts vs Correlations vs Gaps)
              </h2>

              <div className="space-y-1.5">
                <div className="text-xs font-semibold" style={{ color: 'var(--status-verified)' }}>
                  1. Observed Facts ({narrative.facts_vs_correlations_json.observed_facts?.length || 0})
                </div>
                {(narrative.facts_vs_correlations_json.observed_facts || []).map((item, i) => (
                  <div key={i} className="p-2 rounded tm-elevated text-[11px]">
                    <div className="font-semibold">{String(item.source || item.title || '')}</div>
                    <p style={{ color: 'var(--text-secondary)' }}>{String(item.statement || item.label || item.id || '')}</p>
                  </div>
                ))}
              </div>

              <div className="space-y-1.5">
                <div className="text-xs font-semibold" style={{ color: 'var(--accent-primary)' }}>
                  2. Algorithmic Correlations ({narrative.facts_vs_correlations_json.algorithmic_correlations?.length || 0})
                </div>
                {(narrative.facts_vs_correlations_json.algorithmic_correlations || []).map((item, i) => (
                  <div key={i} className="p-2 rounded tm-elevated text-[11px]">
                    <div className="font-semibold">{String(item.title || '')}</div>
                    <p style={{ color: 'var(--text-secondary)' }}>{String(item.statement || item.label || item.id || '')}</p>
                  </div>
                ))}
              </div>

              <div className="space-y-1.5">
                <div className="text-xs font-semibold flex items-center gap-1" style={{ color: 'var(--status-warning)' }}>
                  <AlertTriangle className="w-3.5 h-3.5" />
                  3. Unresolved Gaps & Open Questions ({questions.length})
                </div>
                {questions.map((q, i) => (
                  <div key={i} className="p-2 rounded tm-elevated text-[11px]">
                    <span className="font-mono opacity-75">[{q.type}]</span> {q.question}
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
