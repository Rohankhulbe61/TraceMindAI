import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { api } from '../api/client';
import { CdrAnalysisPage } from '../pages/CdrAnalysisPage';
import type { CdrIdentifierObservation } from '../types/api';
import cdrCsv from '../../../backend/tests/fixtures/cdr_sample.csv?raw';

const openEvidenceViewer = vi.hoisted(() => vi.fn());

vi.mock('../context/WorkspaceContext', () => ({
  useWorkspace: () => ({
    activeInvestigationId: 'case-1',
    workspaceUid: 'investigator',
    refreshInvestigations: vi.fn(),
    openEvidenceViewer,
  }),
}));

vi.mock('../api/client', () => ({
  api: {
    health: vi.fn().mockResolvedValue({ object_storage_backend: 'supabase' }),
    listCdrSources: vi.fn(),
    getCdrTowers: vi.fn(),
    getCdrAnomalies: vi.fn(),
    getCdrDevices: vi.fn().mockResolvedValue({
      source_count: 1, identifier_rows: 0, unassigned_rows: 0, ambiguous_times: 0,
      shared_device_count: 0, shared_devices: [], sim_change_count: 0, sim_changes: [],
    }),
    uploadEvidence: vi.fn().mockResolvedValue([{ id: 'file-1' }]),
    getCdrSummary: vi.fn(),
    getCdrRecords: vi.fn().mockResolvedValue({
      total: 1,
      records: [{
        id: 'record-1', source_location: 'Line 2', caller: '+12025550101', callee: '+12025550102',
        timestamp_utc: '2026-01-15T18:45:00+00:00', event_type: 'VOICE', duration_seconds: 30,
      }],
    }),
  },
}));

it('displays graph and heatmap data after sample import and filters records from a graph node', async () => {
  const activity = Array.from({ length: 7 }, () => Array<number>(24).fill(0));
  activity[0][4] = 2;
  activity[3][18] = 2;
  activity[4][4] = 1;
  activity[6][23] = 1;
  vi.mocked(api.getCdrSummary).mockResolvedValue({
    unique_parties: 3, hours_utc: Array.from({ length: 24 }, (_, hour) =>
      activity.reduce((total, day) => total + day[hour], 0)),
    activity_utc: activity, total_duration_seconds: 120,
    duration_count: 6, event_types: { VOICE: 4, MISSED: 2 }, pair_count: 3,
    top_pairs: [
      { party_a: '+12025550101', party_b: '+12025550102', count: 3 },
      { party_a: '+12025550102', party_b: '+12025550103', count: 2 },
      { party_a: '+12025550103', party_b: '+12025550103', count: 1 },
    ],
  });
  vi.mocked(api.listCdrSources).mockResolvedValueOnce([]).mockResolvedValueOnce([{
    id: 'file-1', filename: 'cdr_sample.csv',
    quality: { rows_read: 8, rows_accepted: 6, rows_rejected: 1, duplicates: 1, rejection_reasons: { 'Invalid timestamp or missing UTC offset': 1 } },
  }]);
  const user = userEvent.setup();
  render(<CdrAnalysisPage />);
  await screen.findByText('No CDR sources in this investigation yet.');
  const file = new File([cdrCsv], 'cdr_sample.csv', { type: 'text/csv' });
  const fileInput = screen.getByLabelText('CDR CSV file');
  await user.upload(fileInput, file);
  fireEvent.submit(fileInput.closest('form')!);
  expect(await screen.findByText('Line 2')).toBeVisible();
  expect(api.uploadEvidence).toHaveBeenCalledWith('case-1', [file], { requireCdr: true, storageMode: 'CLOUD' });

  const graph = await screen.findByRole('region', { name: 'CDR communication graph' });
  expect(within(graph).getByText('+12025550103')).toBeInTheDocument();
  await user.click(screen.getByText('Number pairs and counts'));
  expect(screen.getByText('3 records')).toBeVisible();
  expect(screen.getByText('2 records')).toBeVisible();

  const heatmap = screen.getByRole('table', { name: 'Accepted records by weekday and hour in UTC' });
  expect(within(heatmap).getAllByRole('cell')).toHaveLength(168);
  expect(within(heatmap).getByTitle('Thu 18:00 UTC · 2 records')).toHaveTextContent('2');
  expect(within(heatmap).getByTitle('Fri 18:00 UTC · 0 records')).toHaveTextContent('0');

  await user.click(within(graph).getByText('+12025550101'));
  await waitFor(() => expect(api.getCdrRecords).toHaveBeenLastCalledWith('case-1', 'file-1', 1, '+12025550101'));
  expect(screen.getByLabelText('Calling or called number')).toHaveValue('+12025550101');
});

