import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { IpdrAnalysisViews } from '../components/IpdrAnalysisViews';
import { api } from '../api/client';
import type { IpdrAnalysis } from '../types/api';

const analysis: IpdrAnalysis = {
  kind: 'ipdr',
  quality: { rows_read: 102, rows_accepted: 101, rows_rejected: 1, duplicates: 1,
    rejection_reasons: { 'invalid uplink_bytes': 1 }, public_tuple_coverage: 0.95,
    date_start_ist: '2026-01-01T00:00:00+05:30', date_end_ist: '2026-01-02T23:00:00+05:30' },
  totals: { sessions: 100, subscribers: 5, uplink_bytes: 525000000, downlink_bytes: 5000000 },
  overview: { day: [{ value: '2026-01-01', sessions: 100, uplink_bytes: 525000000, downlink_bytes: 5000000 }],
    hour: [{ value: '01', sessions: 2, uplink_bytes: 500000000, downlink_bytes: 1000 }] },
  source_files: [], method: 'Deterministic analysis.',
  leads: [{ id: 'lead-1', rank: 1, score: 85, kind: 'session_upload', msisdn: '919000000001',
    title: 'Large upload session', what_happened: '500 MB uploaded at night.',
    compared_with: '500 times the subscriber median.', why_it_matters: 'Unusual volume.',
    innocent_explanation: 'A backup may explain it.', ipdr_limit: 'No content is available.',
    next_record: 'Request server logs.', source_rows: [19], source_row_count: 1,
    ranking_reason: 'High volume and ratio.' }],
  attribution_summary: { ambiguous_interval_events: 1,
    examples: [{ public_ip: '203.0.113.1', public_port: '50001', protocol: 'TCP',
      at_ist: '2026-01-01T01:00:00+05:30', subscribers: ['919000000001', '919000000002'],
      source_rows: [19, 20] }] },
  gaps: [{ lead_id: 'lead-1', reason: 'No server content in IPDR.', request: 'Request server logs.' }],
};

afterEach(() => vi.restoreAllMocks());

describe('IPDR views', () => {
  it('shows chronological aggregates and source backed leads', async () => {
    vi.spyOn(api, 'getIpdrRows').mockResolvedValue({ rows: [{ source_file: 'ipdr.csv', source_row: 19,
      fields: { msisdn: '919000000001' } }] });
    render(<IpdrAnalysisViews investigationId="case" analysis={analysis} view="timeline" />);
    expect(screen.getByText('ChronoTrace — IPDR Activity')).toBeInTheDocument();
    expect(screen.getByText('2026-01-01')).toBeInTheDocument();
    expect(screen.getByText(/500 times the subscriber median/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Rows 19' }));
    await waitFor(() => expect(screen.getByText(/ipdr.csv · row 19/)).toBeInTheDocument());
  });

  it('shows row accounting, exact tuple ambiguity and traffic patterns', () => {
    render(<IpdrAnalysisViews investigationId="case" analysis={analysis} view="consistency" />);
    expect(screen.getByText(/102 read · 101 accepted · 1 rejected/)).toBeInTheDocument();
    expect(screen.getByText(/203.0.113.1:50001\/TCP/)).toBeInTheDocument();
    expect(screen.getByText(/attribution is ambiguous/)).toBeInTheDocument();
    expect(screen.getByText(/Large upload session/)).toBeInTheDocument();
  });

  it('shows ranked leads and plain zero lead state', () => {
    const { rerender } = render(<IpdrAnalysisViews investigationId="case" analysis={analysis} view="verification" />);
    expect(screen.getByText(/#1 Large upload session · priority 85/)).toBeInTheDocument();
    expect(screen.getByText(/A backup may explain it/)).toBeInTheDocument();
    rerender(<IpdrAnalysisViews investigationId="case" analysis={{ ...analysis, leads: [] }} view="verification" />);
    expect(screen.getByText('Nothing stands out under the configured thresholds.')).toBeInTheDocument();
  });
});

it('plays cited IPDR sessions by start time and stops at the last row', async () => {
  vi.spyOn(api, 'getIpdrRows').mockResolvedValue({ rows: [
    { source_file: 'sessions.csv', source_row: 19, fields: { start_time_ist: '2026-12-01 09:00:00' } },
    { source_file: 'sessions.csv', source_row: 20, fields: { start_time_ist: '2026-12-01 08:00:00' } },
  ] });
  render(<IpdrAnalysisViews investigationId="case" analysis={analysis} view="consistency" />);
  fireEvent.click(screen.getByText('Replay cited sessions'));
  expect(await screen.findByText(/Cited session 1 of 2.*Row 20/)).toBeVisible();
  fireEvent.click(screen.getByText('Next'));
  expect(screen.getByText(/Cited session 2 of 2.*Row 19/)).toBeVisible();
  expect(screen.getByText('Next')).toBeDisabled();
});
