import { captchaMissing, challengeError } from '../components/auth/captchaUtils';
import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import type { Session } from '@supabase/supabase-js';
import { ApiError, api, registerApiAuthHandlers } from '../api/client';
import { isSupabaseConfigured, supabase } from '../lib/supabase';
import { clearAllSessionEvidenceCache } from '../services/sessionEvidenceCache';
import type { AuthSession, UsageSummary } from '../types/api';

export type AuthStatus =
  | 'loading'
  | 'unauthenticated'
  | 'authenticated'
  | 'access_denied'
  | 'guest_expired'
  | 'misconfigured';

export interface AuthErrorState {
  code?: string;
  message: string;
}

interface AuthContextValue {
  status: AuthStatus;
  isConfigured: boolean;
  session: Session | null;
  authSession: AuthSession | null;
  usage: UsageSummary | null;
  authError: AuthErrorState | null;
  quotaErrorModal: ApiError | null;
  clearQuotaErrorModal: () => void;
  setQuotaErrorModal: (err: ApiError | null) => void;
  signInWithPassword: (email: string, password: string, captchaToken?: string) => Promise<{ ok: boolean; error?: string }>;
  continueAsGuest: (captchaToken?: string) => Promise<{ ok: boolean; error?: string }>;
  sendPasswordReset: (email: string, captchaToken?: string) => Promise<{ ok: boolean; error?: string }>;
  updatePassword: (newPassword: string) => Promise<{ ok: boolean; error?: string }>;
  refreshSessionAndUsage: () => Promise<void>;
  refreshUsage: () => Promise<UsageSummary | null>;
  acknowledgeGuestPrivacy: () => Promise<void>;
  deleteGuestWorkspace: () => Promise<void>;
  signOut: () => Promise<void>;
  clearAuthError: () => void;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [status, setStatus] = useState<AuthStatus>(() =>
    isSupabaseConfigured ? 'loading' : 'misconfigured'
  );
  const [session, setSession] = useState<Session | null>(null);
  const [authSession, setAuthSession] = useState<AuthSession | null>(null);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [authError, setAuthError] = useState<AuthErrorState | null>(null);
  const [quotaErrorModal, setQuotaErrorModal] = useState<ApiError | null>(null);

  const sessionRef = useRef<Session | null>(null);
  sessionRef.current = session;
  const validatingRef = useRef<Promise<boolean> | null>(null);

  const resetClientWorkspaceState = useCallback(() => {
    clearAllSessionEvidenceCache();
    setAuthSession(null);
    setUsage(null);
  }, []);

  const signOut = useCallback(async () => {
    resetClientWorkspaceState();
    setSession(null);
    setAuthError(null);
    setQuotaErrorModal(null);
    if (supabase) {
      await supabase.auth.signOut().catch(() => {});
    }
    setStatus(isSupabaseConfigured ? 'unauthenticated' : 'misconfigured');
  }, [resetClientWorkspaceState]);

  const validateBackendSession = useCallback(
    async (candidateSession: Session | null): Promise<{ ok: boolean; error?: string }> => {
      if (!candidateSession?.access_token) {
        resetClientWorkspaceState();
        setStatus(isSupabaseConfigured ? 'unauthenticated' : 'misconfigured');
        return { ok: false, error: 'Missing authentication token.' };
      }

      if (validatingRef.current) {
        const ok = await validatingRef.current;
        return { ok };
      }

      let lastError: string | undefined;
      const task = (async () => {
        sessionRef.current = candidateSession;
        setSession(candidateSession);
        try {
          const data = await api.getAuthSession();
          setAuthSession(data);
          setUsage(data.usage);
          setAuthError(null);
          setStatus('authenticated');
          return true;
        } catch (err) {
          if (err instanceof ApiError) {
            lastError = err.message;
            if (err.status === 401) {
              resetClientWorkspaceState();
              setSession(null);
              if (supabase) {
                await supabase.auth.signOut().catch(() => {});
              }
              setAuthError({ code: err.code, message: err.message });
              setStatus('unauthenticated');
              return false;
            }
            if (err.status === 403 && err.code === 'INVESTIGATOR_NOT_APPROVED') {
              resetClientWorkspaceState();
              setAuthError({ code: err.code, message: err.message });
              setStatus('access_denied');
              return false;
            }
            if (
              err.status === 403 &&
              (err.code === 'GUEST_WORKSPACE_EXPIRED' ||
                err.code === 'GUEST_WORKSPACE_DELETED' ||
                err.code === 'GUEST_MODE_DISABLED')
            ) {
              resetClientWorkspaceState();
              if (supabase && err.code !== 'GUEST_MODE_DISABLED') {
                await supabase.auth.signOut().catch(() => {});
                setSession(null);
              }
              setAuthError({ code: err.code, message: err.message });
              setStatus(err.code === 'GUEST_MODE_DISABLED' ? 'access_denied' : 'guest_expired');
              return false;
            }
            setAuthError({ code: err.code, message: err.message });
          } else {
            lastError = err instanceof Error ? err.message : 'Unable to verify session with TraceMind backend.';
            setAuthError({
              code: 'BACKEND_UNAVAILABLE',
              message: lastError,
            });
          }
          setStatus('access_denied');
          return false;
        }
      })().finally(() => {
        validatingRef.current = null;
      });

      validatingRef.current = task;
      const ok = await task;
      return { ok, error: lastError };
    },
    [resetClientWorkspaceState]
  );

