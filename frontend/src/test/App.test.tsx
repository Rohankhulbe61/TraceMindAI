import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { ThemeProvider, useTheme } from '../contexts/ThemeContext';
import { WorkspaceProvider, useWorkspace, TOAST_AUTO_DISMISS_MS } from '../context/WorkspaceContext';
import { AppRoutes } from '../App';
import { GlassPanel, GlassPopover } from '../components/GlassUI';
import { GlassSearchPalette } from '../components/GlassSearchPalette';
import { Layout } from '../components/Layout';
import { ArchiveImportModal } from '../components/ArchiveImportModal';
import { GraphNodePreview } from '../components/graph/GraphNodePreview';
import { GraphRelationshipTooltip } from '../components/graph/GraphRelationshipTooltip';
import { GraphNodeDetailPanel } from '../components/graph/GraphNodeDetailPanel';
import { StatusBadge } from '../components/StatusBadge';
import { CaseAnalyticsSection, CHART_PALETTE } from '../components/analytics/CaseAnalyticsSection';
import { EvidenceViewerModal } from '../components/EvidenceViewerModal';
import { EvidenceRepositoryPage } from '../pages/EvidenceRepositoryPage';
import { api, ApiError } from '../api/client';
import { cacheUploadedFile } from '../services/sessionEvidenceCache';

