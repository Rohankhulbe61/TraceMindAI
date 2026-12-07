import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { ThemeProvider } from '../contexts/ThemeContext';
import { WorkspaceProvider } from '../context/WorkspaceContext';
import { AppRoutes } from '../App';

vi.mock('../services/firebase', () => ({
  isFirebaseConfigured: () => false,
  isFirebaseStorageConfigured: () => false,
  getFirebaseServices: () => ({ app: null, db: null, storage: null }),
}));

vi.mock('../services/firestore', () => ({
  syncUserProfileToFirestore: vi.fn(async () => {}),
  fetchUserProfileFromFirestore: vi.fn(async () => null),
  syncInvestigationToFirestore: vi.fn(async () => {}),
  syncEvidenceMetadataToFirestore: vi.fn(async () => {}),
  syncAnalysisArtifactsToFirestore: vi.fn(async () => {}),
  uploadEvidenceToCloudStorage: vi.fn(async () => 'users/local-default/evidence/test.txt'),
}));

const mockProfile = {
  uid: 'local-default',
  email: 'investigator@local.tracemind',
  display_name: 'Lead Investigator',
  photo_url: '',
  workspace_name: 'Digital Forensics Workspace',
  role: 'Cybercrime Investigator',
  storage_mode: 'LOCAL' as const,
  theme_preference: 'dark' as const,
  onboarding_completed: true,
  weight_semantic: 0.45,
  weight_entity: 0.35,
  weight_temporal: 0.2,
  correlation_threshold: 0.38,
  default_timezone: 'Asia/Kolkata',
  created_at: '2026-03-14T11:00:00Z',
  updated_at: '2026-03-14T11:00:00Z',
};

const mockDashboardEmpty = {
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
};

const mockInvestigations = [
  {
    id: 'DEMO-TEST01',
    owner_uid: 'local-default',
    title: 'Multi-Channel Cyber-Enabled Financial Fraud Investigation [SYNTHETIC DEMO]',
    description: 'Synthetic demo',
    notes: '',
    status: 'ACTIVE' as const,
    is_demo: true,
    last_analyzed_at: '2026-03-14T11:30:00Z',
    created_at: '2026-03-14T11:00:00Z',
    updated_at: '2026-03-14T11:30:00Z',
    evidence_count: 8,
    record_count: 14,
    finding_count: 12,
    pending_review_count: 12,
  },
];

function renderApp(initialRoute = '/') {
  return render(
    <ThemeProvider>
      <MemoryRouter initialEntries={[initialRoute]}>
        <WorkspaceProvider>
          <AppRoutes />
        </WorkspaceProvider>
      </MemoryRouter>
    </ThemeProvider>
  );
}

