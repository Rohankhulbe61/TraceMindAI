import React, { useEffect, useRef, useState } from 'react';
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { motion, AnimatePresence, useReducedMotion } from 'framer-motion';
import {
  Home,
  FolderOpen,
  FileCheck2,
  Share2,
  Layers,
  Clock,
  Scale,
  ShieldCheck,
  GitBranch,
  Search,
  FileText,
  History,
  Settings,
  Menu,
  X,
  Play,
  Database,
  CheckCircle2,
  AlertTriangle,
  Info,
  Bell,
  Sun,
  Moon,
  Monitor,
  ChevronDown,
  ChevronUp,
  ScanFace,
  Fingerprint,
  RefreshCw,
  HardDrive,
  Sparkles,
  LogOut,
  LogIn,
  Compass,
  AudioLines,
  Phone,
} from 'lucide-react';
import { api, localFaceSearch } from '../api/client';
import { useTheme } from '../contexts/ThemeContext';
import { useOptionalAuth } from '../context/AuthContext';
import { useWorkspace } from '../context/WorkspaceContext';
import { GlassSearchPalette } from './GlassSearchPalette';
const EvidenceViewerModal = React.lazy(() => import('./EvidenceViewerModal').then(m => ({ default: m.EvidenceViewerModal })));
import { AnalysisQueueBanner } from './AnalysisQueueBanner';
import { SarvamAssistant } from './SarvamAssistant';
import { GuestUsagePanel, formatRemainingLifetime } from './guest/GuestUsagePanel';

interface NavEntry {
  to: string;
  label: string;
  icon: React.ComponentType<{ className?: string; style?: React.CSSProperties }>;
  end?: boolean;
}

const TOP_NAV: NavEntry[] = [
  { to: '/', label: 'Dashboard', icon: Home, end: true },
  { to: '/investigations', label: 'Investigations', icon: FolderOpen },
  { to: '/evidence', label: 'Evidence Vault', icon: FileCheck2 },
  { to: '/transcriptions', label: 'Transcription', icon: AudioLines },
];

const ENGINE_SUB_NAV: NavEntry[] = [
  { to: '/intelligence', label: 'TraceMind Core', icon: Layers },
  { to: '/face-search', label: 'Face Search', icon: ScanFace },
  { to: '/cdr-analysis', label: 'CDR Analysis', icon: Phone },
  { to: '/chronotrace', label: 'ChronoTrace', icon: Clock },
  { to: '/evidencex', label: 'EvidenceX', icon: Scale },
  { to: '/verification', label: 'ECVE', icon: ShieldCheck },
];

const WORKFLOW_SUB_NAV: NavEntry[] = [
  { to: '/gaps', label: 'Evidence Gaps', icon: AlertTriangle },
  { to: '/narrative', label: 'Narrative & Readiness', icon: FileText },
];

const BOTTOM_NAV: NavEntry[] = [
  { to: '/reports', label: 'Reports', icon: FileText },
  { to: '/provenance', label: 'Audit & Provenance', icon: History },
  { to: '/settings', label: 'Settings', icon: Settings },
];

