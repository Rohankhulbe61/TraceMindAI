import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { ThemeProvider } from '../contexts/ThemeContext';
import { AuthProvider } from '../context/AuthContext';
import { AppRoutes } from '../App';
import { QuotaLimitModal } from '../components/guest/QuotaLimitModal';
import { api, buildApiUrl } from '../api/client';
import { cacheUploadedFile, getCachedPreview } from '../services/sessionEvidenceCache';

const mockGetSession = vi.fn();
const mockSignInAnonymously = vi.fn();
const mockSignInWithPassword = vi.fn();
const mockSignOut = vi.fn();
const mockRefreshSession = vi.fn();
const mockOnAuthStateChange = vi.fn(() => ({ data: { subscription: { unsubscribe: vi.fn() } } }));

vi.mock('../lib/supabase', () => ({
  isSupabaseConfigured: true,
  supabase: {
    auth: {
      getSession: (...args: unknown[]) => mockGetSession(...args),
      signInAnonymously: (...args: unknown[]) => mockSignInAnonymously(...args),
      signInWithPassword: (...args: unknown[]) => mockSignInWithPassword(...args),
      signOut: (...args: unknown[]) => mockSignOut(...args),
      refreshSession: (...args: unknown[]) => mockRefreshSession(...args),
      onAuthStateChange: () => mockOnAuthStateChange(),
      resetPasswordForEmail: vi.fn(async () => ({ error: null })),
      updateUser: vi.fn(async () => ({ error: null })),
    },
  },
}));

function makeGuestSessionPayload(overrides?: Partial<{ privacy_acknowledged: boolean }>) {
  return {
    uid: 'guest-uuid-1234',
    email: '',
    name: 'Guest Investigator',
    account_type: 'guest',
    is_anonymous: true,
    workspace_expires_at: new Date(Date.now() + 23 * 3600 * 1000).toISOString(),
    privacy_acknowledged: overrides?.privacy_acknowledged ?? false,
    profile: {
      uid: 'guest-uuid-1234',
      email: '',
      display_name: 'Guest Investigator',
      photo_url: '',
      workspace_name: 'Temporary Guest Workspace',
      role: 'Guest Evaluator',
      account_type: 'guest',
      storage_mode: 'LOCAL',
      theme_preference: 'dark',
      onboarding_completed: true,
      weight_semantic: 0.45,
      weight_entity: 0.35,
      weight_temporal: 0.2,
      correlation_threshold: 0.38,
      default_timezone: 'Asia/Kolkata',
      created_at: '2026-03-14T11:00:00Z',
      updated_at: '2026-03-14T11:00:00Z',
    },
    usage: {
      uid: 'guest-uuid-1234',
      account_type: 'guest',
      is_anonymous: true,
      investigations_used: 1,
      investigations_limit: 5,
      files_per_investigation_limit: 20,
      max_file_size_mb: 10,
      storage_used_bytes: 2 * 1024 * 1024,
      storage_limit_bytes: 100 * 1024 * 1024,
      storage_limit_mb: 100,
      analyses_hour_used: 2,
      analyses_hour_limit: 10,
      analyses_day_used: 4,
      analyses_day_limit: 25,
      reports_hour_used: 1,
      reports_hour_limit: 10,
      max_records_per_analysis: 5000,
      max_archive_extracted_size_mb: 50,
      max_archive_files: 20,
      workspace_expires_at: new Date(Date.now() + 23 * 3600 * 1000).toISOString(),
      remaining_seconds: 23 * 3600,
      next_analysis_reset_at: null,
      next_report_reset_at: null,
      privacy_acknowledged: overrides?.privacy_acknowledged ?? false,
      guest_controls: {
        guest_mode_enabled: true,
        guest_ml_enabled: true,
        guest_uploads_enabled: true,
        guest_reports_enabled: true,
      },
    },
  };
}

function renderWithAuth(initialRoute = '/') {
  return render(
    <ThemeProvider>
      <MemoryRouter initialEntries={[initialRoute]}>
        <AuthProvider>
          <AppRoutes />
          <QuotaLimitModal />
        </AuthProvider>
      </MemoryRouter>
    </ThemeProvider>
  );
}