describe('TraceMind AI Direct Local Workspace Tests', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it('opens directly to the Dashboard without a login gate and displays onboarding guidance', async () => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/profile')) return new Response(JSON.stringify(mockProfile), { status: 200 });
      if (url.includes('/api/investigations')) return new Response(JSON.stringify([]), { status: 200 });
      if (url.includes('/api/notifications')) return new Response(JSON.stringify([]), { status: 200 });
      if (url.includes('/api/dashboard')) return new Response(JSON.stringify(mockDashboardEmpty), { status: 200 });
      return new Response(JSON.stringify({}), { status: 200 });
    }) as typeof fetch;

    renderApp('/');

    await waitFor(() => {
      expect(screen.getByText('Welcome to TraceMind AI')).toBeInTheDocument();
    });

    expect(screen.queryByText(/Continue with Google/i)).not.toBeInTheDocument();
    expect(screen.getByText('Create New Investigation')).toBeInTheDocument();
    expect(screen.getByText('Upload Evidence')).toBeInTheDocument();
    expect(screen.getByText('Load Demo Investigation')).toBeInTheDocument();
    expect(screen.getByText('Evidence Intelligence')).toBeInTheDocument();
    expect(screen.getByText('ChronoTrace')).toBeInTheDocument();
    expect(screen.getByText('EvidenceX')).toBeInTheDocument();
    expect(screen.getByText('Verification Centre')).toBeInTheDocument();
  });

  it('renders Verification Centre and submits human review decision', async () => {
    const reviewMock = vi.fn();
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes('/api/profile')) return new Response(JSON.stringify(mockProfile), { status: 200 });
      if (url.includes('/api/investigations')) return new Response(JSON.stringify(mockInvestigations), { status: 200 });
      if (url.includes('/api/notifications')) return new Response(JSON.stringify([]), { status: 200 });
      if (url.includes('/api/verification/DEMO-TEST01')) {
        return new Response(
          JSON.stringify({
            investigation_id: 'DEMO-TEST01',
            observed_facts: [],
            correlated_findings: [
              {
                id: 'FND-100',
                investigation_id: 'DEMO-TEST01',
                ecve_level: 'CORRELATED_FINDING',
                title: 'Potential cross-source link: email_001.eml <-> chat_001.txt',
                extracted_information: 'Payment initiated vs transfer request submitted.',
                evidence_ids_json: ['EVD-1', 'EVD-2'],
                source_filename: 'email_001.eml, chat_001.txt',
                source_record_id: 'REC-1',
                page_or_timestamp: 'Body Paragraph 1 / Line 2',
                matching_methodology: 'semantic_similarity (0.81)',
                supporting_records_json: [],
                algorithmic_score: 0.78,
                score_breakdown_json: {},
                uncertainty_indicator: 'LOW_UNCERTAINTY',
                review_status: 'PENDING',
                reviewer_notes: '',
                reviewed_at: null,
                created_at: '2026-03-14T11:30:00Z',
              },
            ],
            investigative_hypotheses: [],
            audit_logs: [],
          }),
          { status: 200 }
        );
      }
      if (url.includes('/api/verification/FND-100/review') && init?.method === 'POST') {
        reviewMock(JSON.parse(String(init.body)));
        return new Response(
          JSON.stringify({ updated_id: 'FND-100', review_status: 'ACCEPTED', audit_id: 'AUD-1' }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    }) as typeof fetch;

    renderApp('/verification');

    await waitFor(() => {
      expect(screen.getByText('Potential cross-source link: email_001.eml <-> chat_001.txt')).toBeInTheDocument();
    });

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /Accept/i }));

    await waitFor(() => {
      expect(reviewMock).toHaveBeenCalledWith(
        expect.objectContaining({
          review_status: 'ACCEPTED',
          target_type: 'ECVE_FINDING',
        })
      );
    });
  });

  it('renders ChronoTrace discrepancies and opens Evidence Source Inspector on click', async () => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/profile')) return new Response(JSON.stringify(mockProfile), { status: 200 });
      if (url.includes('/api/investigations')) return new Response(JSON.stringify(mockInvestigations), { status: 200 });
      if (url.includes('/api/notifications')) return new Response(JSON.stringify([]), { status: 200 });
      if (url.includes('/api/timeline/DEMO-TEST01')) {
        return new Response(
          JSON.stringify({
            investigation_id: 'DEMO-TEST01',
            total_events: 1,
            valid_count: 0,
            missing_timestamp_count: 0,
            discrepancy_count: 1,
            events: [
              {
                id: 'EVT-1',
                investigation_id: 'DEMO-TEST01',
                evidence_id: 'EVD-1',
                record_id: 'REC-1',
                source_filename: 'server_logs.csv',
                source_location: 'Row 1',
                description: 'Executed TXN-2048 from ACC-7712 to ACC-9941',
                event_category: 'TRANSACTION',
                original_timestamp: '2026-03-14 09:00:00 IST',
                normalized_timestamp: '2026-03-14T03:30:00Z',
                timezone_info: 'IST',
                timestamp_status: 'DISCREPANCY_FLAGGED',
                discrepancy_note: 'Chronological inversion detected vs email_001.eml (10:30 IST).',
                uncertainty_note: 'Parsed from original timestamp',
                confidence_indicator: 0.85,
                review_status: 'PENDING',
              },
            ],
          }),
          { status: 200 }
        );
      }
      if (url.includes('/api/evidence/EVD-1/preview')) {
        return new Response(
          JSON.stringify({
            evidence: {
              id: 'EVD-1',
              owner_uid: 'local-default',
              investigation_id: 'DEMO-TEST01',
              original_filename: 'server_logs.csv',
              file_format: 'CSV',
              mime_type: 'text/csv',
              file_size: 256,
              sha256_hash: 'a'.repeat(64),
              storage_mode: 'LOCAL',
              processing_status: 'PROCESSED',
              extraction_status: 'EXTRACTED',
              metadata_json: { row_count: 2 },
              error_message: null,
              uploaded_at: '2026-03-14T11:00:00Z',
              record_count: 1,
            },
            extracted_text: 'Row 1: Executed TXN-2048',
            records: [],
          }),
          { status: 200 }
        );
      }
      if (url.includes('/api/evidence/EVD-1/integrity')) {
        return new Response(
          JSON.stringify({
            evidence_id: 'EVD-1',
            original_filename: 'server_logs.csv',
            stored_sha256: 'a'.repeat(64),
            original_copy_sha256: 'a'.repeat(64),
            working_copy_sha256: 'a'.repeat(64),
            original_exists: true,
            working_exists: true,
            integrity_verified: true,
            checked_at: '2026-03-14T11:30:00Z',
            disclaimer: 'Prototype check',
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    }) as typeof fetch;

    renderApp('/chronotrace');

    await waitFor(() => {
      expect(screen.getByText(/ChronoTrace — Incident Timeline Reconstruction/i)).toBeInTheDocument();
      expect(screen.getAllByText(/Executed TXN-2048 from ACC-7712 to ACC-9941/i).length).toBeGreaterThanOrEqual(1);
    });

    const user = userEvent.setup();
    await user.click(screen.getAllByText(/Executed TXN-2048 from ACC-7712 to ACC-9941/i)[0]);

    await waitFor(() => {
      expect(screen.getByText('Source Evidence Inspector')).toBeInTheDocument();
      expect(screen.getByText('SHA-256 Verified')).toBeInTheDocument();
    });
  });

  it('renders EvidenceX side-by-side comparison cards', async () => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/profile')) return new Response(JSON.stringify(mockProfile), { status: 200 });
      if (url.includes('/api/investigations')) return new Response(JSON.stringify(mockInvestigations), { status: 200 });
      if (url.includes('/api/notifications')) return new Response(JSON.stringify([]), { status: 200 });
      if (url.includes('/api/consistency/DEMO-TEST01')) {
        return new Response(
          JSON.stringify({
            investigation_id: 'DEMO-TEST01',
            total_findings: 1,
            by_type: { TRANSACTION_MISMATCH: 1 },
            findings: [
              {
                id: 'CON-1',
                investigation_id: 'DEMO-TEST01',
                inconsistency_type: 'TRANSACTION_MISMATCH',
                title: 'Transaction amount discrepancy for TXN-2048',
                explanation: 'Amounts differ (₹25,000 vs ₹35,000) and require human review.',
                severity: 'HIGH',
                uncertainty_indicator: 'MODERATE_UNCERTAINTY',
                record_a_id: 'REC-A',
                record_a_evidence_id: 'EVD-A',
                record_a_source: 'email_001.eml',
                record_a_location: 'Body Paragraph 1',
                record_a_summary: 'TXN-2048 ₹25,000',
                record_b_id: 'REC-B',
                record_b_evidence_id: 'EVD-B',
                record_b_source: 'transaction_report.csv',
                record_b_location: 'Row 1',
                record_b_summary: 'TXN-2048 ₹35,000',
                matching_methodology: 'Exact Transaction ID match + numeric comparison',
                review_status: 'PENDING',
                reviewer_notes: '',
                created_at: '2026-03-14T11:30:00Z',
              },
            ],
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    }) as typeof fetch;

    renderApp('/evidencex');

    await waitFor(() => {
      expect(screen.getByText('Transaction amount discrepancy for TXN-2048')).toBeInTheDocument();
      expect(screen.getByText('TXN-2048 ₹25,000')).toBeInTheDocument();
      expect(screen.getByText('TXN-2048 ₹35,000')).toBeInTheDocument();
    });
  });

  it('renders Evidence Gap Analysis and submits gap resolution status', async () => {
    let savedStatus: string | null = null;
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes('/api/profile')) return new Response(JSON.stringify(mockProfile), { status: 200 });
      if (url.includes('/api/investigations')) return new Response(JSON.stringify(mockInvestigations), { status: 200 });
      if (url.includes('/api/notifications')) return new Response(JSON.stringify([]), { status: 200 });
      if (url.includes('/api/gaps/GAP-1/review')) {
        const body = JSON.parse(String(init?.body || '{}'));
        savedStatus = body.resolution_status;
        return new Response(
          JSON.stringify({
            id: 'GAP-1',
            investigation_id: 'DEMO-TEST01',
            gap_fingerprint: 'fp1',
            gap_category: 'MISSING_TRANSACTION_CONFIRMATION',
            title: 'Transaction TXN-2048 lacks settlement confirmation',
            description: 'No corroborating bank settlement record was found in the uploaded evidence collection.',
            severity: 'HIGH',
            expected_evidence_type: 'Bank settlement ledger',
            related_entities_json: [{ type: 'TRANSACTION_ID', value: 'TXN-2048' }],
            related_record_ids_json: ['REC-1'],
            supporting_sources_json: [
              {
                evidence_id: 'EVD-1',
                record_id: 'REC-1',
                source_filename: 'email_001.eml',
                location: 'Body 1',
                excerpt: 'TXN-2048 transfer',
              },
            ],
            detection_method: 'Cross-source transaction check',
            confidence_indicator: 0.86,
            uncertainty_note: 'May reside externally.',
            resolution_status: savedStatus || 'NEW',
            reviewer_notes: body.reviewer_notes || '',
            reviewed_at: '2026-05-12T10:00:00Z',
            created_at: '2026-05-12T09:00:00Z',
            updated_at: '2026-05-12T10:00:00Z',
          }),
          { status: 200 }
        );
      }
      if (url.includes('/api/gaps/DEMO-TEST01')) {
        return new Response(
          JSON.stringify({
            investigation_id: 'DEMO-TEST01',
            total_gaps: 1,
            by_category: { MISSING_TRANSACTION_CONFIRMATION: 1 },
            by_status: { NEW: 1 },
            gaps: [
              {
                id: 'GAP-1',
                investigation_id: 'DEMO-TEST01',
                gap_fingerprint: 'fp1',
                gap_category: 'MISSING_TRANSACTION_CONFIRMATION',
                title: 'Transaction TXN-2048 lacks settlement confirmation',
                description: 'No corroborating bank settlement record was found in the uploaded evidence collection.',
                severity: 'HIGH',
                expected_evidence_type: 'Bank settlement ledger',
                related_entities_json: [{ type: 'TRANSACTION_ID', value: 'TXN-2048' }],
                related_record_ids_json: ['REC-1'],
                supporting_sources_json: [
                  {
                    evidence_id: 'EVD-1',
                    record_id: 'REC-1',
                    source_filename: 'email_001.eml',
                    location: 'Body 1',
                    excerpt: 'TXN-2048 transfer',
                  },
                ],
                detection_method: 'Cross-source transaction check',
                confidence_indicator: 0.86,
                uncertainty_note: 'May reside externally.',
                resolution_status: savedStatus || 'NEW',
                reviewer_notes: '',
                reviewed_at: null,
                created_at: '2026-05-12T09:00:00Z',
                updated_at: '2026-05-12T09:00:00Z',
              },
            ],
            history: [],
          }),
          { status: 200 }
        );
      }
      if (url.includes('/api/readiness/DEMO-TEST01')) {
        return new Response(
          JSON.stringify({
            id: 'RDY-1',
            investigation_id: 'DEMO-TEST01',
            readiness_level: 'REVIEW_RECOMMENDED',
            readiness_label: 'Review recommended',
            readiness_score: 74,
            factors_json: { open_gaps_count: 1 },
            explanation: '1 open gap requires verification.',
            computed_at: '2026-05-12T09:00:00Z',
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    }) as typeof fetch;

    renderApp('/gaps');

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Evidence Gap Analysis' })).toBeInTheDocument();
      expect(screen.getByText('Transaction TXN-2048 lacks settlement confirmation')).toBeInTheDocument();
    });

    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText('Status for GAP-1'), 'EXPLAINED');
    await user.click(screen.getByRole('button', { name: /Save Gap Status/i }));

    await waitFor(() => {
      expect(savedStatus).toBe('EXPLAINED');
    });
  });
});