const ROUTE_META: Record<string, { title: string; subtitle: string }> = {
  '/face-search': {
    title: 'Face Search',
    subtitle: 'Review possible matches against local reference photos',
  },
  '/cdr-analysis': {
    title: 'CDR Analysis',
    subtitle: 'Import and review call detail records for the active investigation',
  },
  '/transcriptions': {
    title: 'Audio & Video Transcription',
    subtitle: 'Transcribe recordings, review timestamps and export transcripts',
  },
  '/': {
    title: 'Investigation Dashboard',
    subtitle: 'AI-powered digital evidence analysis, correlation and verification',
  },
  '/dashboard': {
    title: 'Investigation Dashboard',
    subtitle: 'AI-powered digital evidence analysis, correlation and verification',
  },
  '/investigations': {
    title: 'Investigations',
    subtitle: 'Manage isolated cybercrime case workspaces, scopes, and archival state',
  },
  '/evidence': {
    title: 'Evidence Vault',
    subtitle: 'Immutable original evidence intake, SHA-256 hashing, and working-copy extraction',
  },
  '/intelligence': {
    title: 'TraceMind Core',
    subtitle: 'Hybrid semantic correlation, relationship graph, and cross-source entity resolution',
  },
  '/chronotrace': {
    title: 'ChronoTrace',
    subtitle: 'UTC-normalized event reconstruction, timezone alignment, and discrepancy flagging',
  },
  '/evidencex': {
    title: 'EvidenceX',
    subtitle: 'Side-by-side record comparisons for numeric, temporal, entity, and metadata conflicts',
  },
  '/verification': {
    title: 'ECVE Verification Centre',
    subtitle: 'Three-tier epistemic separation and human review decisions with audit history',
  },
  '/gaps': {
    title: 'Evidence Gap Analysis',
    subtitle: 'Reproducible detection of missing references, confirmations, and incomplete sequences',
  },
  '/narrative': {
    title: 'Narrative & Readiness',
    subtitle: 'Evidence-linked case narrative builder and quantitative readiness breakdown',
  },
  '/provenance': {
    title: 'Audit & Provenance',
    subtitle: 'Application-level handling trail and on-demand SHA-256 digest re-verification',
  },
  '/reports': {
    title: 'Investigation Reports',
    subtitle: 'Structured PDF forensic dossier export separating AI suggestions from human reviews',
  },
  '/settings': {
    title: 'Settings & Preferences',
    subtitle: 'Configure investigator profile, appearance, storage mode, and hybrid weights',
  },
};

function getInitials(name?: string): string {
  const parts = (name || 'Lead Investigator').trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return 'TM';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
}

