import React, { useState } from 'react';
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { motion, AnimatePresence } from 'framer-motion';
import {
  LayoutDashboard,
  FolderKanban,
  Archive,
  Network,
  Clock,
  Scale,
  CheckSquare,
  FileSpreadsheet,
  FileWarning,
  BookOpen,
  History,
  Settings,
  Menu,
  X,
  Play,
  Database,
  ShieldAlert,
  CheckCircle2,
  AlertTriangle,
  Info,
  Search,
  Bell,
  Sun,
  Moon,
  Monitor,
  ChevronLeft,
  ChevronRight,
  Cloud,
  CloudOff,
  RefreshCw,
  HardDrive,
  User as UserIcon,
} from 'lucide-react';
import { api } from '../api/client';
import { useTheme } from '../contexts/ThemeContext';
import { useWorkspace } from '../context/WorkspaceContext';
import { CommandPalette } from './CommandPalette';
import { EvidenceViewerModal } from './EvidenceViewerModal';

const NAV_ITEMS = [
  { to: '/', label: 'Overview', icon: LayoutDashboard, end: true },
  { to: '/investigations', label: 'Investigations', icon: FolderKanban },
  { to: '/evidence', label: 'Evidence Repository', icon: Archive },
  { to: '/intelligence', label: 'Evidence Intelligence', icon: Network },
  { to: '/chronotrace', label: 'ChronoTrace', icon: Clock },
  { to: '/evidencex', label: 'EvidenceX', icon: Scale },
  { to: '/gaps', label: 'Evidence Gaps', icon: FileWarning },
  { to: '/verification', label: 'Verification Centre', icon: CheckSquare },
  { to: '/narrative', label: 'Narrative & Readiness', icon: BookOpen },
  { to: '/provenance', label: 'Evidence History', icon: History },
  { to: '/reports', label: 'Reports', icon: FileSpreadsheet },
];

const ROUTE_TITLES: Record<string, string> = {
  '/': 'Workspace Overview',
  '/investigations': 'Investigations',
  '/evidence': 'Evidence Repository',
  '/intelligence': 'TraceMind Core — Evidence Intelligence',
  '/chronotrace': 'ChronoTrace — Incident Timeline',
  '/evidencex': 'EvidenceX — Consistency Analysis',
  '/gaps': 'Evidence Gap Analysis',
  '/verification': 'ECVE — Verification Centre',
  '/narrative': 'Investigation Narrative & Readiness',
  '/provenance': 'Evidence History & Provenance Log',
  '/reports': 'Investigation Reports',
  '/settings': 'Workspace & Preferences',
};