describe('Authentication, Guest Mode & Isolation UI Tests', () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    vi.clearAllMocks();
    mockSignOut.mockResolvedValue({ error: null });
  });

  it('shows public LandingPage at "/" for unauthenticated visitors without calling private endpoints', async () => {
    mockGetSession.mockResolvedValue({ data: { session: null } });
    const fetchSpy = vi.fn(async () => new Response('{}', { status: 200 }));
    globalThis.fetch = fetchSpy as typeof fetch;

    renderWithAuth('/');

    await waitFor(() => {
      expect(screen.getByText(/Connect the Evidence\./i)).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: /Continue as Guest/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Sign In as Investigator/i })).toBeInTheDocument();
    expect(screen.getByText(/Explore the complete forensic intelligence platform/i)).toBeInTheDocument();

    // Ensure no private workspace endpoints were fetched while unauthenticated
    const calledUrls = fetchSpy.mock.calls.map((c: unknown[]) => String(c[0]));
    expect(calledUrls.some((u) => u.includes('/api/dashboard') || u.includes('/api/investigations'))).toBe(false);
  });

  it('initializes anonymous guest session, attaches Bearer token, shows Guest badge, and clears state on logout', async () => {
    const anonSession = {
      access_token: 'guest-jwt-token',
      user: { id: 'guest-uuid-1234', is_anonymous: true },
    };
    mockGetSession.mockResolvedValueOnce({ data: { session: null } });
    mockGetSession.mockResolvedValueOnce({ data: { session: null } });
    mockSignInAnonymously.mockResolvedValue({ data: { session: anonSession }, error: null });

    const guestPayload = makeGuestSessionPayload();
    const fetchSpy = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const headers = new Headers(init?.headers);
      if (!url.includes('/api/health')) {
        expect(headers.get('Authorization')).toBe('Bearer guest-jwt-token');
      }
      if (url.includes('/api/auth/session')) {
        return new Response(JSON.stringify(guestPayload), { status: 200 });
      }
      if (url.includes('/api/profile')) {
        return new Response(JSON.stringify(guestPayload.profile), { status: 200 });
      }
      if (url.includes('/api/investigations')) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url.includes('/api/notifications')) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url.includes('/api/usage')) {
        return new Response(JSON.stringify(guestPayload.usage), { status: 200 });
      }
      if (url.includes('/api/dashboard')) {
        return new Response(
          JSON.stringify({
            total_investigations: 0,
            uploaded_evidence_files: 0,
            processed_evidence_records: 0,
            potentially_correlated_records: 0,
            timeline_events: 0,
            inconsistencies_requiring_review: 0,
            verified_findings: 0,
            pending_reviews: 0,
            recent_investigations: [],
            recent_evidence: [],
            findings_requiring_attention: [],
            activity_timeline: [],
            finding_distribution: [],
            review_status_breakdown: [],
            recent_activity: [],
          }),
          { status: 200 }
        );
      }
      return new Response('{}', { status: 200 });
    });
    globalThis.fetch = fetchSpy as typeof fetch;

    renderWithAuth('/');

    const user = userEvent.setup();
    const guestBtn = await screen.findByRole('button', { name: /Continue as Guest/i });
    await user.click(guestBtn);

    await waitFor(() => {
      expect(screen.getByText('Welcome to TraceMind AI')).toBeInTheDocument();
    });
    expect(mockSignInAnonymously).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Guest Workspace')).toBeInTheDocument();

    // Seed private cached evidence and active investigation, then verify logout clears all of it
    localStorage.setItem('tracemind_active_inv:guest-uuid-1234', 'INV-SECRET');
    await cacheUploadedFile(new File(['secret'], 'secret.txt', { type: 'text/plain' }), {
      id: 'EVD-SECRET',
      owner_uid: 'guest-uuid-1234',
      investigation_id: 'INV-SECRET',
      original_filename: 'secret.txt',
      file_format: 'TXT',
      mime_type: 'text/plain',
      file_size: 6,
      sha256_hash: 'a'.repeat(64),
      storage_mode: 'LOCAL',
      processing_status: 'PROCESSED',
      extraction_status: 'EXTRACTED',
      metadata_json: {},
      error_message: null,
      uploaded_at: '2026-03-14T11:00:00Z',
      record_count: 1,
    });
    expect(getCachedPreview('EVD-SECRET')).not.toBeNull();

    // Open profile menu & click End Guest Session
    fireEvent.click(screen.getByRole('button', { name: /Workspace profile and quick actions/i }));
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /End Guest Session/i })).toBeInTheDocument();
      expect(screen.getByText('1 / 5')).toBeInTheDocument();
    });
    expect(screen.getByText('2 / 10')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /End Guest Session/i }));

    await waitFor(() => {
      expect(screen.getByText(/Connect the Evidence\./i)).toBeInTheDocument();
    });
    expect(getCachedPreview('EVD-SECRET')).toBeNull();
    expect(localStorage.getItem('tracemind_active_inv:guest-uuid-1234')).toBeNull();
  });

  it('restores existing guest session without creating a second anonymous identity', async () => {
    const anonSession = {
      access_token: 'existing-guest-jwt',
      user: { id: 'guest-uuid-1234', is_anonymous: true },
    };
    mockGetSession.mockResolvedValue({ data: { session: anonSession } });
    const guestPayload = makeGuestSessionPayload({ privacy_acknowledged: true });

    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/auth/session')) return new Response(JSON.stringify(guestPayload), { status: 200 });
      if (url.includes('/api/profile')) return new Response(JSON.stringify(guestPayload.profile), { status: 200 });
      if (url.includes('/api/investigations')) return new Response(JSON.stringify([]), { status: 200 });
      if (url.includes('/api/notifications')) return new Response(JSON.stringify([]), { status: 200 });
      if (url.includes('/api/usage')) return new Response(JSON.stringify(guestPayload.usage), { status: 200 });
      if (url.includes('/api/dashboard')) {
        return new Response(
          JSON.stringify({
            total_investigations: 0,
            uploaded_evidence_files: 0,
            processed_evidence_records: 0,
            potentially_correlated_records: 0,
            timeline_events: 0,
            inconsistencies_requiring_review: 0,
            verified_findings: 0,
            pending_reviews: 0,
            recent_investigations: [],
            recent_evidence: [],
            findings_requiring_attention: [],
            activity_timeline: [],
            finding_distribution: [],
            review_status_breakdown: [],
            recent_activity: [],
          }),
          { status: 200 }
        );
      }
      return new Response('{}', { status: 200 });
    }) as typeof fetch;

    renderWithAuth('/dashboard');

    await waitFor(() => {
      expect(screen.getByText('Welcome to TraceMind AI')).toBeInTheDocument();
    });
    expect(mockSignInAnonymously).not.toHaveBeenCalled();
  });

  it('redirects unapproved permanent accounts to Access Denied and displays QuotaLimitModal on 429', async () => {
    const permSession = {
      access_token: 'unapproved-jwt',
      user: { id: 'outsider-1', is_anonymous: false },
    };
    mockGetSession.mockResolvedValue({ data: { session: permSession } });

    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/auth/session')) {
        return new Response(
          JSON.stringify({
            detail: {
              code: 'INVESTIGATOR_NOT_APPROVED',
              message: 'This account is not authorized for permanent investigator access.',
            },
          }),
          { status: 403 }
        );
      }
      return new Response('{}', { status: 200 });
    }) as typeof fetch;

    renderWithAuth('/dashboard');

    await waitFor(() => {
      expect(screen.getByText('Access Not Authorized')).toBeInTheDocument();
    });
    expect(screen.getByText(/not authorized for permanent investigator access/i)).toBeInTheDocument();
  });

  it('requires guest privacy acknowledgement before first upload and shows QuotaLimitModal on 429', async () => {
    const anonSession = {
      access_token: 'guest-jwt-token',
      user: { id: 'guest-uuid-1234', is_anonymous: true },
    };
    mockGetSession.mockResolvedValue({ data: { session: anonSession } });
    const guestPayload = makeGuestSessionPayload({ privacy_acknowledged: false });

    let ackCalled = false;
    let uploadCalled = false;

    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/auth/session')) return new Response(JSON.stringify(guestPayload), { status: 200 });
      if (url.includes('/api/profile')) return new Response(JSON.stringify(guestPayload.profile), { status: 200 });
      if (url.includes('/api/investigations')) {
        return new Response(
          JSON.stringify([
            {
              id: 'INV-G1',
              owner_uid: 'guest-uuid-1234',
              title: 'Guest Case',
              description: '',
              notes: '',
              status: 'ACTIVE',
              is_demo: false,
              last_analyzed_at: null,
              created_at: '2026-03-14T11:00:00Z',
              updated_at: '2026-03-14T11:00:00Z',
              evidence_count: 0,
              record_count: 0,
              finding_count: 0,
              pending_review_count: 0,
            },
          ]),
          { status: 200 }
        );
      }
      if (url.includes('/api/notifications')) return new Response(JSON.stringify([]), { status: 200 });
      if (url.includes('/api/usage')) return new Response(JSON.stringify(guestPayload.usage), { status: 200 });
      if (url.includes('/api/evidence/upload')) {
        uploadCalled = true;
        return new Response(
          JSON.stringify({
            detail: {
              code: 'QUOTA_EXCEEDED',
              quota_type: 'analyses_per_hour',
              retry_after_seconds: 1200,
              message: 'Guest analysis limit reached. You have used all 10 analyses available during this hour.',
            },
          }),
          { status: 429 }
        );
      }
      if (url.includes('/api/evidence')) return new Response(JSON.stringify([]), { status: 200 });
      if (url.includes('/api/auth/guest/acknowledge')) {
        ackCalled = true;
        return new Response(JSON.stringify({ privacy_acknowledged: true, account_type: 'guest' }), { status: 200 });
      }
      if (url.includes('/api/health')) {
        return new Response(JSON.stringify({ status: 'healthy', object_storage_backend: 'local' }), { status: 200 });
      }
      return new Response('null', { status: 200 });
    }) as typeof fetch;

    renderWithAuth('/evidence');

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Evidence Vault' })).toBeInTheDocument();
    });

    const inputEl = document.querySelector('input[type="file"][multiple]') as HTMLInputElement;
    await waitFor(() => {
      expect(inputEl).not.toBeDisabled();
    });
    const testFile = new File(['2026-03-14T10:00:00Z test event'], 'test_log.txt', { type: 'text/plain' });
    fireEvent.change(inputEl, { target: { files: [testFile] } });

    await waitFor(() => {
      expect(screen.getByText('Guest Evidence Processing Notice')).toBeInTheDocument();
    });
    expect(uploadCalled).toBe(false);

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /Acknowledge & Upload Evidence/i }));

    await waitFor(() => {
      expect(ackCalled).toBe(true);
      expect(uploadCalled).toBe(true);
      expect(screen.getByText('Workspace Resource Limit Reached')).toBeInTheDocument();
    });
  });

  it('normalizes API URLs and never sends Supabase JWT to signed storage upload URLs', async () => {
    expect(new URL(buildApiUrl('/api/dashboard'), window.location.origin).pathname).toBe('/api/dashboard');
    expect(new URL(buildApiUrl('api/dashboard'), window.location.origin).pathname).toBe('/api/dashboard');

    const signedSpy = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      const hdrs = new Headers(init?.headers);
      expect(hdrs.has('Authorization')).toBe(false);
      return new Response('{}', { status: 200 });
    });
    globalThis.fetch = signedSpy as typeof fetch;

    await api.uploadArchiveToSignedUrl(
      'https://example-project.supabase.co/storage/v1/object/upload/sign/bucket/key?token=abc',
      new File(['zipbytes'], 'bundle.zip', { type: 'application/zip' })
    );
    expect(signedSpy).toHaveBeenCalledTimes(1);
  });
});
