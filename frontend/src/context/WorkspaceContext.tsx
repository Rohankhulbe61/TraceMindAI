import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { api } from '../api/client';
import { useTheme, type ThemePreference } from '../contexts/ThemeContext';
import { isFirebaseConfigured } from '../services/firebase';
import {
  syncAnalysisArtifactsToFirestore,
  syncInvestigationToFirestore,
  syncUserProfileToFirestore,
} from '../services/firestore';
import type { Investigation, NotificationItem, UserProfile } from '../types/api';

export interface ToastItem {
  id: string;
  type: 'success' | 'warning' | 'error' | 'info';
  message: string;
}

export type SyncState = 'local' | 'syncing' | 'synced' | 'offline';

const LOCAL_WORKSPACE_UID = 'local-default';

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
  syncInvestigationToCloud: (inv: Investigation) => Promise<void>;
  syncAnalysisToCloud: (investigationId: string) => Promise<void>;
  toasts: ToastItem[];
  notify: (type: ToastItem['type'], message: string) => void;
  dismissToast: (id: string) => void;
  evidencePreviewTarget: { evidenceId: string; highlightLocation?: string; highlightRecordId?: string } | null;
  openEvidenceViewer: (evidenceId: string, highlightLocation?: string, highlightRecordId?: string) => void;
  closeEvidenceViewer: () => void;
  commandPaletteOpen: boolean;
  setCommandPaletteOpen: React.Dispatch<React.SetStateAction<boolean>>;
}

const WorkspaceContext = createContext<WorkspaceContextValue | undefined>(undefined);

export const WorkspaceProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { setThemePreference } = useTheme();
  const [userProfile, setUserProfile] = useState<UserProfile | null>(null);
  const [syncState, setSyncState] = useState<SyncState>(
    isFirebaseConfigured() ? 'synced' : 'local'
  );
  const [investigations, setInvestigations] = useState<Investigation[]>([]);
  const [activeInvestigationId, setActiveInvestigationIdState] = useState<string>(
    () => localStorage.getItem('tracemind_active_inv') || ''
  );
  const [loadingInvestigations, setLoadingInvestigations] = useState<boolean>(true);
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [commandPaletteOpen, setCommandPaletteOpen] = useState<boolean>(false);
  const [evidencePreviewTarget, setEvidencePreviewTarget] = useState<{
    evidenceId: string;
    highlightLocation?: string;
    highlightRecordId?: string;
  } | null>(null);

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const notify = useCallback(
    (type: ToastItem['type'], message: string) => {
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      setToasts((prev) => [...prev, { id, type, message }]);
      setTimeout(() => {
        dismissToast(id);
      }, 5000);
    },
    [dismissToast]
  );

  const setActiveInvestigationId = useCallback((id: string) => {
    setActiveInvestigationIdState(id);
    if (id) {
      localStorage.setItem('tracemind_active_inv', id);
    } else {
      localStorage.removeItem('tracemind_active_inv');
    }
  }, []);

  const refreshNotifications = useCallback(async () => {
    try {
      const list = await api.listNotifications();
      setNotifications(list);
    } catch {
      // Ignore transient errors
    }
  }, []);

  const markAllNotificationsRead = useCallback(async () => {
    try {
      await api.markNotificationsRead();
      setNotifications((prev) => prev.map((n) => ({ ...n, is_read: true })));
    } catch {
      // Ignore
    }
  }, []);

  const loadWorkspaceProfile = useCallback(async () => {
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
      // Backend handles fallback smoothly
    }
  }, [setThemePreference]);

  const updateWorkspaceProfile = useCallback(async (patch: Partial<UserProfile>) => {
    const updated = await api.updateProfile(patch);
    setUserProfile(updated);
    if (isFirebaseConfigured()) {
      try {
        setSyncState('syncing');
        await syncUserProfileToFirestore(updated);
        setSyncState('synced');
      } catch {
        setSyncState('offline');
      }
    }
    return updated;
  }, []);

  const refreshInvestigations = useCallback(async () => {
    setLoadingInvestigations(true);
    try {
      const list = await api.listInvestigations();
      setInvestigations(list);
      if (list.length > 0) {
        const stored = localStorage.getItem('tracemind_active_inv');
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
      return list;
    } catch (err) {
      notify('error', `Failed to load investigations: ${err instanceof Error ? err.message : 'Unknown error'}`);
      return [];
    } finally {
      setLoadingInvestigations(false);
    }
  }, [activeInvestigationId, notify, refreshNotifications, setActiveInvestigationId]);

  const syncInvestigationToCloud = useCallback(async (inv: Investigation) => {
    if (!isFirebaseConfigured()) return;
    try {
      setSyncState('syncing');
      await syncInvestigationToFirestore(LOCAL_WORKSPACE_UID, inv);
      setSyncState('synced');
    } catch {
      setSyncState('offline');
    }
  }, []);

  const syncAnalysisToCloud = useCallback(async (investigationId: string) => {
    if (!isFirebaseConfigured()) return;
    try {
      setSyncState('syncing');
      const [ver, tl] = await Promise.all([
        api.getVerification(investigationId),
        api.getTimeline(investigationId),
      ]);
      const allFindings = [
        ...ver.observed_facts,
        ...ver.correlated_findings,
        ...ver.investigative_hypotheses,
      ];
      await syncAnalysisArtifactsToFirestore(LOCAL_WORKSPACE_UID, investigationId, allFindings, tl.events);
      setSyncState('synced');
    } catch {
      setSyncState('offline');
    }
  }, []);

  useEffect(() => {
    void loadWorkspaceProfile();
    void refreshInvestigations();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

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
        workspaceUid: LOCAL_WORKSPACE_UID,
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
        syncInvestigationToCloud,
        syncAnalysisToCloud,
        toasts,
        notify,
        dismissToast,
        evidencePreviewTarget,
        openEvidenceViewer,
        closeEvidenceViewer,
        commandPaletteOpen,
        setCommandPaletteOpen,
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
