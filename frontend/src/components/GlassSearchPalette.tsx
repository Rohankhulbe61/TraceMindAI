import React, { useEffect, useMemo, useRef, useState } from 'react';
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
  History,
  FolderOpen,
  FileText,
  UserCheck,
  AlertTriangle,
  CornerDownLeft,
} from 'lucide-react';
import { api } from '../api/client';
import { useTheme } from '../contexts/ThemeContext';
import { useWorkspace } from '../context/WorkspaceContext';
import type { GlobalSearchHit } from '../types/api';

const RECENT_STORAGE_KEY = 'tracemind_recent_searches';

const CATEGORY_LABELS: Record<GlobalSearchHit['category'], string> = {
  INVESTIGATION: 'Investigations',
  EVIDENCE: 'Evidence Records',
  ENTITY: 'Extracted Entities',
  FINDING: 'Findings',
  TIMELINE_EVENT: 'Timeline Events',
};

const CATEGORY_ICONS: Record<GlobalSearchHit['category'], React.ComponentType<{ className?: string; style?: React.CSSProperties }>> = {
  INVESTIGATION: FolderOpen,
  EVIDENCE: FileText,
  ENTITY: UserCheck,
  FINDING: AlertTriangle,
  TIMELINE_EVENT: Clock,
};

function loadRecentSearches(): string[] {
  try {
    const raw = localStorage.getItem(RECENT_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((x) => typeof x === 'string').slice(0, 5) : [];
  } catch {
    return [];
  }
}

function saveRecentSearch(q: string): string[] {
  const clean = q.trim();
  if (clean.length < 2) return loadRecentSearches();
  const prev = loadRecentSearches().filter((x) => x.toLowerCase() !== clean.toLowerCase());
  const next = [clean, ...prev].slice(0, 5);
  try {
    localStorage.setItem(RECENT_STORAGE_KEY, JSON.stringify(next));
  } catch {
    // Ignore storage quota restrictions
  }
  return next;
}

function HighlightMatch({ text, query }: { text: string; query: string }) {
  const trimmed = query.trim();
  if (!trimmed) return <>{text}</>;
  const escaped = trimmed.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const parts = text.split(new RegExp(`(${escaped})`, 'gi'));
  return (
    <>
      {parts.map((part, idx) =>
        part.toLowerCase() === trimmed.toLowerCase() ? (
          <mark
            key={idx}
            className="rounded px-0.5"
            style={{
              backgroundColor: 'rgba(212, 163, 115, 0.26)',
              color: 'var(--text-primary)',
            }}
          >
            {part}
          </mark>
        ) : (
          <React.Fragment key={idx}>{part}</React.Fragment>
        )
      )}
    </>
  );
}

interface SelectableEntry {
  key: string;
  run: () => void;
}

export const GlassSearchPalette: React.FC = () => {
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
  const [searchError, setSearchError] = useState('');
  const [recentSearches, setRecentSearches] = useState<string[]>([]);
  const [selectedIndex, setSelectedIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!commandPaletteOpen) {
      setQuery('');
      setHits([]);
      setSearchError('');
      setSelectedIndex(0);
      return;
    }
    setRecentSearches(loadRecentSearches());
    setTimeout(() => inputRef.current?.focus(), 10);
  }, [commandPaletteOpen]);

  useEffect(() => {
    const trimmed = query.trim();
    if (!commandPaletteOpen || trimmed.length < 2) {
      setHits([]);
      setSearchError('');
      return;
    }
    const timer = setTimeout(() => {
      setSearching(true);
      setSearchError('');
      api
        .globalSearch(trimmed)
        .then((res) => {
          setHits(res.hits);
          setSelectedIndex(0);
        })
        .catch(() => {
          setHits([]);
          setSearchError('Search temporarily unavailable.');
        })
        .finally(() => setSearching(false));
    }, 180);
    return () => clearTimeout(timer);
  }, [commandPaletteOpen, query]);

  const actions = useMemo(
    () =>
      [
        { id: 'cmd-inv', label: 'Create New Investigation', icon: FolderPlus, run: () => navigate('/investigations') },
        { id: 'cmd-up', label: 'Upload Evidence', icon: Upload, run: () => navigate('/evidence') },
        { id: 'cmd-core', label: 'Open TraceMind Core', icon: Network, run: () => navigate('/intelligence') },
        { id: 'cmd-chrono', label: 'Open ChronoTrace Timeline', icon: Clock, run: () => navigate('/chronotrace') },
        { id: 'cmd-evx', label: 'Open EvidenceX Consistency', icon: Scale, run: () => navigate('/evidencex') },
        { id: 'cmd-ecve', label: 'Open ECVE Verification Centre', icon: CheckSquare, run: () => navigate('/verification') },
        { id: 'cmd-rep', label: 'Open Reports & PDF Export', icon: FileSpreadsheet, run: () => navigate('/reports') },
        {
          id: 'cmd-theme',
          label: `Switch Theme to ${resolvedTheme === 'dark' ? 'Light' : 'Dark'}`,
          icon: resolvedTheme === 'dark' ? Sun : Moon,
          run: () => setThemePreference(resolvedTheme === 'dark' ? 'light' : 'dark'),
        },
        { id: 'cmd-set', label: 'Open Workspace Settings', icon: Settings, run: () => navigate('/settings') },
      ].filter((a) => !query.trim() || a.label.toLowerCase().includes(query.trim().toLowerCase())),
    [navigate, query, resolvedTheme, setThemePreference]
  );

  const groupedHits = useMemo(() => {
    const order: GlobalSearchHit['category'][] = [
      'INVESTIGATION',
      'EVIDENCE',
      'ENTITY',
      'FINDING',
      'TIMELINE_EVENT',
    ];
    return order
      .map((cat) => ({
        category: cat,
        label: CATEGORY_LABELS[cat],
        items: hits.filter((h) => h.category === cat),
      }))
      .filter((g) => g.items.length > 0);
  }, [hits]);

  const flatSelectable = useMemo<SelectableEntry[]>(() => {
    const list: SelectableEntry[] = [];
    if (!query.trim() && recentSearches.length > 0) {
      recentSearches.forEach((rq) => {
        list.push({
          key: `recent-${rq}`,
          run: () => setQuery(rq),
        });
      });
    }
    groupedHits.forEach((grp) => {
      grp.items.forEach((hit) => {
        list.push({
          key: `hit-${hit.category}-${hit.id}`,
          run: () => {
            setRecentSearches(saveRecentSearch(query));
            setActiveInvestigationId(hit.investigation_id);
            setCommandPaletteOpen(false);
            navigate(hit.route);
          },
        });
      });
    });
    actions.forEach((act) => {
      list.push({
        key: act.id,
        run: () => {
          act.run();
          setCommandPaletteOpen(false);
        },
      });
    });
    return list;
  }, [actions, groupedHits, navigate, query, recentSearches, setActiveInvestigationId, setCommandPaletteOpen]);

  useEffect(() => {
    if (selectedIndex >= flatSelectable.length) {
      setSelectedIndex(Math.max(0, flatSelectable.length - 1));
    }
  }, [flatSelectable.length, selectedIndex]);

  useEffect(() => {
    if (!commandPaletteOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        setCommandPaletteOpen(false);
      } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        setSelectedIndex((idx) => (flatSelectable.length > 0 ? (idx + 1) % flatSelectable.length : 0));
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setSelectedIndex((idx) =>
          flatSelectable.length > 0 ? (idx - 1 + flatSelectable.length) % flatSelectable.length : 0
        );
      } else if (e.key === 'Enter') {
        if (flatSelectable[selectedIndex]) {
          e.preventDefault();
          flatSelectable[selectedIndex].run();
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [commandPaletteOpen, flatSelectable, selectedIndex, setCommandPaletteOpen]);

  if (!commandPaletteOpen) return null;

  let runningRowIdx = 0;

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center pt-14 sm:pt-20 px-4"
      style={{
        backgroundColor: 'rgba(9, 9, 9, 0.42)',
        backdropFilter: 'blur(3px)',
        WebkitBackdropFilter: 'blur(3px)',
      }}
      onClick={() => setCommandPaletteOpen(false)}
      role="dialog"
      aria-modal="true"
      aria-label="Global investigation search"
    >
      <div
        className="w-full max-w-2xl rounded-2xl overflow-hidden flex flex-col max-h-[76vh]"
        style={{
          backgroundColor: 'rgba(32, 32, 32, 0.56)',
          backdropFilter: 'blur(24px) saturate(112%)',
          WebkitBackdropFilter: 'blur(24px) saturate(112%)',
          border: '1px solid rgba(220, 220, 220, 0.17)',
          boxShadow: 'inset 0 1px 0 rgba(255, 255, 255, 0.08), 0 18px 46px rgba(0, 0, 0, 0.45)',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Unified Search Input inside the same frosted glass layer */}
        <div
          className="px-4 py-3.5 border-b flex items-center gap-3"
          style={{ borderColor: 'rgba(220, 220, 220, 0.13)' }}
        >
          <Search className="w-4 h-4 shrink-0" style={{ color: 'var(--accent-primary)' }} />
          <input
            ref={inputRef}
            autoFocus
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search investigations, evidence records, entities, or jump to command..."
            aria-label="Search investigations, evidence records, entities"
            className="flex-1 bg-transparent text-sm focus:outline-none"
            style={{ color: 'var(--text-primary)' }}
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery('')}
              className="text-[11px] px-2 py-0.5 rounded-md cursor-pointer hover:bg-white/10"
              style={{ color: 'var(--text-secondary)' }}
            >
              Clear
            </button>
          )}
          <button
            type="button"
            onClick={() => setCommandPaletteOpen(false)}
            className="p-1.5 rounded-lg hover:bg-white/10 cursor-pointer"
            style={{ color: 'var(--text-secondary)' }}
            aria-label="Close global search"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Unified Results & Commands Stream */}
        <div className="overflow-y-auto p-2.5 space-y-3 flex-1">
          {searching && (
            <div className="px-3 py-2 text-xs" style={{ color: 'var(--text-secondary)' }}>
              Searching workspace records...
            </div>
          )}

          {searchError && (
            <div className="px-3 py-2 text-xs" style={{ color: 'var(--status-warning)' }}>
              {searchError}
            </div>
          )}

          {/* Recent Searches (when input is empty) */}
          {!query.trim() && recentSearches.length > 0 && (
            <div className="space-y-1">
              <div className="px-3 py-1 flex items-center justify-between">
                <span className="text-[10px] font-semibold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
                  Recent Searches
                </span>
                <button
                  type="button"
                  onClick={() => {
                    localStorage.removeItem(RECENT_STORAGE_KEY);
                    setRecentSearches([]);
                  }}
                  className="text-[10.5px] cursor-pointer hover:underline"
                  style={{ color: 'var(--text-muted)' }}
                >
                  Clear history
                </button>
              </div>
              {recentSearches.map((rq) => {
                const idx = runningRowIdx++;
                const isSel = idx === selectedIndex;
                return (
                  <button
                    key={rq}
                    type="button"
                    onMouseEnter={() => setSelectedIndex(idx)}
                    onClick={() => setQuery(rq)}
                    className="w-full text-left px-3 py-2 rounded-xl flex items-center justify-between gap-3 text-xs cursor-pointer transition-colors"
                    style={{
                      backgroundColor: isSel ? 'rgba(212, 163, 115, 0.16)' : 'transparent',
                      border: isSel ? '1px solid rgba(212, 163, 115, 0.34)' : '1px solid transparent',
                      color: 'var(--text-primary)',
                    }}
                  >
                    <span className="flex items-center gap-2.5 truncate">
                      <History className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
                      <span className="truncate">{rq}</span>
                    </span>
                    <span className="text-[10px]" style={{ color: 'var(--text-muted)' }}>
                      Reuse query
                    </span>
                  </button>
                );
              })}
            </div>
          )}

          {/* Grouped Backend Search Results */}
          {groupedHits.map((group) => {
            const CatIcon = CATEGORY_ICONS[group.category];
            return (
              <div key={group.category} className="space-y-1">
                <div className="px-3 py-1 text-[10px] font-semibold uppercase tracking-wider flex items-center justify-between" style={{ color: 'var(--text-muted)' }}>
                  <span>{group.label}</span>
                  <span>{group.items.length}</span>
                </div>
                {group.items.map((hit) => {
                  const idx = runningRowIdx++;
                  const isSel = idx === selectedIndex;
                  return (
                    <button
                      key={`${hit.category}-${hit.id}`}
                      type="button"
                      onMouseEnter={() => setSelectedIndex(idx)}
                      onClick={() => {
                        setRecentSearches(saveRecentSearch(query));
                        setActiveInvestigationId(hit.investigation_id);
                        setCommandPaletteOpen(false);
                        navigate(hit.route);
                      }}
                      className="w-full text-left px-3 py-2.5 rounded-xl flex items-center justify-between gap-3 text-xs cursor-pointer transition-colors"
                      style={{
                        backgroundColor: isSel ? 'rgba(212, 163, 115, 0.16)' : 'rgba(48, 48, 48, 0.28)',
                        border: isSel
                          ? '1px solid rgba(212, 163, 115, 0.38)'
                          : '1px solid rgba(220, 220, 220, 0.08)',
                      }}
                    >
                      <div className="flex items-center gap-2.5 min-w-0">
                        <div className="w-7 h-7 rounded-lg flex items-center justify-center shrink-0 tm-icon-tile">
                          <CatIcon className="w-3.5 h-3.5" style={{ color: 'var(--accent-primary)' }} />
                        </div>
                        <div className="min-w-0">
                          <div className="font-medium truncate">
                            <HighlightMatch text={hit.title} query={query} />
                          </div>
                          <div className="text-[11px] truncate" style={{ color: 'var(--text-secondary)' }}>
                            <HighlightMatch text={hit.subtitle} query={query} />
                          </div>
                        </div>
                      </div>
                      <span className="text-[10px] font-mono px-2 py-0.5 rounded-full shrink-0 tm-pill-warm">
                        {hit.investigation_id}
                      </span>
                    </button>
                  );
                })}
              </div>
            );
          })}

          {query.trim().length >= 2 && !searching && hits.length === 0 && !searchError && (
            <div className="px-3 py-3 text-xs text-center rounded-xl" style={{ color: 'var(--text-muted)', backgroundColor: 'rgba(255,255,255,0.03)' }}>
              No matching records found for “{query.trim()}”.
            </div>
          )}

          {/* Quick Workspace Commands */}
          {actions.length > 0 && (
            <div className="space-y-1">
              <div className="px-3 py-1 text-[10px] font-semibold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
                Quick Commands
              </div>
              {actions.map((act) => {
                const Icon = act.icon;
                const idx = runningRowIdx++;
                const isSel = idx === selectedIndex;
                return (
                  <button
                    key={act.id}
                    type="button"
                    onMouseEnter={() => setSelectedIndex(idx)}
                    onClick={() => {
                      act.run();
                      setCommandPaletteOpen(false);
                    }}
                    className="w-full text-left px-3 py-2 rounded-xl flex items-center justify-between gap-2.5 text-xs font-medium cursor-pointer transition-colors"
                    style={{
                      backgroundColor: isSel ? 'rgba(212, 163, 115, 0.16)' : 'transparent',
                      border: isSel ? '1px solid rgba(212, 163, 115, 0.34)' : '1px solid transparent',
                      color: 'var(--text-primary)',
                    }}
                  >
                    <span className="flex items-center gap-2.5 truncate">
                      <Icon className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--accent-primary)' }} />
                      <HighlightMatch text={act.label} query={query} />
                    </span>
                    {isSel && <CornerDownLeft className="w-3 h-3 shrink-0" style={{ color: 'var(--accent-primary)' }} />}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* Footer Keyboard Hints */}
        <div
          className="px-4 py-2 border-t flex flex-wrap items-center justify-between gap-2 text-[10.5px]"
          style={{ borderColor: 'rgba(220, 220, 220, 0.12)', color: 'var(--text-muted)' }}
        >
          <div className="flex items-center gap-3">
            <span>↑↓ Navigate</span>
            <span>↵ Open</span>
            <span>Esc Close</span>
          </div>
          <span>Real-time workspace index</span>
        </div>
      </div>
    </div>
  );
};
