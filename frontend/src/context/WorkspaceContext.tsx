import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { ApiError, api } from '../api/client';
import { useTheme, type ThemePreference } from '../contexts/ThemeContext';
import { useOptionalAuth } from './AuthContext';
import type { AnalysisConfig, AnalysisJob, Investigation, NotificationItem, UserProfile } from '../types/api';

export const MAX_VISIBLE_TOASTS = 2;
export const TOAST_AUTO_DISMISS_MS = 5000;

export interface ToastItem {
  id: string;
  type: 'success' | 'warning' | 'error' | 'info';
  message: string;
}

export type SyncState = 'cloud' | 'local';

function activeInvStorageKey(uid: string): string {
  return `tracemind_active_inv:${uid}`;
}

interface WorkspaceContextValue {
  workspaceUid: string;
  userProfile: UserProfile | null;
  updateWorkspaceProfile: (patch: Partial<UserProfile>) => Promise<UserProfile | null>;
  syncState: SyncState;
  investigations: Investigation[];
  activeInvestigationId: string;
  activeInvestigation: Investigation | null;
  setActiveInvestigationId: (id: string) => void;
  refreshInvestigations: () => Promise<Investigation[]>;
  loadingInvestigations: boolean;
  notifications: NotificationItem[];
  unreadNotificationCount: number;
  refreshNotifications: () => Promise<void>;
  markAllNotificationsRead: () => Promise<void>;
  toasts: ToastItem[];
  notify: (type: ToastItem['type'], message: string) => void;
  dismissToast: (id: string) => void;
  evidencePreviewTarget: { evidenceId: string; highlightLocation?: string; highlightRecordId?: string } | null;
  openEvidenceViewer: (evidenceId: string, highlightLocation?: string, highlightRecordId?: string) => void;
  closeEvidenceViewer: () => void;
  commandPaletteOpen: boolean;
  setCommandPaletteOpen: React.Dispatch<React.SetStateAction<boolean>>;
  activeAnalysisJob: AnalysisJob | null;
  startAnalysisJob: (investigationId: string, weights?: Partial<AnalysisConfig>) => Promise<AnalysisJob | null>;
  cancelActiveAnalysisJob: () => Promise<void>;
}

const WorkspaceContext = createContext<WorkspaceContextValue | undefined>(undefined);