export const Layout: React.FC = () => {
  const prefersReducedMotion = useReducedMotion();
  const { preference, resolvedTheme, setThemePreference } = useTheme();
  const auth = useOptionalAuth();
  const {
    userProfile,
    evidencePreviewTarget,
    updateWorkspaceProfile,
    syncState,
    investigations,
    activeInvestigationId,
    activeInvestigation,
    setActiveInvestigationId,
    refreshInvestigations,
    notifications,
    unreadNotificationCount,
    markAllNotificationsRead,
    toasts,
    dismissToast,
    notify,
    setCommandPaletteOpen,
    activeAnalysisJob,
    startAnalysisJob,
    cancelActiveAnalysisJob,
  } = useWorkspace();

  const isGuest = auth?.authSession?.account_type === 'guest';
  const usage = auth?.usage || null;

  const [mobileOpen, setMobileOpen] = useState(false);
  const [enginesOpen, setEnginesOpen] = useState(true);
  const [workflowsOpen, setWorkflowsOpen] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const [runningAction, setRunningAction] = useState<string | null>(null);
  const navigate = useNavigate();
  const location = useLocation();
  const headerActionsRef = useRef<HTMLDivElement>(null);

  const routeInfo = ROUTE_META[location.pathname] || {
    title: 'TraceMind AI',
    subtitle: 'Digital Evidence Intelligence Platform',
  };

  useEffect(() => {
    if (location.pathname === '/gaps' || location.pathname === '/narrative') {
      setWorkflowsOpen(true);
    }
  }, [location.pathname]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setNotifOpen(false);
        setProfileOpen(false);
        setMobileOpen(false);
      }
    };
    const onOutsideClick = (e: MouseEvent) => {
      if (headerActionsRef.current && !headerActionsRef.current.contains(e.target as Node)) {
        setNotifOpen(false);
        setProfileOpen(false);
      }
    };
    window.addEventListener('keydown', onKey);
    window.addEventListener('mousedown', onOutsideClick);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('mousedown', onOutsideClick);
    };
  }, []);

  const handleLoadDemo = async () => {
    setRunningAction('demo');
    setProfileOpen(false);
    try {
      const res = await api.loadDemo();
      await refreshInvestigations();
      setActiveInvestigationId(res.investigation_id);
      setMobileOpen(false);
      notify(
        'success',
        `Loaded synthetic demo investigation (${res.ingested_evidence_ids.length} files analyzed).`
      );
      navigate('/intelligence');
    } catch (err) {
      notify('error', `Demo load failed: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setRunningAction(null);
    }
  };

  const handleRunAnalysis = async () => {
    if (runningAction !== null || isJobActive) return;
    if (!activeInvestigationId) {
      notify('warning', 'Select or create an investigation first.');
      return;
    }
    setRunningAction('analyze');
    setProfileOpen(false);
    try {
      const job = await startAnalysisJob(activeInvestigationId);
      setMobileOpen(false);
      if (job?.status === 'QUEUED') {
        notify(
          'info',
          `Your investigation has been queued for analysis${job.queue_position ? ` (position #${job.queue_position})` : ''}.`
        );
      } else if (job?.status === 'RUNNING') {
        notify('info', 'AI analysis pipeline started.');
      }
    } catch (err) {
      notify('error', `Analysis failed: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setRunningAction(null);
    }
  };

  const handleSignOut = async () => {
    setProfileOpen(false);
    setMobileOpen(false);
    if (auth) {
      await auth.signOut();
      navigate('/login', { replace: true });
    }
  };

  const isJobActive = Boolean(
    activeAnalysisJob &&
      activeAnalysisJob.investigation_id === activeInvestigationId &&
      (activeAnalysisJob.status === 'QUEUED' || activeAnalysisJob.status === 'RUNNING')
  );

  const cycleTheme = async () => {
    const next = preference === 'dark' ? 'light' : preference === 'light' ? 'system' : 'dark';
    setThemePreference(next);
    await updateWorkspaceProfile({ theme_preference: next }).catch(() => {});
  };

  const isEngineRoute = ENGINE_SUB_NAV.some((item) => item.to === location.pathname);
  const isWorkflowRoute = WORKFLOW_SUB_NAV.some((item) => item.to === location.pathname);

  const renderNavLink = (item: NavEntry, compactSub = false) => {
    const Icon = item.icon;
    return (
      <NavLink
        key={item.to}
        to={item.to}
        end={item.end}
        onClick={() => setMobileOpen(false)}
        className={({ isActive }) =>
          `flex items-center gap-3 rounded-xl transition-all tm-touch ${
            compactSub ? 'px-3 py-2 text-[12.5px]' : 'px-3.5 py-2.5 text-[13px]'
          } ${isActive ? 'tm-nav-active font-medium' : 'font-normal hover:bg-[var(--bg-hover)]'}`
        }
        style={({ isActive }) => ({
          color: isActive ? 'var(--text-primary)' : 'var(--text-secondary)',
        })}
      >
        {({ isActive }) => (
          <>
            <Icon
              className="w-4 h-4 shrink-0"
              style={{ color: isActive ? 'var(--accent-primary)' : 'var(--text-muted)' }}
            />
            <span className="truncate">{item.label}</span>
          </>
        )}
      </NavLink>
    );
  };

  const renderSidebar = (isMobile = false) => (
    <div
      className={`flex flex-col h-full border-r glass-sidebar ${isMobile ? 'safe-pt safe-pb glass-drawer-sheet' : ''}`}
      style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-primary)' }}
    >
      {/* Top Brand Header with Champagne Fingerprint Emblem */}
      <div className="px-4 pt-5 pb-4 flex items-center justify-between gap-2">
        <button
          type="button"
          onClick={() => {
            setMobileOpen(false);
            navigate('/');
          }}
          className="flex items-center gap-3 text-left min-w-0 cursor-pointer"
        >
          <div
            className="w-9 h-9 rounded-xl flex items-center justify-center shrink-0 tm-icon-tile-warm"
          >
            <Fingerprint className="w-5 h-5" style={{ color: 'var(--accent-primary)' }} />
          </div>
          <div className="min-w-0">
            <div className="text-[17px] font-semibold tracking-tight leading-tight truncate">
              TraceMind <span style={{ color: 'var(--accent-primary)' }}>AI</span>
            </div>
            <div className="text-[10.5px] leading-tight truncate mt-0.5" style={{ color: 'var(--text-muted)' }}>
              Digital Evidence Intelligence
            </div>
          </div>
        </button>

        {isMobile && (
          <button
            type="button"
            onClick={() => setMobileOpen(false)}
            className="p-2 rounded-lg cursor-pointer tm-touch"
            style={{ color: 'var(--text-muted)' }}
            aria-label="Close navigation"
          >
            <X className="w-5 h-5" />
          </button>
        )}
      </div>

      {/* Primary Sidebar Navigation */}
      <nav className="flex-1 overflow-y-auto px-3 py-1 space-y-1" aria-label="Primary Navigation">
        {TOP_NAV.map((item) => renderNavLink(item))}

        {/* Expandable Analysis Engines Group */}
        <div className="pt-0.5">
          <button
            type="button"
            onClick={() => setEnginesOpen((o) => !o)}
            className="w-full flex items-center justify-between gap-2 px-3.5 py-2.5 rounded-xl text-[13px] transition-colors hover:bg-[var(--bg-hover)] cursor-pointer tm-touch"
            style={{ color: isEngineRoute ? 'var(--text-primary)' : 'var(--text-secondary)' }}
          >
            <span className="flex items-center gap-3 min-w-0">
              <Share2
                className="w-4 h-4 shrink-0"
                style={{ color: isEngineRoute ? 'var(--accent-primary)' : 'var(--text-muted)' }}
              />
              <span className="truncate font-normal">Analysis Engines</span>
            </span>
            {enginesOpen ? (
              <ChevronUp className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
            ) : (
              <ChevronDown className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
            )}
          </button>

          {enginesOpen && (
            <div
              className="ml-5 pl-3 mt-0.5 mb-1 space-y-0.5 border-l"
              style={{ borderColor: 'var(--divider-subtle)' }}
            >
              {ENGINE_SUB_NAV.map((item) => item.to === '/face-search' && (isGuest || !localFaceSearch) ? null : renderNavLink(item, true))}
            </div>
          )}
        </div>

        {/* Workflows (Evidence Gaps & Narrative Builder) */}
        <div>
          <button
            type="button"
            onClick={() => {
              if (!workflowsOpen) {
                setWorkflowsOpen(true);
              } else {
                setWorkflowsOpen(false);
              }
            }}
            className={`w-full flex items-center justify-between gap-2 px-3.5 py-2.5 rounded-xl text-[13px] transition-colors cursor-pointer tm-touch ${
              isWorkflowRoute && !workflowsOpen ? 'tm-nav-active' : 'hover:bg-[var(--bg-hover)]'
            }`}
            style={{ color: isWorkflowRoute ? 'var(--text-primary)' : 'var(--text-secondary)' }}
          >
            <span className="flex items-center gap-3 min-w-0">
              <GitBranch
                className="w-4 h-4 shrink-0"
                style={{ color: isWorkflowRoute ? 'var(--accent-primary)' : 'var(--text-muted)' }}
              />
              <span className="truncate">Workflows</span>
            </span>
            {workflowsOpen ? (
              <ChevronUp className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
            ) : (
              <ChevronDown className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
            )}
          </button>

          {workflowsOpen && (
            <div
              className="ml-5 pl-3 mt-0.5 mb-1 space-y-0.5 border-l"
              style={{ borderColor: 'var(--divider-subtle)' }}
            >
              {WORKFLOW_SUB_NAV.map((item) => renderNavLink(item, true))}
            </div>
          )}
        </div>

        {BOTTOM_NAV.map((item) => renderNavLink(item))}
      </nav>

      {/* Bottom Run AI Analysis + Active Workspace Selector */}
      <div className="p-3 mt-auto space-y-2.5">
        <button
          type="button"
          onClick={() => void handleRunAnalysis()}
          disabled={!activeInvestigationId || runningAction !== null || isJobActive}
          title={
            !activeInvestigationId
              ? 'Select or create an investigation first'
              : isJobActive || runningAction === 'analyze'
                ? 'AI pipeline is queued or running'
                : `Run AI Analysis on ${activeInvestigationId}`
          }
          className="w-full flex items-center justify-center gap-2 px-3.5 py-2.5 rounded-xl text-[13px] font-medium tm-sidebar-cta hover:-translate-y-[1px] transition-all cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed disabled:transform-none tm-touch"
          style={{ color: 'var(--text-primary)' }}
        >
          {isJobActive || runningAction === 'analyze' ? (
            <RefreshCw className="w-4 h-4 shrink-0 animate-spin" style={{ color: 'var(--accent-primary)' }} />
          ) : (
            <Sparkles className="w-4 h-4 shrink-0" style={{ color: 'var(--accent-primary)' }} />
          )}
          <span className="truncate">
            {activeAnalysisJob?.status === 'QUEUED' && isJobActive
              ? 'Queued for Analysis...'
              : isJobActive || runningAction === 'analyze'
                ? 'Running AI Analysis...'
                : 'Run AI Analysis'}
          </span>
        </button>

        <div
          className="rounded-2xl p-3.5 glass-floating-card space-y-2"
        >
          <div className="text-[11px] font-medium" style={{ color: 'var(--text-secondary)' }}>
            Active Workspace
          </div>

          <div className="relative flex items-center gap-2.5">
            <span
              className="w-2 h-2 rounded-full shrink-0"
              style={{ backgroundColor: 'var(--accent-primary)' }}
            />
            <select
              id={isMobile ? 'active-inv-select-mobile' : 'active-inv-select'}
              value={activeInvestigationId}
              title={
                activeInvestigation
                  ? `${activeInvestigation.id} — ${activeInvestigation.title} (${activeInvestigation.status})`
                  : 'Select active investigation'
              }
              onChange={(e) => setActiveInvestigationId(e.target.value)}
              className="w-full appearance-none bg-transparent pr-5 py-0.5 text-[12.5px] font-medium focus:outline-none cursor-pointer truncate"
              style={{ color: 'var(--text-primary)' }}
            >
              {investigations.length === 0 && <option value="">case-workspace</option>}
              {investigations.map((inv) => (
                <option key={inv.id} value={inv.id} title={`${inv.id} — ${inv.title}`}>
                  {inv.id.toLowerCase()}
                </option>
              ))}
            </select>
            <ChevronDown
              className="w-3.5 h-3.5 shrink-0 pointer-events-none absolute right-0"
              style={{ color: 'var(--text-muted)' }}
            />
          </div>
        </div>
      </div>
    </div>
  );

  return (
    <div
      className="min-h-screen flex overflow-x-clip"
      style={{ backgroundColor: 'var(--bg-primary)', color: 'var(--text-primary)' }}
    >
      {/* Fixed Desktop Sidebar */}
      <aside className="hidden lg:block w-[248px] shrink-0 sticky top-0 h-screen">
        {renderSidebar(false)}
      </aside>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-40 lg:hidden flex">
          <div className="w-72 max-w-[85vw] h-full">{renderSidebar(true)}</div>
          <div className="flex-1 backdrop-blur-xs" style={{ backgroundColor: 'var(--scrim-drawer-bg)' }} onClick={() => setMobileOpen(false)} />
        </div>
      )}

      {/* Main Content Shell */}
      <div className="flex-1 flex flex-col min-w-0">
        {/* Single Unified Top Header Matching Reference */}
        <header data-tour-heading className="px-4 sm:px-7 pt-3.5 sm:pt-4 pb-2 flex items-center justify-between gap-3 safe-pt">
          <div className="flex items-center gap-3 min-w-0 flex-1">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              className="lg:hidden p-2.5 rounded-xl glass-card shrink-0 cursor-pointer"
              aria-label="Open navigation"
            >
              <Menu className="w-5 h-5" />
            </button>
            <div className="min-w-0">
              {location.pathname === '/' ? (
                <h1 className="text-xl sm:text-[26px] font-semibold tracking-tight leading-tight truncate">
                  {routeInfo.title}
                </h1>
              ) : (
                <div className="text-xl sm:text-[26px] font-semibold tracking-tight leading-tight truncate">
                  {routeInfo.title}
                </div>
              )}
              <p className="text-xs sm:text-[13px] truncate mt-0.5" style={{ color: 'var(--text-secondary)' }}>
                {routeInfo.subtitle}
              </p>
            </div>
          </div>

          <div ref={headerActionsRef} className="flex items-center gap-2.5 shrink-0">
            {/* Subtle Guest Workspace Indicator */}
            {isGuest && (
              <button
                type="button"
                onClick={() => {
                  setNotifOpen(false);
                  setProfileOpen((o) => !o);
                }}
                className="hidden md:inline-flex items-center gap-2 px-3 py-1.5 rounded-xl text-[11px] glass-card hover:border-[var(--border-strong)] cursor-pointer"
                title="Temporary isolated guest workspace"
              >
                <Compass className="w-3.5 h-3.5" style={{ color: 'var(--accent-primary)' }} />
                <span className="font-semibold">Guest Workspace</span>
                <span style={{ color: 'var(--text-muted)' }}>
                  · {usage ? formatRemainingLifetime(usage.remaining_seconds) : '24 hours'}
                </span>
              </button>
            )}

            {/* Search Pill */}
            <button
              type="button"
              onClick={() => setCommandPaletteOpen(true)}
              className="inline-flex items-center justify-between gap-3 p-2.5 sm:px-3.5 sm:py-2 rounded-xl text-xs glass-card cursor-pointer hover:border-[var(--border-strong)] transition-colors sm:w-64 md:w-72"
              aria-label="Search investigations, evidence, entities"
            >
              <span className="flex items-center gap-2 min-w-0">
                <Search className="w-4 h-4 shrink-0" style={{ color: 'var(--text-muted)' }} />
                <span className="hidden sm:inline truncate" style={{ color: 'var(--text-secondary)' }}>
                  Search investigations, evidence, entities...
                </span>
              </span>
              <kbd
                className="hidden md:inline-flex items-center px-1.5 py-0.5 rounded text-[10.5px] font-mono shrink-0"
                style={{
                  backgroundColor: 'var(--kbd-bg)',
                  border: '1px solid var(--border-subtle)',
                  color: 'var(--text-muted)',
                }}
              >
                ⌘K
              </kbd>
            </button>

            {/* Notifications Bell */}
            <div className="relative">
              <button
                type="button"
                onClick={() => {
                  setProfileOpen(false);
                  setNotifOpen((o) => !o);
                }}
                className="w-10 h-10 rounded-full glass-card relative flex items-center justify-center cursor-pointer hover:border-[var(--border-strong)] transition-colors"
                aria-label="Notifications"
              >
                <Bell className="w-4 h-4" style={{ color: 'var(--text-secondary)' }} />
                {unreadNotificationCount > 0 && (
                  <span
                    className="absolute top-1.5 right-1.5 w-2 h-2 rounded-full"
                    style={{ backgroundColor: 'var(--accent-primary)' }}
                  />
                )}
              </button>

              {notifOpen && (
                <div className="absolute right-0 mt-2 w-72 sm:w-80 max-w-[calc(100vw-1.5rem)] rounded-2xl p-3.5 glass-standard glass-popover z-40 space-y-2">
                  <div className="flex items-center justify-between pb-2 border-b" style={{ borderColor: 'var(--border-subtle)' }}>
                    <span className="text-xs font-semibold">Notifications</span>
                    {unreadNotificationCount > 0 && (
                      <button
                        type="button"
                        onClick={() => void markAllNotificationsRead()}
                        className="text-[11px] hover:underline cursor-pointer"
                        style={{ color: 'var(--accent-primary)' }}
                      >
                        Mark all read
                      </button>
                    )}
                  </div>
                  <div className="max-h-64 overflow-y-auto space-y-2">
                    {notifications.map((n) => (
                      <div
                        key={n.id}
                        className="p-2.5 rounded-xl text-xs"
                        style={{
                          backgroundColor: n.is_read ? 'var(--glass-secondary)' : 'var(--accent-primary-soft)',
                          border: `1px solid ${n.is_read ? 'var(--border-subtle)' : 'var(--accent-primary-border)'}`,
                        }}
                      >
                        <div className="font-semibold">{n.title}</div>
                        <div className="text-[11px] mt-0.5" style={{ color: 'var(--text-secondary)' }}>
                          {n.message}
                        </div>
                      </div>
                    ))}
                    {notifications.length === 0 && (
                      <p className="text-xs py-4 text-center" style={{ color: 'var(--text-muted)' }}>
                        No notifications yet.
                      </p>
                    )}
                  </div>
                </div>
              )}
            </div>

            {/* Warm Champagne User Avatar + Workspace Quick Actions Menu */}
            <div className="relative">
              <button
                type="button"
                onClick={() => {
                  setNotifOpen(false);
                  setProfileOpen((o) => !o);
                }}
                className="w-10 h-10 rounded-full flex items-center justify-center text-xs font-semibold cursor-pointer transition-colors"
                style={{
                  backgroundColor: 'var(--accent-primary)',
                  color: 'var(--accent-primary-contrast)',
                  border: '1px solid var(--accent-primary-border)',
                }}
                aria-label="Workspace profile and quick actions"
                title={userProfile?.display_name || 'Lead Investigator'}
              >
                {getInitials(userProfile?.display_name)}
              </button>

              {profileOpen && (
                <div className="absolute right-0 mt-2 w-72 max-w-[calc(100vw-1.5rem)] rounded-2xl p-3 glass-standard glass-popover z-40 text-xs space-y-2">
                  <div className="px-2 py-1.5 border-b space-y-0.5" style={{ borderColor: 'var(--border-subtle)' }}>
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold truncate">
                        {isGuest ? 'Guest Workspace' : userProfile?.display_name || 'Investigator'}
                      </span>
                      <span className="px-2 py-0.5 rounded-full text-[10px] font-medium tm-pill-warm">
                        {isGuest ? 'Temporary' : 'Approved'}
                      </span>
                    </div>
                    <div className="text-[11px] truncate" style={{ color: 'var(--text-secondary)' }}>
                      {isGuest
                        ? `Temporary access · ${usage ? formatRemainingLifetime(usage.remaining_seconds) : '24 hours'}`
                        : auth?.authSession?.email || userProfile?.workspace_name || 'Digital Forensics Workspace'}
                    </div>
                    <div className="flex items-center gap-1.5 pt-1 text-[10.5px]" style={{ color: 'var(--text-muted)' }}>
                      <HardDrive className="w-3 h-3" style={{ color: 'var(--accent-primary)' }} />
                      <span className="capitalize">Storage: {syncState}</span>
                    </div>
                  </div>

                  {usage && (
                    <div
                      className="px-2 py-2 rounded-xl"
                      style={{ backgroundColor: 'var(--glass-secondary)', border: '1px solid var(--border-subtle)' }}
                    >
                      <GuestUsagePanel usage={usage} compact />
                    </div>
                  )}

                  <button
                    type="button"
                    onClick={() => void handleRunAnalysis()}
                    disabled={!activeInvestigationId || runningAction !== null || isJobActive}
                    className="w-full flex items-center gap-2 px-3 py-2 rounded-xl font-semibold cursor-pointer disabled:opacity-45 tm-btn-champagne"
                  >
                    <Play className="w-3.5 h-3.5" />
                    {isJobActive || runningAction === 'analyze' ? 'Analysis In Progress...' : 'Run AI Analysis'}
                  </button>

                  <button
                    type="button"
                    onClick={() => void handleLoadDemo()}
                    disabled={runningAction !== null}
                    className="w-full flex items-center gap-2 px-3 py-2 rounded-xl font-medium tm-btn-glass cursor-pointer disabled:opacity-45"
                  >
                    <Database className="w-3.5 h-3.5" style={{ color: 'var(--accent-primary)' }} />
                    {runningAction === 'demo' ? 'Loading Demo...' : 'Explore Demo Case'}
                  </button>

                  <button
                    type="button"
                    onClick={() => void cycleTheme()}
                    className="w-full flex items-center justify-between px-3 py-2 rounded-xl hover:bg-[var(--bg-hover)] cursor-pointer"
                  >
                    <span className="flex items-center gap-2">
                      {preference === 'system' ? (
                        <Monitor className="w-3.5 h-3.5" />
                      ) : resolvedTheme === 'dark' ? (
                        <Moon className="w-3.5 h-3.5" />
                      ) : (
                        <Sun className="w-3.5 h-3.5" />
                      )}
                      <span className="capitalize">Theme: {preference}</span>
                    </span>
                  </button>

                  <button
                    type="button"
                    onClick={() => {
                      setProfileOpen(false);
                      navigate('/settings');
                    }}
                    className="w-full flex items-center gap-2 px-3 py-2 rounded-xl hover:bg-[var(--bg-hover)] cursor-pointer"
                  >
                    <Settings className="w-3.5 h-3.5" />
                    <span>Workspace Settings</span>
                  </button>

                  {auth && isGuest && (
                    <button
                      type="button"
                      onClick={() => void handleSignOut()}
                      className="w-full flex items-center gap-2 px-3 py-2 rounded-xl hover:bg-[var(--bg-hover)] cursor-pointer"
                    >
                      <LogIn className="w-3.5 h-3.5" style={{ color: 'var(--accent-primary)' }} />
                      <span>Sign In as Investigator</span>
                    </button>
                  )}

                  {auth && (
                    <button
                      type="button"
                      onClick={() => void handleSignOut()}
                      className="w-full flex items-center gap-2 px-3 py-2 rounded-xl hover:bg-[var(--bg-hover)] cursor-pointer"
                      style={{ color: 'var(--status-critical)' }}
                    >
                      <LogOut className="w-3.5 h-3.5" />
                      <span>{isGuest ? 'End Guest Session' : 'Sign Out'}</span>
                    </button>
                  )}
                </div>
              )}
            </div>
          </div>
        </header>

        {/* Main Workspace Canvas */}
        <main className="flex-1 px-4 sm:px-7 pb-6 pt-1 max-w-[1460px] w-full mx-auto min-w-0 safe-pb space-y-3">
          {isJobActive && (
            <AnalysisQueueBanner
              job={activeAnalysisJob}
              onCancel={() => void cancelActiveAnalysisJob()}
            />
          )}
          <AnimatePresence mode="wait">
            <motion.div
              key={location.pathname}
              initial={{ opacity: 0, y: 4 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.14 }}
              className="min-w-0"
            >
              <Outlet />
            </motion.div>
          </AnimatePresence>
        </main>
      </div>

      <SarvamAssistant />
      {/* Toast Notifications (Max 2 visible FIFO stack, Level 3 glass-readable) */}
      <div
        className="fixed bottom-4 right-4 left-4 sm:left-auto z-50 flex flex-col gap-2 sm:w-96 sm:max-w-sm pointer-events-none safe-pb"
        aria-live="polite"
        aria-atomic="false"
      >
        <AnimatePresence mode="popLayout" initial={false}>
          {toasts.map((t) => (
            <motion.div
              key={t.id}
              data-toast-id={t.id}
              layout={!prefersReducedMotion}
              initial={prefersReducedMotion ? { opacity: 1 } : { opacity: 0, y: -12, x: 16, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, x: 0, scale: 1 }}
              exit={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, x: 28, scale: 0.96 }}
              transition={{ duration: prefersReducedMotion ? 0.01 : 0.2, ease: [0.22, 1, 0.36, 1] }}
              role={t.type === 'error' ? 'alert' : 'status'}
              className="pointer-events-auto flex items-start gap-2.5 p-3 rounded-xl glass-readable text-xs"
              style={{
                borderColor:
                  t.type === 'success'
                    ? 'var(--status-verified-border)'
                    : t.type === 'error'
                      ? 'var(--status-critical-border)'
                      : t.type === 'warning'
                        ? 'var(--status-warning-border)'
                        : 'var(--glass-readable-border)',
              }}
            >
              {t.type === 'success' && <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" style={{ color: 'var(--status-verified)' }} />}
              {t.type === 'warning' && <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" style={{ color: 'var(--status-warning)' }} />}
              {t.type === 'error' && <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" style={{ color: 'var(--status-critical)' }} />}
              {t.type === 'info' && <Info className="w-4 h-4 shrink-0 mt-0.5" style={{ color: 'var(--accent-primary)' }} />}
              <span className="flex-1 leading-snug">{t.message}</span>
              <button
                type="button"
                onClick={() => dismissToast(t.id)}
                className="opacity-75 hover:opacity-100 cursor-pointer p-0.5"
                aria-label="Dismiss notification"
              >
                <X className="w-4 h-4" />
              </button>
            </motion.div>
          ))}
        </AnimatePresence>
      </div>

      <GlassSearchPalette />
      {evidencePreviewTarget && <React.Suspense fallback={null}><EvidenceViewerModal /></React.Suspense>}
    </div>
  );
};
