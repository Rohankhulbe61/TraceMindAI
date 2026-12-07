import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Search,
  FolderPlus,
  Upload,
  Clock,
  Scale,
  FileSpreadsheet,
  Settings,
  Sun,
  Moon,
  Network,
  CheckSquare,
  X,
} from 'lucide-react';
import { api } from '../api/client';
import { useTheme } from '../contexts/ThemeContext';
import { useWorkspace } from '../context/WorkspaceContext';
import type { GlobalSearchHit } from '../types/api';

export const CommandPalette: React.FC = () => {
  const {
    commandPaletteOpen,
    setCommandPaletteOpen,
    setActiveInvestigationId,
  } = useWorkspace();
  const { resolvedTheme, setThemePreference } = useTheme();
  const navigate = useNavigate();

  const [query, setQuery] = useState('');
  const [hits, setHits] = useState<GlobalSearchHit[]>([]);
  const [searching, setSearching] = useState(false);

  useEffect(() => {
    if (!commandPaletteOpen) {
      setQuery('');
      setHits([]);
      return;
    }
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setCommandPaletteOpen(false);
    };
    window.addEventListener('keydown', onEsc);
    return () => window.removeEventListener('keydown', onEsc);
  }, [commandPaletteOpen, setCommandPaletteOpen]);

  useEffect(() => {
    const trimmed = query.trim();
    if (!commandPaletteOpen || trimmed.length < 2) {
      setHits([]);
      return;
    }
    const timer = setTimeout(() => {
      setSearching(true);
      api
        .globalSearch(trimmed)
        .then((res) => setHits(res.hits))
        .catch(() => setHits([]))
        .finally(() => setSearching(false));
    }, 200);
    return () => clearTimeout(timer);
  }, [commandPaletteOpen, query]);

  if (!commandPaletteOpen) return null;

  const actions = [
    { label: 'Create New Investigation', icon: FolderPlus, run: () => navigate('/investigations') },
    { label: 'Upload Evidence', icon: Upload, run: () => navigate('/evidence') },
    { label: 'Open Evidence Intelligence', icon: Network, run: () => navigate('/intelligence') },
    { label: 'Open ChronoTrace Timeline', icon: Clock, run: () => navigate('/chronotrace') },
    { label: 'Open EvidenceX Consistency', icon: Scale, run: () => navigate('/evidencex') },
    { label: 'Open Verification Centre', icon: CheckSquare, run: () => navigate('/verification') },
    { label: 'Open Reports & PDF Export', icon: FileSpreadsheet, run: () => navigate('/reports') },
    {
      label: `Switch Theme to ${resolvedTheme === 'dark' ? 'Light' : 'Dark'}`,
      icon: resolvedTheme === 'dark' ? Sun : Moon,
      run: () => setThemePreference(resolvedTheme === 'dark' ? 'light' : 'dark'),
    },
    { label: 'Open Workspace Settings', icon: Settings, run: () => navigate('/settings') },
  ].filter((a) => !query.trim() || a.label.toLowerCase().includes(query.toLowerCase()));

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center pt-[12vh] px-4 bg-black/55 backdrop-blur-xs"
      onClick={() => setCommandPaletteOpen(false)}
    >
      <div
        className="w-full max-w-xl rounded-xl overflow-hidden tm-glass"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-4 py-3 border-b flex items-center gap-3" style={{ borderColor: 'var(--border-subtle)' }}>
          <Search className="w-4 h-4 shrink-0" style={{ color: 'var(--accent-primary)' }} />
          <input
            autoFocus
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search investigations, files, TXN IDs, entities, or jump to action..."
            className="flex-1 bg-transparent text-sm focus:outline-none"
            style={{ color: 'var(--text-primary)' }}
          />
          <button
            type="button"
            onClick={() => setCommandPaletteOpen(false)}
            className="p-1 opacity-70 hover:opacity-100"
            aria-label="Close command palette"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="max-h-96 overflow-y-auto p-2 space-y-3">
          {searching && (
            <div className="px-3 py-2 text-xs" style={{ color: 'var(--text-muted)' }}>
              Searching workspace records...
            </div>
          )}

          {hits.length > 0 && (
            <div>
              <div className="px-3 py-1 text-[10px] font-semibold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
                Workspace Search Results
              </div>
              {hits.map((hit) => (
                <button
                  key={`${hit.category}-${hit.id}`}
                  type="button"
                  onClick={() => {
                    setActiveInvestigationId(hit.investigation_id);
                    setCommandPaletteOpen(false);
                    navigate(hit.route);
                  }}
                  className="w-full text-left px-3 py-2 rounded-md flex items-center justify-between gap-3 text-xs cursor-pointer hover:opacity-90"
                  style={{ backgroundColor: 'var(--bg-elevated)', marginBottom: '4px' }}
                >
                  <div className="min-w-0">
                    <div className="font-medium truncate">{hit.title}</div>
                    <div className="text-[11px] truncate" style={{ color: 'var(--text-secondary)' }}>
                      {hit.subtitle}
                    </div>
                  </div>
                  <span
                    className="text-[10px] font-mono px-1.5 py-0.5 rounded shrink-0"
                    style={{ backgroundColor: 'var(--status-info-bg)', color: 'var(--status-info)' }}
                  >
                    {hit.category}
                  </span>
                </button>
              ))}
            </div>
          )}

          <div>
            <div className="px-3 py-1 text-[10px] font-semibold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
              Quick Commands
            </div>
            {actions.map((act) => {
              const Icon = act.icon;
              return (
                <button
                  key={act.label}
                  type="button"
                  onClick={() => {
                    act.run();
                    setCommandPaletteOpen(false);
                  }}
                  className="w-full text-left px-3 py-2 rounded-md flex items-center gap-2.5 text-xs font-medium cursor-pointer hover:opacity-90"
                  style={{ color: 'var(--text-primary)' }}
                >
                  <Icon className="w-3.5 h-3.5" style={{ color: 'var(--accent-secondary)' }} />
                  {act.label}
                </button>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
};