vi.mock('../context/AuthContext', () => ({
  AuthProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  useAuth: () => ({
    status: 'authenticated',
    isConfigured: true,
    session: { access_token: 'mock-token' },
    authSession: {
      uid: 'test-investigator-uid',
      email: 'investigator@tracemind.test',
      name: 'Test Investigator',
      account_type: 'investigator',
      is_anonymous: false,
      workspace_expires_at: null,
      privacy_acknowledged: true,
    },
    usage: null,
    authError: null,
    quotaErrorModal: null,
    clearQuotaErrorModal: vi.fn(),
    setQuotaErrorModal: vi.fn(),
    signInWithPassword: vi.fn(),
    continueAsGuest: vi.fn(),
    sendPasswordReset: vi.fn(),
    updatePassword: vi.fn(),
    refreshSessionAndUsage: vi.fn(),
    refreshUsage: vi.fn(),
    acknowledgeGuestPrivacy: vi.fn(),
    deleteGuestWorkspace: vi.fn(),
    signOut: vi.fn(),
    clearAuthError: vi.fn(),
  }),
  useOptionalAuth: () => null,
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

  it('renders authenticated Dashboard onboarding guidance when workspace is empty', async () => {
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
    expect(screen.getByText('TraceMind Core')).toBeInTheDocument();
    expect(screen.getByText('ChronoTrace')).toBeInTheDocument();
    expect(screen.getByText('EvidenceX')).toBeInTheDocument();
    expect(screen.getByText('ECVE')).toBeInTheDocument();
  });

  it('renders Verification Centre and submits human review decision', async () => {
    vi.spyOn(api, 'getIpdr').mockRejectedValue(new ApiError({ status: 404, message: 'No IPDR analysis' }));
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
    vi.spyOn(api, 'getIpdr').mockRejectedValue(new ApiError({ status: 404, message: 'No IPDR analysis' }));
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
    vi.spyOn(api, 'getIpdr').mockRejectedValue(new ApiError({ status: 404, message: 'No IPDR analysis' }));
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

  it('opens frosted GlassSearchPalette, displays grouped hits with highlights, and supports keyboard escape', async () => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/profile')) return new Response(JSON.stringify(mockProfile), { status: 200 });
      if (url.includes('/api/investigations')) return new Response(JSON.stringify([]), { status: 200 });
      if (url.includes('/api/notifications')) return new Response(JSON.stringify([]), { status: 200 });
      if (url.includes('/api/dashboard')) return new Response(JSON.stringify(mockDashboardEmpty), { status: 200 });
      if (url.includes('/api/search?q=')) {
        return new Response(
          JSON.stringify({
            query: 'TXN-2048',
            hits: [
              {
                category: 'FINDING',
                id: 'FND-2048',
                investigation_id: 'DEMO-TEST01',
                title: 'Transaction TXN-2048 discrepancy',
                subtitle: 'Detected in email_001.eml',
                route: '/evidencex',
              },
            ],
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    }) as typeof fetch;

    renderApp('/');
    const user = userEvent.setup();
    await waitFor(() => expect(screen.getByText('Welcome to TraceMind AI')).toBeInTheDocument());

    await user.click(screen.getByLabelText('Search investigations, evidence, entities'));
    const input = await screen.findByLabelText('Search investigations, evidence records, entities');
    await user.type(input, 'TXN-2048');

    await waitFor(() => {
      expect(screen.getByText('Findings')).toBeInTheDocument();
      expect(screen.getByText('Detected in email_001.eml')).toBeInTheDocument();
    });

    await user.keyboard('{Escape}');
    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: 'Global investigation search' })).not.toBeInTheDocument();
    });
  });

  it('renders GraphNodePreview, GraphRelationshipTooltip, and contextual GraphNodeDetailPanel actions', async () => {
    const personNode = {
      id: 'ent:PERSON:rohan mehta',
      category: 'Person',
      label: 'Rohan Mehta',
      data: {
        entity_type: 'PERSON',
        normalized_value: 'rohan mehta',
        source_files: ['email_001.eml', 'chat_001.txt'],
        mentions: [
          {
            record_id: 'REC-1',
            evidence_id: 'EV-1',
            source_filename: 'email_001.eml',
            location: 'Body',
            excerpt: 'Rohan Mehta requested TXN-2048.',
          },
        ],
        verification_status: 'EXTRACTED',
      },
    };
    const fileNode = {
      id: 'ev:EV-1',
      category: 'Evidence file',
      label: 'email_001.eml',
      data: { evidence_id: 'EV-1', file_format: 'EML', verification_status: 'PROCESSED' },
    };
    const edge = {
      id: 'edge-1',
      source: personNode.id,
      target: fileNode.id,
      category: 'Mentioned in',
      label: 'Mentioned in',
      data: {
        relationship_type: 'Mentioned in',
        matching_method: 'spacy_ner',
        similarity_score: 0.92,
        review_status: 'OBSERVED',
        supporting_evidence: [],
      },
    };

    const onSelectNode = vi.fn();
    const onOpenEvidence = vi.fn();
    const onClose = vi.fn();
    const user = userEvent.setup();

    render(
      <div className="relative w-[600px] h-[400px]">
        <GraphNodePreview
          node={personNode}
          connectedNodes={[{ node: fileNode, relationship: 'Mentioned in' }]}
          anchor={{ x: 180, y: 160 }}
          containerBounds={{ width: 600, height: 400 }}
        />
        <GraphRelationshipTooltip
          edge={edge}
          sourceNode={personNode}
          targetNode={fileNode}
          anchor={{ x: 300, y: 200 }}
          containerBounds={{ width: 600, height: 400 }}
        />
        <GraphNodeDetailPanel
          selectedNode={personNode}
          selectedEdge={null}
          allNodes={[personNode, fileNode]}
          relationships={[{ edge, otherNode: fileNode, direction: 'outgoing' }]}
          shortestPathIds={[]}
          pathTargetId=""
          onSelectPathTarget={vi.fn()}
          onSelectNode={onSelectNode}
          onSelectEdge={vi.fn()}
          onOpenEvidence={onOpenEvidence}
          onNavigateRoute={vi.fn()}
          onClose={onClose}
        />
      </div>
    );

    expect(screen.getAllByText('Rohan Mehta').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('spacy_ner')).toBeInTheDocument();
    expect(screen.getByText('Relationships (1)')).toBeInTheDocument();

    await user.click(screen.getAllByRole('button', { name: /Open Source Evidence/i })[0]);
    expect(onOpenEvidence).toHaveBeenCalled();

    await user.click(screen.getAllByRole('button', { name: /Close contextual panel/i })[0]);
    expect(onClose).toHaveBeenCalled();
  });

  it('applies distinct semantic status colours for Operational green, High red, Medium amber, and Not Checked neutral', () => {
    render(
      <div>
        <StatusBadge value="OPERATIONAL" label="Operational" />
        <StatusBadge value="HIGH" label="High" />
        <StatusBadge value="MEDIUM" label="Medium" />
        <StatusBadge value="LOW" label="Low" />
        <StatusBadge value="NOT_CHECKED" label="Not Checked" />
        <StatusBadge value="PENDING" label="Pending" />
      </div>
    );

    expect(screen.getByText('Operational').style.color).toBe('var(--status-verified)');
    expect(screen.getByText('High').style.color).toBe('var(--status-critical)');
    expect(screen.getByText('Medium').style.color).toBe('var(--status-warning)');
    expect(screen.getByText('Low').style.color).toBe('var(--status-verified)');
    expect(screen.getByText('Not Checked').style.color).toBe('var(--status-neutral)');
    expect(screen.getByText('Pending').style.color).toBe('var(--status-neutral)');
  });

  it('removes Search from sidebar nav, keeps Run AI Analysis above Active Workspace, and prevents duplicate requests', async () => {
    let runCallCount = 0;
    let resolveAnalysis: (res: Response) => void = () => {};

    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/profile')) return new Response(JSON.stringify(mockProfile), { status: 200 });
      if (url.includes('/api/investigations')) return new Response(JSON.stringify(mockInvestigations), { status: 200 });
      if (url.includes('/api/notifications')) return new Response(JSON.stringify([]), { status: 200 });
      if (url.includes('/api/dashboard')) return new Response(JSON.stringify(mockDashboardEmpty), { status: 200 });
      if (url.includes('/graph')) return new Response(JSON.stringify({ nodes: [], edges: [] }), { status: 200 });
      if (url.includes('/api/analysis/DEMO-TEST01/jobs/active')) return new Response(JSON.stringify(null), { status: 200 });
      if (url.includes('/api/analysis/DEMO-TEST01/jobs')) {
        runCallCount += 1;
        return new Promise<Response>((resolve) => {
          resolveAnalysis = resolve;
        });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    }) as typeof fetch;

    renderApp('/');

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Run AI Analysis/i })).toBeEnabled();
    });

    const nav = screen.getByRole('navigation', { name: 'Primary Navigation' });
    expect(within(nav).queryByText(/^Search$/)).not.toBeInTheDocument();
    expect(screen.getByLabelText('Search investigations, evidence, entities')).toBeInTheDocument();

    const user = userEvent.setup();
    const runBtn = screen.getByRole('button', { name: /Run AI Analysis/i });
    await user.click(runBtn);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Running AI Analysis/i })).toBeDisabled();
    });
    await user.click(screen.getByRole('button', { name: /Running AI Analysis/i }));
    expect(runCallCount).toBe(1);

    resolveAnalysis(
      new Response(
        JSON.stringify({
          job_id: 'JOB-1',
          investigation_id: 'DEMO-TEST01',
          owner_uid: 'test-investigator-uid',
          account_type: 'investigator',
          status: 'COMPLETED',
          stage: 'COMPLETED',
          queue_position: null,
          elapsed_seconds: 1.2,
          queue_wait_seconds: 0,
          result: {
            investigation_id: 'DEMO-TEST01',
            evidence_files_processed: 8,
            records_analyzed: 14,
            entities_extracted: 10,
            timeline_events_created: 8,
            consistency_findings_created: 2,
            ecve_findings_created: 12,
            embedding_backend: 'all-MiniLM-L6-v2',
            nlp_backend: 'en_core_web_sm',
            weights_used: {},
            ran_at: '2026-03-14T11:30:00Z',
          },
          error_message: null,
          created_at: '2026-03-14T11:30:00Z',
          started_at: '2026-03-14T11:30:00Z',
          completed_at: '2026-03-14T11:30:01Z',
        }),
        { status: 202 }
      )
    );

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Run AI Analysis/i })).toBeEnabled();
    });
  });

  it('renders CaseAnalyticsSection with coordinated semantic palette, zero-count review statuses, donut total, and sortable tables', async () => {
    const onSelectInv = vi.fn();
    const onOpenEv = vi.fn();
    const sampleMetrics = {
      ...mockDashboardEmpty,
      total_investigations: 1,
      uploaded_evidence_files: 8,
      processed_evidence_records: 39,
      potentially_correlated_records: 45,
      timeline_events: 30,
      inconsistencies_requiring_review: 37,
      verified_findings: 0,
      pending_reviews: 119,
      recent_investigations: mockInvestigations,
      recent_evidence: [
        {
          id: 'EV-001',
          owner_uid: 'local-default',
          investigation_id: 'DEMO-TEST01',
          original_filename: 'email_001.eml',
          file_format: 'EML' as const,
          mime_type: 'message/rfc822',
          file_size: 2048,
          sha256_hash: 'abc123',
          storage_mode: 'LOCAL' as const,
          processing_status: 'PROCESSED',
          extraction_status: 'EXTRACTED',
          metadata_json: {},
          error_message: null,
          uploaded_at: '2026-05-12T10:30:00Z',
          record_count: 5,
        },
      ],
      activity_timeline: [
        { name: 'DEMO-TEST01', title: 'Synthetic Demo', evidence_files: 8, timeline_events: 30, inconsistencies: 37 },
      ],
      finding_distribution: [
        { name: 'Observed Facts', value: 40 },
        { name: 'Correlated', value: 45 },
        { name: 'Hypotheses', value: 3 },
        { name: 'Inconsistencies', value: 37 },
      ],
      review_status_breakdown: [
        { name: 'Pending', value: 119 },
        { name: 'Accepted', value: 0 },
        { name: 'Inconclusive', value: 0 },
        { name: 'Rejected', value: 0 },
      ],
    };

    render(
      <CaseAnalyticsSection
        metrics={sampleMetrics}
        onSelectInvestigation={onSelectInv}
        onOpenEvidence={onOpenEv}
      />
    );

    expect(screen.getByText('Evidence Processing & Case Activity')).toBeInTheDocument();
    expect(screen.getByText('Finding Distribution')).toBeInTheDocument();
    expect(screen.getByText('Review Status')).toBeInTheDocument();
    expect(screen.getByText('125')).toBeInTheDocument();
    expect(screen.getByText('Accepted')).toBeInTheDocument();
    expect(screen.getByText('Inconclusive')).toBeInTheDocument();
    expect(screen.getByText('Rejected')).toBeInTheDocument();

    expect(CHART_PALETTE.evidenceFiles).toBe('#D4A373');
    expect(CHART_PALETTE.timelineEvents).toBe('#A7B2C0');
    expect(CHART_PALETTE.inconsistencies).toBe('#D65B5B');
    expect(CHART_PALETTE.investigativeHypotheses).toBe('#A99BB5');
    expect(CHART_PALETTE.pending).toBe('#D9A441');
    expect(CHART_PALETTE.accepted).toBe('#36B37E');
    expect(CHART_PALETTE.inconclusive).toBe('#929292');

    const user = userEvent.setup();
    await user.click(screen.getAllByText('DEMO-TEST01')[0]);
    expect(onSelectInv).toHaveBeenCalledWith('DEMO-TEST01');

    await user.click(screen.getAllByText('email_001.eml')[0]);
    expect(onOpenEv).toHaveBeenCalledWith('EV-001');
  });

  it('switches between dark and light themes and persists preference', async () => {
    localStorage.clear();
    const ThemeHarness = () => {
      const { resolvedTheme, setThemePreference } = useTheme();
      return (
        <div>
          <span data-testid="resolved-theme">{resolvedTheme}</span>
          <button type="button" onClick={() => setThemePreference('light')}>
            Enable Light
          </button>
          <button type="button" onClick={() => setThemePreference('dark')}>
            Enable Dark
          </button>
        </div>
      );
    };

    const { unmount } = render(
      <ThemeProvider>
        <ThemeHarness />
      </ThemeProvider>
    );

    expect(screen.getByTestId('resolved-theme').textContent).toBe('dark');
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Enable Light' }));
    expect(screen.getByTestId('resolved-theme').textContent).toBe('light');
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    expect(localStorage.getItem('tracemind_theme_preference')).toBe('light');

    unmount();
    render(
      <ThemeProvider>
        <ThemeHarness />
      </ThemeProvider>
    );
    expect(screen.getByTestId('resolved-theme').textContent).toBe('light');
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');

    await user.click(screen.getByRole('button', { name: 'Enable Dark' }));
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
    expect(localStorage.getItem('tracemind_theme_preference')).toBe('dark');
  });

  it('formats FastAPI 422 validation detail arrays instead of [object Object]', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          detail: [
            {
              type: 'value_error',
              loc: ['body', 'id'],
              msg: "Value error, Investigation ID may only contain letters, digits, '-' and '_'",
            },
          ],
        }),
        { status: 422, headers: { 'Content-Type': 'application/json' } }
      )
    );

    await expect(
      api.createInvestigation({ id: 'INV@089', title: 'Bad ID', description: '', notes: '' })
    ).rejects.toThrow("id: Investigation ID may only contain letters, digits, '-' and '_'");
  });

  it('falls back cleanly to session-cached preview when backend preview/integrity returns 404', async () => {
    sessionStorage.clear();
    const cachedEvidence = {
      id: 'EVD-CACHE-1',
      owner_uid: 'local-default',
      investigation_id: 'INV-089',
      original_filename: 'email_01.eml',
      file_format: 'EML' as const,
      mime_type: 'message/rfc822',
      file_size: 128,
      sha256_hash: 'b'.repeat(64),
      storage_mode: 'LOCAL' as const,
      processing_status: 'PROCESSED',
      extraction_status: 'EXTRACTED',
      metadata_json: {},
      error_message: null,
      uploaded_at: '2026-12-16T10:00:00Z',
      record_count: 2,
    };
    const uploadedFile = new File(['From: alice@corp.local\nSubject: Wire'], 'email_01.eml', {
      type: 'message/rfc822',
    });
    await cacheUploadedFile(uploadedFile, cachedEvidence);

    localStorage.setItem('tracemind_active_inv', 'INV-089');
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/profile')) return new Response(JSON.stringify(mockProfile), { status: 200 });
      if (url.includes('/api/dashboard')) return new Response(JSON.stringify(mockDashboardEmpty), { status: 200 });
      if (url.includes('/api/investigations')) {
        return new Response(
          JSON.stringify([
            {
              id: 'INV-089',
              owner_uid: 'local-default',
              title: 'Phishing Case',
              description: '',
              notes: '',
              status: 'ACTIVE',
              is_demo: false,
              created_at: '2026-12-16T10:00:00Z',
              updated_at: '2026-12-16T10:00:00Z',
              evidence_count: 1,
              record_count: 2,
              finding_count: 0,
              pending_review_count: 0,
            },
          ]),
          { status: 200 }
        );
      }
      if (url.includes('/api/notifications')) return new Response('[]', { status: 200 });
      if (url.includes('/api/evidence/EVD-CACHE-1/preview') || url.includes('/api/evidence/EVD-CACHE-1/integrity')) {
        return new Response(JSON.stringify({ detail: 'Evidence file not found or access denied.' }), {
          status: 404,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (url.includes('/api/evidence')) {
        return new Response(JSON.stringify([cachedEvidence]), { status: 200 });
      }
      return new Response('{}', { status: 200 });
    }) as typeof fetch;

    render(
      <ThemeProvider>
        <MemoryRouter>
          <WorkspaceProvider>
            <EvidenceRepositoryPage />
            <EvidenceViewerModal />
          </WorkspaceProvider>
        </MemoryRouter>
      </ThemeProvider>
    );

    const user = userEvent.setup();
    await waitFor(() => expect(screen.getAllByRole('button', { name: /Inspect/i }).length).toBeGreaterThan(0));
    await user.click(screen.getAllByRole('button', { name: /Inspect/i })[0]);

    await waitFor(() => expect(screen.getByText('Source Evidence Inspector')).toBeInTheDocument());
    expect(screen.getByText('From: alice@corp.local')).toBeInTheDocument();
    expect(screen.queryByText(/Could not load evidence preview/i)).not.toBeInTheDocument();
  });

  it('previews and confirms ZIP archive import in Evidence Vault and renders container relationships', async () => {
    localStorage.setItem('tracemind_active_inv', 'INV-ZIP-UI');
    let evidenceList: Array<Record<string, unknown>> = [];
    let directPutCalled = false;

    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes('/api/health')) {
        return new Response(JSON.stringify({ status: 'healthy', database_backend: 'postgresql', object_storage_backend: 'supabase' }), { status: 200 });
      }
      if (url.includes('/api/profile')) return new Response(JSON.stringify(mockProfile), { status: 200 });
      if (url.includes('/api/dashboard')) return new Response(JSON.stringify(mockDashboardEmpty), { status: 200 });
      if (url.includes('/api/investigations')) {
        return new Response(
          JSON.stringify([
            {
              id: 'INV-ZIP-UI',
              owner_uid: 'local-default',
              title: 'Archive UI Case',
              description: '',
              notes: '',
              status: 'ACTIVE',
              is_demo: false,
              created_at: '2026-12-17T10:00:00Z',
              updated_at: '2026-12-17T10:00:00Z',
              evidence_count: evidenceList.length,
              record_count: 1,
              finding_count: 0,
              pending_review_count: 0,
            },
          ]),
          { status: 200 }
        );
      }
      if (url.includes('/api/notifications')) return new Response('[]', { status: 200 });
      if (url.includes('/api/evidence/archive/upload-session')) {
        return new Response(
          JSON.stringify({
            staging_id: 'STG-UI-01',
            investigation_id: 'INV-ZIP-UI',
            upload_mode: 'direct_supabase',
            upload_url:
              'https://mock-proj.supabase.co/storage/v1/object/upload/sign/tracemind-evidence/staging_archives/INV-ZIP-UI/STG-UI-01/bundle.zip?token=sig_ui_1',
            archive_filename: 'bundle.zip',
            expires_at: '2026-12-17T10:30:00Z',
            max_archive_compressed_bytes: 52428800,
          }),
          { status: 200 }
        );
      }
      if (url.includes('/storage/v1/object/upload/sign/')) {
        const hdrs = new Headers(init?.headers);
        expect(init?.method).toBe('PUT');
        expect(hdrs.has('apikey')).toBe(false);
        expect(hdrs.has('Authorization')).toBe(false);
        directPutCalled = true;
        return new Response(JSON.stringify({ Key: 'staging_archives/INV-ZIP-UI/STG-UI-01/bundle.zip' }), {
          status: 200,
        });
      }
      if (url.includes('/api/evidence/archive/preview-staged') || url.includes('/api/evidence/archive/preview')) {
        expect(directPutCalled || url.includes('/api/evidence/archive/preview')).toBe(true);
        return new Response(
          JSON.stringify({
            preview_token: 'STG-UI-01',
            investigation_id: 'INV-ZIP-UI',
            archive_filename: 'bundle.zip',
            archive_size: 2048,
            archive_sha256: 'a'.repeat(64),
            detected_files: 2,
            supported_files: 1,
            unsupported_files: 1,
            rejected_files: 0,
            duplicate_files: 0,
            total_uncompressed_size: 512,
            has_encrypted_entries: false,
            can_import: true,
            entries: [
              {
                archive_path: 'logs/auth.txt',
                filename: 'auth.txt',
                detected_format: 'TXT',
                compressed_size: 120,
                file_size: 256,
                sha256_hash: 'b'.repeat(64),
                validation_status: 'VALID',
                reason: 'Validated TXT evidence ready for registration.',
              },
              {
                archive_path: 'image.png',
                filename: 'image.png',
                detected_format: 'PNG',
                compressed_size: 900,
                file_size: 900,
                sha256_hash: null,
                validation_status: 'SKIPPED',
                reason: "Unsupported file format '.png'.",
              },
            ],
          }),
          { status: 200 }
        );
      }
      if (url.includes('/api/evidence/archive/import')) {
        const container = {
          id: 'EVD-ARCH-01',
          owner_uid: 'local-default',
          investigation_id: 'INV-ZIP-UI',
          original_filename: 'bundle.zip',
          file_format: 'ZIP',
          mime_type: 'application/zip',
          file_size: 2048,
          sha256_hash: 'a'.repeat(64),
          storage_mode: 'CLOUD',
          is_archive_container: true,
          processing_status: 'CONTAINER',
          extraction_status: 'CONTAINER_PRESERVED',
          metadata_json: {},
          error_message: null,
          uploaded_at: '2026-12-17T10:01:00Z',
          record_count: 0,
        };
        const child = {
          id: 'EVD-CHILD-01',
          owner_uid: 'local-default',
          investigation_id: 'INV-ZIP-UI',
          original_filename: 'auth.txt',
          file_format: 'TXT',
          mime_type: 'text/plain',
          file_size: 256,
          sha256_hash: 'b'.repeat(64),
          storage_mode: 'CLOUD',
          is_archive_container: false,
          parent_archive_id: 'EVD-ARCH-01',
          parent_archive_sha256: 'a'.repeat(64),
          archive_relative_path: 'logs/auth.txt',
          processing_status: 'PROCESSED',
          extraction_status: 'EXTRACTED',
          metadata_json: {},
          error_message: null,
          uploaded_at: '2026-12-17T10:01:00Z',
          record_count: 1,
        };
        evidenceList = [container, child];
        return new Response(
          JSON.stringify({
            investigation_id: 'INV-ZIP-UI',
            archive_evidence: container,
            extracted_evidence: [child],
            imported_count: 1,
            skipped_count: 1,
            failed_count: 0,
            duplicate_count: 0,
            rejected_count: 0,
            failed_items: [],
            retryable: false,
          }),
          { status: 201 }
        );
      }
      if (url.includes('/api/evidence')) {
        return new Response(JSON.stringify(evidenceList), { status: 200 });
      }
      return new Response('{}', { status: 200 });
    }) as typeof fetch;

    const { container } = render(
      <ThemeProvider>
        <MemoryRouter>
          <WorkspaceProvider>
            <EvidenceRepositoryPage />
          </WorkspaceProvider>
        </MemoryRouter>
      </ThemeProvider>
    );

    await waitFor(() => expect(screen.getByText(/Import Evidence Archive \(\.ZIP\)/i)).toBeInTheDocument());
    const zipInput = container.querySelector('input[accept=".zip,application/zip"]') as HTMLInputElement;
    expect(zipInput).not.toBeNull();

    const user = userEvent.setup();
    const fakeZip = new File(['PK\x03\x04stub'], 'bundle.zip', { type: 'application/zip' });
    await user.upload(zipInput, fakeZip);

    await waitFor(() => expect(screen.getByText('Secure ZIP Evidence Archive Import')).toBeInTheDocument());
    expect(directPutCalled).toBe(true);
    expect(screen.getByText('logs/auth.txt • TXT • 0.3 KiB')).toBeInTheDocument();
    expect(screen.getByText("Unsupported file format '.png'.")).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Confirm & Import \(1 File\)/i }));
    await waitFor(() => expect(screen.getByText(/Archive Container Preserved \(EVD-ARCH-01\)/i)).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /^Close$/i }));
    await waitFor(() => {
      expect(screen.getAllByText(/Archive Container • 1 extracted file\(s\)/i).length).toBeGreaterThan(0);
      expect(screen.getAllByText(/From bundle\.zip/i).length).toBeGreaterThan(0);
    });
  });

  it('applies centralized 3-level glassmorphism classes across decorative, interactive, and readable surfaces', () => {
    const sampleNode = {
      id: 'ENT-001',
      label: 'Arjun Mehta',
      category: 'Person',
      data: {
        record_count: 3,
        evidence_ids: ['EVD-1'],
        record_ids: ['REC-1'],
        sample_records: [],
      },
    };
    const sampleEdge = {
      id: 'EDGE-1',
      source: 'ENT-001',
      target: 'ENT-002',
      category: 'Identity Match',
      label: 'Identity Match',
      data: {
        similarity_score: 0.91,
        relationship_type: 'Identity Match',
      },
    };

    const { container } = render(
      <ThemeProvider>
        <MemoryRouter>
          <WorkspaceProvider>
            <GlassPanel variant="subtle" data-testid="lvl-subtle">Subtle</GlassPanel>
            <GlassPanel variant="standard" data-testid="lvl-standard">Standard</GlassPanel>
            <GlassPanel variant="readable" data-testid="lvl-readable">Readable</GlassPanel>
            <GlassPanel variant="solid" data-testid="lvl-solid">Solid</GlassPanel>
            <GlassPopover data-testid="lvl-popover">Popover</GlassPopover>
            <GraphNodePreview
              node={sampleNode}
              connectedNodes={[]}
              anchor={{ x: 100, y: 100 }}
              containerBounds={{ width: 800, height: 400 }}
            />
            <GraphRelationshipTooltip
              edge={sampleEdge}
              sourceNode={sampleNode}
              targetNode={{ ...sampleNode, id: 'ENT-002', label: 'arjun@corp.example' }}
              anchor={{ x: 180, y: 120 }}
              containerBounds={{ width: 800, height: 400 }}
            />
            <GraphNodeDetailPanel
              selectedNode={sampleNode}
              selectedEdge={null}
              allNodes={[sampleNode]}
              relationships={[]}
              shortestPathIds={[]}
              pathTargetId=""
              onSelectPathTarget={() => {}}
              onSelectNode={() => {}}
              onSelectEdge={() => {}}
              onOpenEvidence={() => {}}
              onNavigateRoute={() => {}}
              onClose={() => {}}
            />
            <ArchiveImportModal
              open
              archiveFile={null}
              preview={null}
              importResult={null}
              scanning={false}
              importing={false}
              scanError={null}
              importError={null}
              onRetryScan={() => {}}
              onConfirmImport={() => {}}
              onClose={() => {}}
            />
          </WorkspaceProvider>
        </MemoryRouter>
      </ThemeProvider>
    );

    expect(screen.getByTestId('lvl-subtle').className).toContain('glass-subtle');
    expect(screen.getByTestId('lvl-standard').className).toContain('glass-standard');
    expect(screen.getByTestId('lvl-readable').className).toContain('glass-readable');
    expect(screen.getByTestId('lvl-solid').className).toContain('glass-solid');
    expect(screen.getByTestId('lvl-popover').className).toContain('glass-standard');
    expect(screen.getByRole('status', { name: /Preview for Arjun Mehta/i }).className).toContain('glass-standard');
    expect(screen.getByRole('status', { name: /Relationship Identity Match/i }).className).toContain('glass-standard');
    expect(screen.getByRole('complementary', { name: /Graph selection detail panel/i }).className).toContain('glass-readable');
    expect(screen.getByRole('dialog', { name: /Evidence Archive Import Preview/i }).className).toContain('glass-readable');
    expect(container.querySelector('.glass-sidebar')).toBeNull();
  });

  it('renders GlassSearchPalette interactive surface with glass-standard when opened via Ctrl+K', async () => {
    globalThis.fetch = vi.fn(async () => new Response('[]', { status: 200 })) as typeof fetch;

    render(
      <ThemeProvider>
        <MemoryRouter>
          <WorkspaceProvider>
            <GlassSearchPalette />
          </WorkspaceProvider>
        </MemoryRouter>
      </ThemeProvider>
    );

    act(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true }));
    });

    const dialog = await screen.findByRole('dialog', { name: /Global investigation search/i });
    const paletteSurface = dialog.firstElementChild as HTMLElement;
    expect(paletteSurface.className).toContain('glass-standard');
  });
});