export const Layout: React.FC = () => {
  const { preference, resolvedTheme, setThemePreference } = useTheme();
  const {
    userProfile,
    updateWorkspaceProfile,
    syncState,
    investigations,
    activeInvestigationId,
    activeInvestigation,
    setActiveInvestigationId,
    refreshInvestigations,
    syncInvestigationToCloud,
    syncAnalysisToCloud,
    notifications,
    unreadNotificationCount,
    markAllNotificationsRead,
    toasts,
    dismissToast,
    notify,
    setCommandPaletteOpen,
  } = useWorkspace();

  const [mobileOpen, setMobileOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const [runningAction, setRunningAction] = useState<string | null>(null);
  const navigate = useNavigate();
  const location = useLocation();

  const pageTitle = ROUTE_TITLES[location.pathname] || 'TraceMind AI';

  const handleLoadDemo = async () => {
    setRunningAction('demo');
    try {
      const res = await api.loadDemo();
      const list = await refreshInvestigations();
      setActiveInvestigationId(res.investigation_id);
      const created = list.find((i) => i.id === res.investigation_id);
      if (created) await syncInvestigationToCloud(created);
      await syncAnalysisToCloud(res.investigation_id);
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
    if (!activeInvestigationId) {
      notify('warning', 'Select or create an investigation first.');
      return;
    }
    setRunningAction('analyze');
    try {
      const res = await api.runAnalysis(activeInvestigationId);
      const list = await refreshInvestigations();
      const updated = list.find((i) => i.id === activeInvestigationId);
      if (updated) await syncInvestigationToCloud(updated);
      await syncAnalysisToCloud(activeInvestigationId);
      setMobileOpen(false);
      notify(
        'success',
        `Analysis complete: ${res.records_analyzed} records, ${res.timeline_events_created} events, ${res.consistency_findings_created} flags.`
      );
    } catch (err) {
      notify('error', `Analysis failed: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setRunningAction(null);
    }
  };

  const cycleTheme = async () => {
    const next = preference === 'dark' ? 'light' : preference === 'light' ? 'system' : 'dark';
    setThemePreference(next);
    await updateWorkspaceProfile({ theme_preference: next }).catch(() => {});
  };

  const renderSidebar = (isMobile = false) => {
    const isMini = collapsed && !isMobile;
    return (
      <div
        className={`flex flex-col h-full border-r transition-all duration-200 ${isMobile ? 'safe-pt safe-pb' : ''}`}
        style={{
          backgroundColor: 'var(--bg-sidebar)',
          borderColor: 'var(--border-subtle)',
          color: 'var(--text-primary)',
        }}
      >
        {/* Brand */}
        <div className="px-4 py-3.5 border-b" style={{ borderColor: 'var(--border-subtle)' }}>
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2.5 min-w-0">
              <div
                className="w-8 h-8 rounded-md flex items-center justify-center font-bold text-xs shrink-0"
                style={{
                  backgroundColor: 'var(--bg-surface)',
                  border: '1px solid var(--border-strong)',
                  color: 'var(--accent-secondary)',
                }}
              >
                TM
              </div>
              {!isMini && (
                <div className="min-w-0">
                  <div className="text-sm font-semibold tracking-tight truncate">TRACEMIND AI</div>
                  <div className="text-[11px] truncate" style={{ color: 'var(--text-muted)' }}>
                    {userProfile?.workspace_name || 'Forensics Suite'}
                  </div>
                </div>
              )}
            </div>
            {!isMobile ? (
              <button
                type="button"
                onClick={() => setCollapsed((c) => !c)}
                className="p-1.5 rounded hover:opacity-80 cursor-pointer"
                style={{ color: 'var(--text-muted)' }}
                aria-label={isMini ? 'Expand sidebar' : 'Collapse sidebar'}
              >
                {isMini ? <ChevronRight className="w-4 h-4" /> : <ChevronLeft className="w-4 h-4" />}
              </button>
            ) : (
              <button
                type="button"
                onClick={() => setMobileOpen(false)}
                className="p-2 rounded cursor-pointer tm-touch"
                style={{ color: 'var(--text-muted)' }}
                aria-label="Close navigation"
              >
                <X className="w-5 h-5" />
              </button>
            )}
          </div>

          {!isMini && (
            <div className="mt-3.5">
              <div className="flex items-center justify-between mb-1">
                <label
                  htmlFor={isMobile ? 'active-inv-select-mobile' : 'active-inv-select'}
                  className="text-[10px] uppercase tracking-wider font-medium"
                  style={{ color: 'var(--text-muted)' }}
                >
                  Active Case
                </label>
                {activeInvestigation && (
                  <span
                    className="text-[10px] font-mono px-1.5 py-0.5 rounded"
                    style={{
                      backgroundColor: activeInvestigation.status === 'ACTIVE' ? 'var(--status-verified-bg)' : 'var(--status-neutral-bg)',
                      color: activeInvestigation.status === 'ACTIVE' ? 'var(--status-verified)' : 'var(--status-neutral)',
                    }}
                  >
                    {activeInvestigation.status}
                  </span>
                )}
              </div>
              <select
                id={isMobile ? 'active-inv-select-mobile' : 'active-inv-select'}
                value={activeInvestigationId}
                title={activeInvestigation ? `${activeInvestigation.id} — ${activeInvestigation.title} (${activeInvestigation.status})` : 'Select active investigation'}
                onChange={(e) => setActiveInvestigationId(e.target.value)}
                className="w-full rounded-md px-2.5 py-2 text-xs font-medium tm-input cursor-pointer"
              >
                {investigations.length === 0 && <option value="">No investigations yet</option>}
                {investigations.map((inv) => (
                  <option key={inv.id} value={inv.id} title={`${inv.id} — ${inv.title} [${inv.status}]`}>
                    {inv.id} [{inv.status}] — {inv.title.length > 36 ? `${inv.title.slice(0, 36)}…` : inv.title}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>

        {/* Navigation Links */}
        <nav className="flex-1 overflow-y-auto px-2.5 py-3 space-y-1">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                title={isMini ? item.label : undefined}
                onClick={() => setMobileOpen(false)}
                className="flex items-center gap-3 px-3 py-2 rounded-md text-xs font-medium transition-colors tm-touch hover:bg-[var(--bg-hover)]"
                style={({ isActive }) => ({
                  backgroundColor: isActive ? 'var(--bg-elevated)' : 'transparent',
                  color: isActive ? 'var(--accent-secondary)' : 'var(--text-secondary)',
                  borderLeft: isActive ? '2.5px solid var(--accent-secondary)' : '2.5px solid transparent',
                })}
              >
                <Icon className="w-4 h-4 shrink-0" />
                {!isMini && <span className="truncate">{item.label}</span>}
              </NavLink>
            );
          })}
        </nav>

        {/* Actions */}
        {!isMini && (
          <div className="px-3 py-3 border-t space-y-2" style={{ borderColor: 'var(--border-subtle)' }}>
            <button
              type="button"
              onClick={() => void handleRunAnalysis()}
              disabled={!activeInvestigationId || runningAction !== null}
              className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-md text-xs font-semibold tm-touch cursor-pointer disabled:opacity-50 transition-opacity hover:opacity-90"
              style={{
                backgroundColor: 'var(--accent-primary)',
                color: 'var(--accent-primary-contrast)',
              }}
            >
              <Play className="w-3.5 h-3.5" />
              {runningAction === 'analyze' ? 'Running AI Pipeline...' : 'Run AI Analysis'}
            </button>
            <button
              type="button"
              onClick={() => void handleLoadDemo()}
              disabled={runningAction !== null}
              className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-md text-xs font-medium tm-elevated tm-touch cursor-pointer disabled:opacity-50"
            >
              <Database className="w-3.5 h-3.5" />
              {runningAction === 'demo' ? 'Loading Demo...' : 'Explore Demo Investigation'}
            </button>
          </div>
        )}

        {/* Bottom Utility Footer */}
        <div className="px-2.5 py-3 border-t space-y-1" style={{ borderColor: 'var(--border-subtle)' }}>
          <NavLink
            to="/settings"
            onClick={() => setMobileOpen(false)}
            className="flex items-center gap-3 px-3 py-2 rounded-md text-xs font-medium tm-touch"
            style={({ isActive }) => ({
              backgroundColor: isActive ? 'var(--bg-elevated)' : 'transparent',
              color: isActive ? 'var(--accent-secondary)' : 'var(--text-secondary)',
            })}
          >
            <Settings className="w-4 h-4 shrink-0" />
            {!isMini && <span>Settings</span>}
          </NavLink>

          <button
            type="button"
            onClick={() => void cycleTheme()}
            className="w-full flex items-center gap-3 px-3 py-2 rounded-md text-xs font-medium tm-touch cursor-pointer"
            style={{ color: 'var(--text-secondary)' }}
            title={`Theme: ${preference}`}
          >
            {preference === 'system' ? (
              <Monitor className="w-4 h-4 shrink-0" />
            ) : resolvedTheme === 'dark' ? (
              <Moon className="w-4 h-4 shrink-0" />
            ) : (
              <Sun className="w-4 h-4 shrink-0" />
            )}
            {!isMini && <span className="capitalize">Theme: {preference}</span>}
          </button>

          {!isMini && (
            <div className="mt-2 px-2.5 py-2 rounded-md tm-elevated flex items-center gap-2.5">
              <div
                className="w-7 h-7 rounded-full flex items-center justify-center text-xs font-semibold shrink-0"
                style={{ backgroundColor: 'var(--bg-surface)', color: 'var(--accent-secondary)' }}
              >
                {(userProfile?.display_name || 'L')[0]}
              </div>
              <div className="min-w-0">
                <div className="text-xs font-medium truncate">
                  {userProfile?.display_name || 'Lead Investigator'}
                </div>
                <div className="text-[10px] truncate" style={{ color: 'var(--text-muted)' }}>
                  {userProfile?.role || 'Local Investigator Workspace'}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    );
  };

  return (
    <div
      className="min-h-screen flex overflow-x-clip"
      style={{ backgroundColor: 'var(--bg-primary)', color: 'var(--text-primary)' }}
    >
      {/* Desktop & Landscape Tablet Sidebar */}
      <aside className={`hidden lg:block shrink-0 sticky top-0 h-screen transition-all duration-200 ${collapsed ? 'w-[72px]' : 'w-64'}`}>
        {renderSidebar(false)}
      </aside>

      {/* Mobile & Portrait Tablet Navigation Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-40 lg:hidden flex">
          <div className="w-72 max-w-[85vw] h-full">{renderSidebar(true)}</div>
          <div className="flex-1 bg-black/50" onClick={() => setMobileOpen(false)} />
        </div>
      )}

      {/* Main Column */}
      <div className="flex-1 flex flex-col min-w-0">
        {/* Glass Sticky Header */}
        <header
          className="px-3 sm:px-6 py-2.5 sm:py-3 border-b flex items-center justify-between gap-2 sm:gap-3 sticky top-0 z-20 safe-pt"
          style={{
            backgroundColor: 'var(--bg-glass)',
            backdropFilter: 'blur(10px)',
            borderColor: 'var(--border-subtle)',
          }}
        >
          <div className="flex items-center gap-2.5 sm:gap-3 min-w-0 flex-1">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              className="lg:hidden p-2 rounded tm-elevated shrink-0 cursor-pointer"
              aria-label="Open navigation"
            >
              <Menu className="w-4 h-4 sm:w-5 sm:h-5" />
            </button>
            <div className="min-w-0">
              <div className="text-xs sm:text-sm font-semibold truncate">{pageTitle}</div>
              <div
                className="text-[10px] sm:text-[11px] truncate"
                style={{ color: 'var(--text-secondary)' }}
                title={activeInvestigation ? `${activeInvestigation.id} [${activeInvestigation.status}] • ${activeInvestigation.title}` : undefined}
              >
                {activeInvestigation
                  ? `${activeInvestigation.id} (${activeInvestigation.status}) • ${activeInvestigation.title}`
                  : 'No active investigation selected'}
              </div>
            </div>
          </div>

          <div className="flex items-center gap-1.5 sm:gap-2.5 shrink-0">
            {activeInvestigation?.is_demo && (
              <span
                className="hidden md:inline-flex items-center gap-1.5 px-2.5 py-1 rounded text-[11px] font-semibold"
                style={{
                  backgroundColor: 'var(--status-warning-bg)',
                  color: 'var(--status-warning)',
                  border: '1px solid var(--status-warning-border)',
                }}
              >
                <ShieldAlert className="w-3.5 h-3.5" />
                SYNTHETIC DEMO
              </span>
            )}

            {/* Global Search / Command Palette */}
            <button
              type="button"
              onClick={() => setCommandPaletteOpen(true)}
              className="inline-flex items-center gap-2 p-2 sm:px-3 sm:py-1.5 rounded-md text-xs tm-elevated cursor-pointer"
              aria-label="Global search"
            >
              <Search className="w-4 h-4 sm:w-3.5 sm:h-3.5" style={{ color: 'var(--text-muted)' }} />
              <span className="hidden md:inline" style={{ color: 'var(--text-secondary)' }}>
                Search workspace...
              </span>
              <kbd
                className="hidden lg:inline px-1.5 py-0.5 rounded text-[10px] font-mono"
                style={{ backgroundColor: 'var(--bg-surface)', color: 'var(--text-muted)' }}
              >
                Ctrl K
              </kbd>
            </button>

            {/* Workspace Sync Status */}
            <span
              className="hidden md:inline-flex items-center gap-1 px-2 py-1 rounded text-[11px]"
              style={{ color: 'var(--text-secondary)' }}
              title={`Workspace sync status: ${syncState}`}
            >
              {syncState === 'syncing' ? (
                <RefreshCw className="w-3.5 h-3.5 animate-spin" style={{ color: 'var(--accent-primary)' }} />
              ) : syncState === 'offline' ? (
                <CloudOff className="w-3.5 h-3.5" style={{ color: 'var(--status-warning)' }} />
              ) : syncState === 'synced' ? (
                <Cloud className="w-3.5 h-3.5" style={{ color: 'var(--accent-secondary)' }} />
              ) : (
                <HardDrive className="w-3.5 h-3.5" style={{ color: 'var(--accent-secondary)' }} />
              )}
              <span className="capitalize">{syncState}</span>
            </span>

            {/* Notification Centre Popover */}
            <div className="relative">
              <button
                type="button"
                onClick={() => {
                  setProfileOpen(false);
                  setNotifOpen((o) => !o);
                }}
                className="p-2 rounded-md tm-elevated relative cursor-pointer"
                aria-label="Notifications"
              >
                <Bell className="w-4 h-4" />
                {unreadNotificationCount > 0 && (
                  <span
                    className="absolute -top-1 -right-1 w-4 h-4 rounded-full text-[10px] font-bold flex items-center justify-center"
                    style={{ backgroundColor: 'var(--status-warning)', color: 'var(--accent-secondary-contrast)' }}
                  >
                    {unreadNotificationCount}
                  </span>
                )}
              </button>

              {notifOpen && (
                <div className="absolute right-0 mt-2 w-72 sm:w-80 max-w-[calc(100vw-1.5rem)] rounded-xl p-3 tm-glass z-40 space-y-2">
                  <div className="flex items-center justify-between pb-2 border-b" style={{ borderColor: 'var(--border-subtle)' }}>
                    <span className="text-xs font-semibold">Notifications</span>
                    {unreadNotificationCount > 0 && (
                      <button
                        type="button"
                        onClick={() => void markAllNotificationsRead()}
                        className="text-[11px] hover:underline cursor-pointer"
                        style={{ color: 'var(--accent-secondary)' }}
                      >
                        Mark all read
                      </button>
                    )}
                  </div>
                  <div className="max-h-64 overflow-y-auto space-y-2">
                    {notifications.map((n) => (
                      <div
                        key={n.id}
                        className="p-2.5 rounded-md text-xs"
                        style={{
                          backgroundColor: n.is_read ? 'var(--bg-elevated)' : 'var(--status-info-bg)',
                          border: '1px solid var(--border-subtle)',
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

            {/* Workspace Menu Dropdown */}
            <div className="relative">
              <button
                type="button"
                onClick={() => {
                  setNotifOpen(false);
                  setProfileOpen((o) => !o);
                }}
                className="flex items-center gap-2 p-1.5 sm:pr-2.5 rounded-md tm-elevated cursor-pointer"
                aria-label="Workspace menu"
              >
                <UserIcon className="w-4 h-4" />
                <span className="hidden sm:inline text-xs font-medium max-w-[140px] truncate">
                  {userProfile?.display_name || 'Lead Investigator'}
                </span>
              </button>

              {profileOpen && (
                <div className="absolute right-0 mt-2 w-60 max-w-[calc(100vw-1.5rem)] rounded-xl p-2 tm-glass z-40 text-xs space-y-1">
                  <div className="px-3 py-2 border-b" style={{ borderColor: 'var(--border-subtle)' }}>
                    <div className="font-semibold truncate">{userProfile?.display_name || 'Lead Investigator'}</div>
                    <div className="text-[11px] truncate" style={{ color: 'var(--text-secondary)' }}>
                      {userProfile?.workspace_name || 'Local Forensics Workspace'}
                    </div>
                  </div>
                  {[
                    { label: 'Workspace Profile', path: '/settings' },
                    { label: 'Engine Weights & Timezone', path: '/settings' },
                    { label: 'Storage & Security Notice', path: '/settings' },
                  ].map((item) => (
                    <button
                      key={item.label}
                      type="button"
                      onClick={() => {
                        setProfileOpen(false);
                        navigate(item.path);
                      }}
                      className="w-full text-left px-3 py-2 rounded-md hover:opacity-85 cursor-pointer"
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        </header>

        {/* Main Content Area */}
        <main className="flex-1 p-3.5 sm:p-6 max-w-[1440px] w-full mx-auto min-w-0 safe-pb">
          <AnimatePresence mode="wait">
            <motion.div
              key={location.pathname}
              initial={{ opacity: 0, y: 4 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.16 }}
              className="min-w-0"
            >
              <Outlet />
            </motion.div>
          </AnimatePresence>
        </main>
      </div>

      {/* Toast Notifications */}
      <div className="fixed bottom-4 right-4 left-4 sm:left-auto z-50 space-y-2 sm:max-w-sm pointer-events-none safe-pb">
        {toasts.map((t) => (
          <div
            key={t.id}
            className="pointer-events-auto flex items-start gap-2.5 p-3 rounded-lg tm-glass text-xs"
            style={{
              borderColor:
                t.type === 'success'
                  ? 'var(--status-verified-border)'
                  : t.type === 'error'
                    ? 'var(--status-critical-border)'
                    : t.type === 'warning'
                      ? 'var(--status-warning-border)'
                      : 'var(--status-info-border)',
            }}
          >
            {t.type === 'success' && <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" style={{ color: 'var(--status-verified)' }} />}
            {t.type === 'warning' && <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" style={{ color: 'var(--status-warning)' }} />}
            {t.type === 'error' && <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" style={{ color: 'var(--status-critical)' }} />}
            {t.type === 'info' && <Info className="w-4 h-4 shrink-0 mt-0.5" style={{ color: 'var(--status-info)' }} />}
            <span className="flex-1 leading-snug">{t.message}</span>
            <button onClick={() => dismissToast(t.id)} className="opacity-75 hover:opacity-100 cursor-pointer p-0.5">
              <X className="w-4 h-4" />
            </button>
          </div>
        ))}
      </div>

      <CommandPalette />
      <EvidenceViewerModal />
    </div>
  );
};