it('shows device associations and SIM changes across files and opens the supporting record', async () => {
  const before: CdrIdentifierObservation = {
    number: '+12025550101', imei: '000000000000001', imsi: '001010000000001',
    timestamp_utc: '2026-01-15T09:00:00+00:00', evidence_id: 'before', filename: 'cdr_devices_before.csv',
    source_location: 'Line 2', record_id: 'before-2',
  };
  const after: CdrIdentifierObservation = {
    ...before, imsi: '001010000000002', timestamp_utc: '2026-01-16T09:00:00+00:00',
    evidence_id: 'after', filename: 'cdr_devices_after.csv', record_id: 'after-2',
  };
  const quality = { rows_read: 0, rows_accepted: 0, rows_rejected: 0, duplicates: 0, rejection_reasons: {} };
  vi.mocked(api.listCdrSources).mockResolvedValueOnce([before, after].map((source) => ({
    id: source.evidence_id, filename: source.filename, quality,
  })));
  vi.mocked(api.getCdrDevices).mockResolvedValueOnce({
    source_count: 2, identifier_rows: 9, unassigned_rows: 2, ambiguous_times: 1,
    shared_device_count: 1, shared_devices: [{
      imei: before.imei!, number_count: 2, imsi_count: 3, source_count: 2, observations: [before, after],
    }],
    sim_change_count: 1, sim_changes: [{ number: before.number!, before, after }],
  });
  const user = userEvent.setup();
  render(<CdrAnalysisPage />);
  await user.click(await screen.findByText('IMEI 000000000000001'));
  expect(screen.getByText('2 numbers · 3 SIMs · 2 files')).toBeVisible();
  const simChanges = screen.getByRole('heading', { name: 'Observed SIM changes (1)' }).closest('section')!;
  expect(within(simChanges).getByText('001010000000001')).toBeVisible();
  expect(within(simChanges).getByText('001010000000002')).toBeVisible();
  await user.click(within(simChanges).getByRole('button', { name: 'cdr_devices_after.csv, Line 2' }));
  expect(openEvidenceViewer).toHaveBeenCalledWith('after', 'Line 2', 'after-2');
  await user.selectOptions(screen.getByLabelText('When a subscriber number is missing'), 'caller');
  await waitFor(() => expect(api.getCdrDevices).toHaveBeenLastCalledWith('case-1', 'caller'));
});

it('reveals anomaly source rows and opens the cited record', async () => {
  vi.mocked(api.listCdrSources).mockResolvedValueOnce([{
    id: 'calls', filename: 'cdr_anomalies.csv',
    quality: { rows_read: 10, rows_accepted: 9, rows_rejected: 0, duplicates: 1, rejection_reasons: {} },
  }]);
  vi.mocked(api.getCdrAnomalies).mockResolvedValueOnce({
    counts: { spike: 0, short_calls: 0, new_contact: 1 }, calls: 7, excluded: 1, total: 1,
    findings: [{ kind: 'new_contact', contact: '+12025550103', rows: [{
      caller: '+12025550101', callee: '+12025550103', timestamp_utc: '2026-01-08T09:01:00+00:00',
      seconds: 5, record_id: 'call4', source_location: 'Line 4',
    }] }],
  });
  const user = userEvent.setup();
  render(<CdrAnalysisPage />);
  await user.type(await screen.findByLabelText('Number to analyze'), '+12025550101');
  await user.click(screen.getByRole('button', { name: 'Check for anomalies' }));
  expect(api.getCdrAnomalies).toHaveBeenCalledWith('case-1', 'calls', '+12025550101', 'all', 1);
  await user.click(await screen.findByText('Source rows (1) · cdr_anomalies.csv'));
  expect(screen.getByText('+12025550101 → +12025550103')).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Line 4' }));
  expect(openEvidenceViewer).toHaveBeenCalledWith('calls', 'Line 4', 'call4');
});

