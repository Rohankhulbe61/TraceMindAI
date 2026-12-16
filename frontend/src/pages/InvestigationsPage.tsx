import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { FolderPlus, Archive, FolderOpen, Trash2, Check } from 'lucide-react';
import { api } from '../api/client';
import { useWorkspace } from '../context/WorkspaceContext';
import { StatusBadge } from '../components/StatusBadge';

export const InvestigationsPage: React.FC = () => {
  const {
    investigations,
    activeInvestigationId,
    setActiveInvestigationId,
    refreshInvestigations,
    notify,
  } = useWorkspace();
  const navigate = useNavigate();

  const [customId, setCustomId] = useState('');
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [notes, setNotes] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [statusFilter, setStatusFilter] = useState<'ALL' | 'ACTIVE' | 'ARCHIVED'>('ALL');

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim()) {
      notify('warning', 'Investigation title is required.');
      return;
    }
    setSubmitting(true);
    const normalizedId = customId.trim().replace(/\s+/g, '-');
    try {
      const created = await api.createInvestigation({
        id: normalizedId || undefined,
        title: title.trim(),
        description: description.trim(),
        notes: notes.trim(),
      });
      await refreshInvestigations();
      setActiveInvestigationId(created.id);
      setCustomId('');
      setTitle('');
      setDescription('');
      setNotes('');
      notify('success', `Investigation ${created.id} created.`);
    } catch (err) {
      notify('error', `Create failed: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setSubmitting(false);
    }
  };

  const handleArchiveToggle = async (id: string, currentStatus: 'ACTIVE' | 'ARCHIVED') => {
    const next = currentStatus === 'ACTIVE' ? 'ARCHIVED' : 'ACTIVE';
    try {
      await api.updateInvestigation(id, { status: next });
      await refreshInvestigations();
      notify('info', `Investigation ${id} marked ${next}.`);
    } catch (err) {
      notify('error', `Update failed: ${err instanceof Error ? err.message : 'Error'}`);
    }
  };

  const handleDelete = async (id: string) => {
    if (typeof window !== 'undefined' && !window.confirm(`Delete investigation ${id} and all its extracted records?`)) {
      return;
    }
    try {
      await api.deleteInvestigation(id);
      await refreshInvestigations();
      notify('info', `Investigation ${id} deleted.`);
    } catch (err) {
      notify('error', `Delete failed: ${err instanceof Error ? err.message : 'Error'}`);
    }
  };

  const filtered = investigations.filter((inv) =>
    statusFilter === 'ALL' ? true : inv.status === statusFilter
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Investigations</h1>
          <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
            Personal cybercrime case workspaces. Evidence files and findings remain strictly isolated to your UID.
          </p>
        </div>
        <div className="flex gap-1.5 rounded-md p-1 text-xs tm-surface">
          {(['ALL', 'ACTIVE', 'ARCHIVED'] as const).map((s) => (
            <button
              key={s}
              onClick={() => setStatusFilter(s)}
              className="px-2.5 py-1 rounded font-medium cursor-pointer"
              style={{
                backgroundColor: statusFilter === s ? 'var(--accent-primary)' : 'transparent',
                color: statusFilter === s ? 'var(--accent-primary-contrast)' : 'var(--text-secondary)',
              }}
            >
              {s}
            </button>
          ))}
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <form onSubmit={handleCreate} className="lg:col-span-4 rounded-lg p-5 space-y-4 h-fit tm-surface">
          <div className="flex items-center gap-2 text-sm font-semibold">
            <FolderPlus className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
            Create New Investigation
          </div>

          <div>
            <label className="block text-xs font-medium mb-1" style={{ color: 'var(--text-secondary)' }}>
              Investigation ID (optional)
            </label>
            <input
              type="text"
              value={customId}
              onChange={(e) => setCustomId(e.target.value)}
              placeholder="e.g. INV-2026-042"
              className="w-full px-3 py-2 text-sm rounded-md font-mono tm-input"
            />
            <p className="text-[11px] mt-1" style={{ color: 'var(--text-muted)' }}>
              Letters, digits, hyphens, and underscores only (spaces become hyphens).
            </p>
          </div>

          <div>
            <label className="block text-xs font-medium mb-1" style={{ color: 'var(--text-secondary)' }}>
              Investigation Title *
            </label>
            <input
              type="text"
              required
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. Unauthorized Wire Transfer Inquiry"
              className="w-full px-3 py-2 text-sm rounded-md tm-input"
            />
          </div>

          <div>
            <label className="block text-xs font-medium mb-1" style={{ color: 'var(--text-secondary)' }}>
              Description
            </label>
            <textarea
              rows={3}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Scope, involved channels, and initial incident brief..."
              className="w-full px-3 py-2 text-sm rounded-md tm-input"
            />
          </div>

          <div>
            <label className="block text-xs font-medium mb-1" style={{ color: 'var(--text-secondary)' }}>
              Investigator Notes
            </label>
            <textarea
              rows={2}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Initial custody or review notes..."
              className="w-full px-3 py-2 text-sm rounded-md tm-input"
            />
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="w-full py-2 px-4 rounded-md text-sm font-semibold cursor-pointer disabled:opacity-50 tm-btn-champagne"
          >
            {submitting ? 'Creating...' : 'Create Investigation'}
          </button>
        </form>

        <div className="lg:col-span-8 space-y-3">
          {filtered.map((inv) => {
            const isActive = inv.id === activeInvestigationId;
            return (
              <div
                key={inv.id}
                className="rounded-lg p-5 tm-surface"
                style={{
                  borderColor: isActive ? 'var(--accent-secondary)' : 'var(--border-subtle)',
                }}
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-semibold px-2 py-0.5 rounded tm-elevated">
                        {inv.id}
                      </span>
                      <StatusBadge value={inv.status} />
                      {inv.is_demo && (
                        <span
                          className="text-[11px] font-semibold px-2 py-0.5 rounded"
                          style={{
                            backgroundColor: 'var(--status-warning-bg)',
                            color: 'var(--status-warning)',
                            border: '1px solid var(--status-warning-border)',
                          }}
                        >
                          SYNTHETIC DEMONSTRATION DATA
                        </span>
                      )}
                      {isActive && (
                        <span className="inline-flex items-center gap-1 text-[11px] font-semibold" style={{ color: 'var(--accent-secondary)' }}>
                          <Check className="w-3 h-3" /> Active Case
                        </span>
                      )}
                    </div>
                    <h3 className="text-base font-semibold mt-1.5">{inv.title}</h3>
                    {inv.description && (
                      <p className="text-xs mt-1 leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                        {inv.description}
                      </p>
                    )}
                    {inv.notes && (
                      <p className="text-xs mt-1.5 italic" style={{ color: 'var(--text-muted)' }}>
                        Notes: {inv.notes}
                      </p>
                    )}
                    <div className="flex flex-wrap gap-4 mt-3 text-xs tabular-nums" style={{ color: 'var(--text-secondary)' }}>
                      <span>Evidence Files: <strong style={{ color: 'var(--text-primary)' }}>{inv.evidence_count}</strong></span>
                      <span>Records: <strong style={{ color: 'var(--text-primary)' }}>{inv.record_count}</strong></span>
                      <span>ECVE Findings: <strong style={{ color: 'var(--text-primary)' }}>{inv.finding_count}</strong></span>
                      <span>Pending Review: <strong style={{ color: 'var(--status-warning)' }}>{inv.pending_review_count}</strong></span>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      onClick={() => {
                        setActiveInvestigationId(inv.id);
                        navigate('/evidence');
                      }}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded text-xs font-semibold cursor-pointer tm-btn-champagne"
                    >
                      <FolderOpen className="w-3.5 h-3.5" />
                      Open Case
                    </button>
                    <button
                      onClick={() => void handleArchiveToggle(inv.id, inv.status)}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded text-xs font-medium tm-btn-glass cursor-pointer"
                    >
                      <Archive className="w-3.5 h-3.5" />
                      {inv.status === 'ACTIVE' ? 'Archive' : 'Restore'}
                    </button>
                    <button
                      onClick={() => void handleDelete(inv.id)}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded text-xs font-medium cursor-pointer"
                      style={{ color: 'var(--status-critical)' }}
                      aria-label={`Delete ${inv.id}`}
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
          {filtered.length === 0 && (
            <div className="rounded-lg p-10 text-center text-sm tm-surface" style={{ color: 'var(--text-muted)' }}>
              No investigations match the selected filter.
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