  // Register centralized token & error handlers for api/client.ts
  useEffect(() => {
    registerApiAuthHandlers({
      getAccessToken: async () => {
        if (sessionRef.current?.access_token) {
          return sessionRef.current.access_token;
        }
        if (!supabase) return null;
        const { data } = await supabase.auth.getSession();
        sessionRef.current = data.session ?? null;
        return data.session?.access_token ?? null;
      },
      refreshAccessToken: async () => {
        if (!supabase) return null;
        const { data, error } = await supabase.auth.refreshSession();
        if (error || !data.session) {
          return null;
        }
        sessionRef.current = data.session;
        setSession(data.session);
        return data.session.access_token;
      },
      onUnauthorized: (err) => {
        resetClientWorkspaceState();
        setSession(null);
        setAuthError({ code: err.code || 'SESSION_EXPIRED', message: err.message });
        setStatus(isSupabaseConfigured ? 'unauthenticated' : 'misconfigured');
        if (supabase) {
          void supabase.auth.signOut().catch(() => {});
        }
      },
      onAccessDenied: (err) => {
        setAuthError({ code: err.code, message: err.message });
        if (err.code === 'GUEST_WORKSPACE_EXPIRED' || err.code === 'GUEST_WORKSPACE_DELETED') {
          resetClientWorkspaceState();
          setStatus('guest_expired');
          if (supabase) {
            void supabase.auth.signOut().catch(() => {});
          }
        } else {
          setStatus('access_denied');
        }
      },
      onQuotaExceeded: (err) => {
        setQuotaErrorModal(err);
      },
    });
    return () => registerApiAuthHandlers(null);
  }, [resetClientWorkspaceState]);

  // Initial session restoration + Supabase auth state subscription
  useEffect(() => {
    if (!supabase) {
      setStatus('misconfigured');
      return;
    }
    let mounted = true;
    supabase.auth
      .getSession()
      .then(({ data }) => {
        if (!mounted) return;
        const existing = data.session ?? null;
        if (!existing) {
          setStatus('unauthenticated');
          return;
        }
        void validateBackendSession(existing);
      })
      .catch(() => {
        if (mounted) setStatus('unauthenticated');
      });

    const { data: sub } = supabase.auth.onAuthStateChange((event, nextSession) => {
      if (!mounted) return;
      if (event === 'SIGNED_OUT') {
        resetClientWorkspaceState();
        setSession(null);
        setStatus('unauthenticated');
        return;
      }
      if (event === 'TOKEN_REFRESHED' && nextSession) {
        sessionRef.current = nextSession;
        setSession(nextSession);
        return;
      }
      if (event === 'SIGNED_IN' && nextSession) {
        if (sessionRef.current?.user?.id && sessionRef.current.user.id !== nextSession.user.id) {
          resetClientWorkspaceState();
        }
        void validateBackendSession(nextSession);
      }
    });

    return () => {
      mounted = false;
      sub.subscription.unsubscribe();
    };
  }, [resetClientWorkspaceState, validateBackendSession]);

  const signInWithPassword = useCallback(
    async (email: string, password: string, captchaToken?: string): Promise<{ ok: boolean; error?: string }> => {
      if (!supabase) {
        return { ok: false, error: 'Supabase authentication is not configured in frontend environment.' };
      }
      if (captchaMissing(captchaToken)) return challengeError;
      resetClientWorkspaceState();
      setAuthError(null);
      const { data, error } = await supabase.auth.signInWithPassword({
        email: email.trim(),
        password,
        options: { captchaToken },
      });
      if (error || !data.session) {
        return { ok: false, error: error?.message || 'Sign-in failed. Verify your email and password.' };
      }
      const valid = await validateBackendSession(data.session);
      if (!valid.ok) {
        return { ok: false, error: valid.error || 'Account is not authorized.' };
      }
      return { ok: true };
    },
    [resetClientWorkspaceState, validateBackendSession]
  );