it('plays the sample tower timeline, keeps unmapped steps, and opens the coordinate source', async () => {
  vi.mocked(api.listCdrSources).mockResolvedValueOnce([{
    id: 'towers', filename: 'cdr_towers_sample.csv',
    quality: { rows_read: 11, rows_accepted: 11, rows_rejected: 0, duplicates: 0, rejection_reasons: {} },
  }]);
  const area = { operator: '', plmn: '40401', lac: '10', tac: '' };
  vi.mocked(api.getCdrTowers).mockResolvedValueOnce({
    observation_count: 9, total_steps: 6,
    towers: [
      { ...area, cell_id: '101', coordinate_status: 'mapped', latitude: 28.6139, longitude: 77.209,
        coordinate_source: { record_id: 'line3', source_location: 'Line 3' } },
      { ...area, cell_id: '102', coordinate_status: 'mapped', latitude: 28.6289, longitude: 77.218,
        coordinate_source: { record_id: 'line4', source_location: 'Line 4' } },
      { ...area, cell_id: '103', coordinate_status: 'missing' },
      { ...area, cell_id: '104', coordinate_status: 'conflicting' },
      { ...area, lac: '11', cell_id: '101', coordinate_status: 'mapped', latitude: 28.652, longitude: 77.234 },
    ],
    steps: [
      { timestamp_utc: '2026-01-16T04:30:00+00:00', tower_count: 1,
        observations: [{ tower_index: 0, record_id: 'line2', source_location: 'Line 2' }] },
      { timestamp_utc: '2026-01-16T04:35:00+00:00', tower_count: 1,
        observations: [{ tower_index: 1, record_id: 'line4', source_location: 'Line 4' }] },
      { timestamp_utc: '2026-01-16T04:37:00+00:00', tower_count: 1,
        observations: [{ tower_index: 2, record_id: 'line5', source_location: 'Line 5' }] },
      { timestamp_utc: '2026-01-16T04:39:00+00:00', tower_count: 1,
        observations: [{ tower_index: 3, record_id: 'line6', source_location: 'Line 6' }] },
      { timestamp_utc: '2026-01-16T04:42:00+00:00', tower_count: 2,
        observations: [{ tower_index: 0, record_id: 'line8', source_location: 'Line 8' },
          { tower_index: 1, record_id: 'line9', source_location: 'Line 9' }] },
      { timestamp_utc: '2026-01-16T04:44:00+00:00', tower_count: 1,
        observations: [{ tower_index: 4, record_id: 'line11', source_location: 'Line 11' }] },
    ],
  });
  const user = userEvent.setup();
  render(<CdrAnalysisPage />);
  await user.type(await screen.findByLabelText('Tower subscriber number'), '+919000000201');
  await user.click(screen.getByRole('button', { name: 'Load tower timeline' }));
  expect(api.getCdrTowers).toHaveBeenCalledWith('case-1', 'towers', '+919000000201', 'none');
  const map = await screen.findByRole('img', { name: 'Map of reported cell tower coordinates' });
  expect(within(map).getByText('Cell 101 (current step) · 28.6139, 77.209')).toBeInTheDocument();
  expect(within(map).queryByText(/Cell 103/)).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Coordinate source · Line 3' }));
  expect(openEvidenceViewer).toHaveBeenCalledWith('towers', 'Line 3', 'line3');

  vi.useFakeTimers();
  try {
    fireEvent.click(screen.getByRole('button', { name: 'Play towers' }));
    act(() => vi.advanceTimersByTime(1200));
    expect(within(map).getByText('Cell 102 (current step) · 28.6289, 77.218')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Pause playback' }));
    act(() => vi.advanceTimersByTime(2400));
    expect(screen.getByLabelText('Tower timeline position')).toHaveValue('1');
    fireEvent.click(screen.getByRole('button', { name: 'Next tower step' }));
    expect(screen.getByText('No usable tower coordinates reported')).toBeVisible();
    expect(within(map).queryByText(/current step/)).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Tower timeline position'), { target: { value: '4' } });
    expect(screen.getByText('2 towers share this timestamp. Their order is unknown.')).toBeVisible();
    expect(within(map).getAllByText(/current step/)).toHaveLength(2);
  } finally {
    vi.useRealTimers();
  }
});