export const WorkspaceProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { setThemePreference } = useTheme();
  const auth = useOptionalAuth();
  const currentUid = auth?.authSession?.uid || '';
  const isAuthenticated = auth ? auth.status === 'authenticated' : true;

  const [userProfile, setUserProfile] = useState<UserProfile | null>(null);
  const [investigations, setInvestigations] = useState<Investigation[]>([]);
  const [activeInvestigationId, setActiveInvestigationIdState] = useState<string>('');
  const [loadingInvestigations, setLoadingInvestigations] = useState<boolean>(false);
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [commandPaletteOpen, setCommandPaletteOpen] = useState<boolean>(false);
  const [evidencePreviewTarget, setEvidencePreviewTarget] = useState<{
    evidenceId: string;
    highlightLocation?: string;
    highlightRecordId?: string;
  } | null>(null);
  const [activeAnalysisJob, setActiveAnalysisJob] = useState<AnalysisJob | null>(null);

  const toastTimersRef = useRef<Map<string, ReturnType<typeof setTimeout>>>(new Map());
  const toastSeqRef = useRef(0);
  const warned80Ref = useRef<Set<string>>(new Set());
  const jobPollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const syncState: SyncState =
    userProfile?.storage_mode === 'CLOUD' ? 'cloud' : 'local';

  const dismissToast = useCallback((id: string) => {
    const timer = toastTimersRef.current.get(id);
    if (timer) {
      clearTimeout(timer);
      toastTimersRef.current.delete(id);
    }
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  useEffect(() => {
    const activeIds = new Set(toasts.map((t) => t.id));
    for (const [id, timer] of toastTimersRef.current.entries()) {
      if (!activeIds.has(id)) {
        clearTimeout(timer);
        toastTimersRef.current.delete(id);
      }
    }
  }, [toasts]);

  useEffect(() => {
    const timers = toastTimersRef.current;
    return () => {
      for (const timer of timers.values()) {
        clearTimeout(timer);
      }
      timers.clear();
      if (jobPollTimerRef.current) {
        clearTimeout(jobPollTimerRef.current);
      }
    };
  }, []);

  const notify = useCallback(
    (type: ToastItem['type'], message: string) => {
      toastSeqRef.current += 1;
      const id = `${Date.now()}-${toastSeqRef.current}`;
      setToasts((prev) => [{ id, type, message }, ...prev].slice(0, MAX_VISIBLE_TOASTS));
      const timer = setTimeout(() => {
        toastTimersRef.current.delete(id);
        setToasts((prev) => prev.filter((t) => t.id !== id));
      }, TOAST_AUTO_DISMISS_MS);
      toastTimersRef.current.set(id, timer);
    },
    []
  );

  const setActiveInvestigationId = useCallback(
    (id: string) => {
      setActiveInvestigationIdState(id);
      const key = currentUid ? activeInvStorageKey(currentUid) : 'tracemind_active_inv';
      if (id) {
        localStorage.setItem(key, id);
      } else {
        localStorage.removeItem(key);
      }
    },
    [currentUid]
  );

  const refreshNotifications = useCallback(async () => {
    if (!isAuthenticated) return;
    try {
      const list = await api.listNotifications();
      setNotifications(list);
    } catch {
      // Ignore transient errors
    }
  }, [isAuthenticated]);

  const markAllNotificationsRead = useCallback(async () => {
    try {
      await api.markNotificationsRead();
      setNotifications((prev) => prev.map((n) => ({ ...n, is_read: true })));
    } catch {
      // Ignore
    }
  }, []);

  const loadWorkspaceProfile = useCallback(async () => {
    if (!isAuthenticated) return;
    try {
      const prof = await api.getProfile();
      setUserProfile(prof);
      if (
        prof.theme_preference === 'dark' ||
        prof.theme_preference === 'light' ||
        prof.theme_preference === 'system'
      ) {
        if (!localStorage.getItem('tracemind_theme_preference')) {
          setThemePreference(prof.theme_preference as ThemePreference);
        }
      }
    } catch {
      // Handled gracefully
    }
  }, [isAuthenticated, setThemePreference]);

  const updateWorkspaceProfile = useCallback(async (patch: Partial<UserProfile>) => {
    const updated = await api.updateProfile(patch);
    setUserProfile(updated);
    return updated;
  }, []);

  const refreshInvestigations = useCallback(async () => {
    if (!isAuthenticated) return [];
    setLoadingInvestigations(true);
    try {
      const list = await api.listInvestigations();
      setInvestigations(list);
      const key = currentUid ? activeInvStorageKey(currentUid) : 'tracemind_active_inv';
      if (list.length > 0) {
        const stored = localStorage.getItem(key);
        const exists = list.some((i) => i.id === stored);
        if (!exists) {
          setActiveInvestigationId(list[0].id);
        } else if (stored && stored !== activeInvestigationId) {
          setActiveInvestigationIdState(stored);
        }
      } else {
        setActiveInvestigationId('');
      }
      void refreshNotifications();
      if (auth?.refreshUsage) {
        void auth.refreshUsage();
      }
      return list;
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 401)) {
        notify('error', `Failed to load investigations: ${err instanceof Error ? err.message : 'Unknown error'}`);
      }
      return [];
    } finally {
      setLoadingInvestigations(false);
    }
  }, [activeInvestigationId, auth, currentUid, isAuthenticated, notify, refreshNotifications, setActiveInvestigationId]);

  // Subtle 80% guest usage notification
  useEffect(() => {
    const u = auth?.usage;
    if (!u || u.account_type !== 'guest') return;
    const checks: Array<{ key: string; label: string; used: number; limit: number | null }> = [
      { key: 'inv', label: 'guest investigations', used: u.investigations_used, limit: u.investigations_limit },
      { key: 'storage', label: 'guest evidence storage', used: u.storage_used_bytes, limit: u.storage_limit_bytes },
      { key: 'hr_ml', label: 'hourly ML analyses', used: u.analyses_hour_used, limit: u.analyses_hour_limit },
      { key: 'day_ml', label: 'daily ML analyses', used: u.analyses_day_used, limit: u.analyses_day_limit },
      { key: 'reports', label: 'hourly PDF reports', used: u.reports_hour_used, limit: u.reports_hour_limit },
    ];
    for (const c of checks) {
      if (c.limit && c.limit > 0) {
        const ratio = c.used / c.limit;
        if (ratio >= 0.8 && ratio < 1 && !warned80Ref.current.has(c.key)) {
          warned80Ref.current.add(c.key);
          notify('info', `Guest usage notice: ${Math.round(ratio * 100)}% of ${c.label} used (${c.used}/${c.limit}).`);
          break;
        }
      }
    }
  }, [auth?.usage, notify]);

  // Load workspace data strictly when authenticated, and reset immediately on sign-out / identity switch
  useEffect(() => {
    if (!isAuthenticated) {
      setUserProfile(null);
      setInvestigations([]);
      setActiveInvestigationIdState('');
      setNotifications([]);
      setActiveAnalysisJob(null);
      warned80Ref.current.clear();
      return;
    }
    const key = currentUid ? activeInvStorageKey(currentUid) : 'tracemind_active_inv';
    setActiveInvestigationIdState(localStorage.getItem(key) || '');
    void loadWorkspaceProfile();
    void refreshInvestigations();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isAuthenticated, currentUid]);

  // Restore any active queued/running analysis job when switching investigations or reloading
  useEffect(() => {
    if (!isAuthenticated || !activeInvestigationId) {
      setActiveAnalysisJob(null);
      return;
    }
    let cancelled = false;
    api
      .getActiveAnalysisJob(activeInvestigationId)
      .then((job) => {
        if (!cancelled) {
          setActiveAnalysisJob(job);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [activeInvestigationId, isAuthenticated]);

  // Poll active QUEUED / RUNNING job with clean interval & stop on completion
  useEffect(() => {
    if (jobPollTimerRef.current) {
      clearTimeout(jobPollTimerRef.current);
      jobPollTimerRef.current = null;
    }
    if (!activeAnalysisJob || (activeAnalysisJob.status !== 'QUEUED' && activeAnalysisJob.status !== 'RUNNING')) {
      return;
    }
    const delayMs = activeAnalysisJob.status === 'QUEUED' ? 3000 : 2000;
    const jobId = activeAnalysisJob.job_id;
    jobPollTimerRef.current = setTimeout(async () => {
      try {
        const updated = await api.getAnalysisJob(jobId);
        setActiveAnalysisJob(updated);
        if (updated.status === 'COMPLETED') {
          await refreshInvestigations();
          const summary = updated.result;
          if (summary) {
            notify(
              'success',
              `AI analysis complete (${updated.elapsed_seconds}s): ${summary.entities_extracted} entities, ${summary.timeline_events_created} events, ${summary.consistency_findings_created} flags.`
            );
          } else {
            notify('success', 'AI analysis complete.');
          }
        } else if (updated.status === 'FAILED') {
          notify('error', `Analysis failed: ${updated.error_message || 'Unknown error'}`);
          if (auth?.refreshUsage) void auth.refreshUsage();
        } else if (updated.status === 'CANCELLED') {
          notify('info', 'Queued analysis job cancelled.');
          if (auth?.refreshUsage) void auth.refreshUsage();
        }
      } catch {
        // Keep polling gracefully on transient error
      }
    }, delayMs);

    return () => {
      if (jobPollTimerRef.current) {
        clearTimeout(jobPollTimerRef.current);
        jobPollTimerRef.current = null;
      }
    };
  }, [activeAnalysisJob, auth, notify, refreshInvestigations]);

  const startAnalysisJob = useCallback(
    async (investigationId: string, weights?: Partial<AnalysisConfig>): Promise<AnalysisJob | null> => {
      if (!investigationId) return null;
      const idempotencyKey = `run:${investigationId}:${Date.now()}`;
      const job = await api.submitAnalysisJob(investigationId, {
        ...(weights || {}),
        idempotency_key: idempotencyKey,
      });
      setActiveAnalysisJob(job);
      if (auth?.refreshUsage) {
        void auth.refreshUsage();
      }
      if (job.status === 'COMPLETED') {
        await refreshInvestigations();
      }
      return job;
    },
    [auth, refreshInvestigations]
  );

  const cancelActiveAnalysisJob = useCallback(async () => {
    if (!activeAnalysisJob || activeAnalysisJob.status !== 'QUEUED') return;
    try {
      const updated = await api.cancelAnalysisJob(activeAnalysisJob.job_id);
      setActiveAnalysisJob(updated);
      notify('info', 'Queued analysis cancelled and quota slot released.');
      if (auth?.refreshUsage) void auth.refreshUsage();
    } catch (err) {
      notify('error', `Unable to cancel job: ${err instanceof Error ? err.message : 'Error'}`);
    }
  }, [activeAnalysisJob, auth, notify]);

  // Global Ctrl+K / Cmd+K command palette shortcut
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setCommandPaletteOpen((open) => !open);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const openEvidenceViewer = useCallback(
    (evidenceId: string, highlightLocation?: string, highlightRecordId?: string) => {
      setEvidencePreviewTarget({ evidenceId, highlightLocation, highlightRecordId });
    },
    []
  );

  const closeEvidenceViewer = useCallback(() => {
    setEvidencePreviewTarget(null);
  }, []);

  const activeInvestigation = investigations.find((i) => i.id === activeInvestigationId) || null;
  const unreadNotificationCount = notifications.filter((n) => !n.is_read).length;

  return (
    <WorkspaceContext.Provider
      value={{
        workspaceUid: currentUid,
        userProfile,
        updateWorkspaceProfile,
        syncState,
        investigations,
        activeInvestigationId,
        activeInvestigation,
        setActiveInvestigationId,
        refreshInvestigations,
        loadingInvestigations,
        notifications,
        unreadNotificationCount,
        refreshNotifications,
        markAllNotificationsRead,
        toasts,
        notify,
        dismissToast,
        evidencePreviewTarget,
        openEvidenceViewer,
        closeEvidenceViewer,
        commandPaletteOpen,
        setCommandPaletteOpen,
        activeAnalysisJob,
        startAnalysisJob,
        cancelActiveAnalysisJob,
      }}
    >
      {children}
    </WorkspaceContext.Provider>
  );
};

export function useWorkspace(): WorkspaceContextValue {
  const ctx = useContext(WorkspaceContext);
  if (!ctx) {
    throw new Error('useWorkspace must be used inside WorkspaceProvider');
  }
  return ctx;
}