  const continueAsGuest = useCallback(async (captchaToken?: string): Promise<{ ok: boolean; error?: string }> => {
    if (!supabase) {
      return { ok: false, error: 'Supabase authentication is not configured in frontend environment.' };
    }
    setAuthError(null);
    // 1. Check whether an existing valid anonymous guest session already exists so refresh/re-entry preserves workspace
    const { data: existingData } = await supabase.auth.getSession();
    const existing = existingData.session;
    if (existing?.user?.is_anonymous) {
      const okExisting = await validateBackendSession(existing);
      return okExisting.ok
        ? { ok: true }
        : { ok: false, error: okExisting.error || 'Unable to restore your workspace. Retry the connection.' };
    }

    if (captchaMissing(captchaToken)) return challengeError;
    // 2. Otherwise initialize a fresh anonymous Supabase identity
    resetClientWorkspaceState();
    const { data, error } = await supabase.auth.signInAnonymously({ options: { captchaToken } });
    if (error || !data.session) {
      return {
        ok: false,
        error:
          error?.message ||
          'Unable to start guest session. Ensure Anonymous Sign-Ins are enabled in Supabase Auth.',
      };
    }
    const okNew = await validateBackendSession(data.session);
    if (!okNew.ok) {
      return { ok: false, error: okNew.error || 'Guest workspace initialization failed on the backend.' };
    }
    return { ok: true };
  }, [resetClientWorkspaceState, validateBackendSession]);

  const sendPasswordReset = useCallback(async (email: string, captchaToken?: string): Promise<{ ok: boolean; error?: string }> => {
    if (!supabase) {
      return { ok: false, error: 'Supabase authentication is not configured.' };
    }
    if (captchaMissing(captchaToken)) return challengeError;
    const redirectTo = `${window.location.origin}/reset-password`;
    const { error } = await supabase.auth.resetPasswordForEmail(email.trim(), { redirectTo, captchaToken });
    if (error) {
      return { ok: false, error: error.message };
    }
    return { ok: true };
  }, []);

  const updatePassword = useCallback(async (newPassword: string): Promise<{ ok: boolean; error?: string }> => {
    if (!supabase) {
      return { ok: false, error: 'Supabase authentication is not configured.' };
    }
    const { error } = await supabase.auth.updateUser({ password: newPassword });
    if (error) {
      return { ok: false, error: error.message };
    }
    return { ok: true };
  }, []);

  const refreshUsage = useCallback(async (): Promise<UsageSummary | null> => {
    if (!sessionRef.current?.access_token) return null;
    try {
      const next = await api.getUsage();
      setUsage(next);
      return next;
    } catch {
      return null;
    }
  }, []);

  const refreshSessionAndUsage = useCallback(async () => {
    if (sessionRef.current) {
      await validateBackendSession(sessionRef.current);
    }
  }, [validateBackendSession]);

  const acknowledgeGuestPrivacy = useCallback(async () => {
    await api.acknowledgeGuestPrivacy();
    setAuthSession((prev) => (prev ? { ...prev, privacy_acknowledged: true } : prev));
    setUsage((prev) => (prev ? { ...prev, privacy_acknowledged: true } : prev));
  }, []);

  const deleteGuestWorkspace = useCallback(async () => {
    await api.deleteGuestWorkspace();
    await signOut();
  }, [signOut]);

  return (
    <AuthContext.Provider
      value={{
        status,
        isConfigured: isSupabaseConfigured,
        session,
        authSession,
        usage,
        authError,
        quotaErrorModal,
        clearQuotaErrorModal: () => setQuotaErrorModal(null),
        setQuotaErrorModal,
        signInWithPassword,
        continueAsGuest,
        sendPasswordReset,
        updatePassword,
        refreshSessionAndUsage,
        refreshUsage,
        acknowledgeGuestPrivacy,
        deleteGuestWorkspace,
        signOut,
        clearAuthError: () => setAuthError(null),
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside AuthProvider');
  }
  return ctx;
}

export function useOptionalAuth(): AuthContextValue | null {
  return useContext(AuthContext) ?? null;
}