describe('Max-2 FIFO Notification Toast Queue', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('caps visible toasts at 2, places newest on top, evicts oldest on 3rd and 5+ rapid notifications, and handles manual & timed dismissal', () => {
    vi.useFakeTimers();
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/profile')) return new Response(JSON.stringify(mockProfile), { status: 200 });
      if (url.includes('/api/investigations')) return new Response(JSON.stringify([]), { status: 200 });
      if (url.includes('/api/notifications')) return new Response(JSON.stringify([]), { status: 200 });
      return new Response('{}', { status: 200 });
    }) as typeof fetch;

    let latestToasts: Array<{ id: string; message: string; type: string }> = [];
    const ToastHarness: React.FC = () => {
      const { notify, toasts } = useWorkspace();
      latestToasts = toasts;
      return (
        <div>
          <button type="button" onClick={() => notify('info', 'Notice 1')}>Send 1</button>
          <button type="button" onClick={() => notify('success', 'Notice 2')}>Send 2</button>
          <button type="button" onClick={() => notify('warning', 'Notice 3')}>Send 3</button>
          <button
            type="button"
            onClick={() => {
              notify('info', 'Burst 1');
              notify('info', 'Burst 2');
              notify('warning', 'Burst 3');
              notify('success', 'Burst 4');
              notify('error', 'Burst 5');
            }}
          >
            Send Burst
          </button>
        </div>
      );
    };

    const { container } = render(
      <ThemeProvider>
        <MemoryRouter>
          <WorkspaceProvider>
            <Routes>
              <Route element={<Layout />}>
                <Route path="*" element={<ToastHarness />} />
              </Route>
            </Routes>
          </WorkspaceProvider>
        </MemoryRouter>
      </ThemeProvider>
    );

    // 1 notification
    fireEvent.click(screen.getByRole('button', { name: 'Send 1' }));
    expect(latestToasts.map((t) => t.message)).toEqual(['Notice 1']);
    expect(container.querySelectorAll('[data-toast-id]')).toHaveLength(1);
    expect(container.querySelector('[data-toast-id]')?.className).toContain('glass-readable');

    // 2 notifications -> newest upper (index 0), previous lower (index 1)
    fireEvent.click(screen.getByRole('button', { name: 'Send 2' }));
    expect(latestToasts.map((t) => t.message)).toEqual(['Notice 2', 'Notice 1']);

    // 3rd notification -> evicts Notice 1, Notice 2 drops down, Notice 3 enters top
    fireEvent.click(screen.getByRole('button', { name: 'Send 3' }));
    expect(latestToasts.map((t) => t.message)).toEqual(['Notice 3', 'Notice 2']);

    // Manual dismissal clears remaining notice cleanly
    const dismissButtons = screen.getAllByRole('button', { name: 'Dismiss notification' });
    fireEvent.click(dismissButtons[0]);
    expect(latestToasts).toHaveLength(1);

    // 5+ rapid notifications never exceed 2 visible items
    fireEvent.click(screen.getByRole('button', { name: 'Send Burst' }));
    expect(latestToasts.map((t) => t.message)).toEqual(['Burst 5', 'Burst 4']);

    // Auto-dismiss cleans up remaining visible toasts after duration
    act(() => {
      vi.advanceTimersByTime(TOAST_AUTO_DISMISS_MS + 100);
    });
    expect(latestToasts).toHaveLength(0);
  });
});
