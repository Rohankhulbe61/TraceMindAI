import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { IpdrIntelligencePanel } from '../components/IpdrIntelligencePanel';
import { api } from '../api/client';
import type { IpdrAnalysis } from '../types/api';

vi.mock('@xyflow/react', () => ({
  ReactFlow: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  Background: () => null,
  Controls: () => null,
}));

const analysis: IpdrAnalysis = {
  kind: 'ipdr', quality: { rows_read: 190, rows_rejected: 1, duplicates: 1 },
  totals: { sessions: 188, subscribers: 6, uplink_bytes: 1000000, downlink_bytes: 500000 },
  overview: {}, source_files: [], method: 'Deterministic IPDR analysis.',
  leads: [{ id: 'one', rank: 1, score: 85, kind: 'session_upload', msisdn: '919000000001',
    title: 'Large upload session', what_happened: '500 MB uploaded.',
    compared_with: '500 times median session.', why_it_matters: 'Large departure.',
    innocent_explanation: 'A backup may explain it.', ipdr_limit: 'No content.',
    next_record: 'Request service logs.', source_rows: [182], source_row_count: 1,
    ranking_reason: 'Large volume.' }],
};

afterEach(() => vi.restoreAllMocks());

describe('IPDR intelligence panel', () => {
  it('shows ranked evidence, a capped subscriber graph, and ambiguous exact attribution', async () => {
    vi.spyOn(api, 'getIpdrRows').mockResolvedValue({ rows: [{ source_file: 'ipdr.csv', source_row: 182,
      fields: { msisdn: '919000000001', start_time_ist: '2026-01-07 01:00:00' } }] });
    vi.spyOn(api, 'getIpdrSubscriber').mockResolvedValue({
      profile: { msisdn: '919000000001', sessions: 35, uplink_bytes: 1000000, downlink_bytes: 500000,
        median_session_upload_bytes: 1048576, median_session_downlink_bytes: 524288,
        median_session_duration_sec: 600, median_daily_upload_bytes: 5242880,
        distinct_destinations: 2, distinct_cells: 1, distinct_handsets: 1,
        active_hours: [9, 11], destinations: [], cells: [], handsets: [] },
      graph: { msisdn: '919000000001', shown: 1, total: 30,
        edges: [{ kind: 'destination', value: '198.51.100.20', sessions: 1,
          uplink_bytes: 500000000, downlink_bytes: 500000,
          first_seen_ist: '2026-01-07 01:00:00', last_seen_ist: '2026-01-07 01:10:00', source_rows: [182] }] },
    });
    vi.spyOn(api, 'getIpdrAttribution').mockResolvedValue({
      subscribers: ['919000000001', '919000000002'], ambiguous: true, status: 'ambiguous',
      matches: [{ msisdn: '919000000001', source_row: 182, start_ist: '2026-01-09 09:00:00',
        end_ist: '2026-01-09 09:10:00' }],
    });
    render(<IpdrIntelligencePanel investigationId="case" analysis={analysis} />);
    expect(screen.getByText('Large upload session')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Rows 182' }));
    await waitFor(() => expect(screen.getByText(/ipdr.csv · row 182/)).toBeInTheDocument());
    fireEvent.change(screen.getByRole('textbox', { name: 'MSISDN' }), { target: { value: '919000000001' } });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    await waitFor(() => expect(screen.getByText(/Showing 1 of 30/)).toBeInTheDocument());
    fireEvent.change(screen.getByRole('textbox', { name: 'Public IP' }), { target: { value: '203.0.113.10' } });
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Public port' }), { target: { value: '49999' } });
    fireEvent.change(screen.getByRole('textbox', { name: 'Time IST' }), { target: { value: '2026-01-09 09:07:00' } });
    fireEvent.click(screen.getByRole('button', { name: 'Look up' }));
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('more than one subscriber matches'));
  });
});
