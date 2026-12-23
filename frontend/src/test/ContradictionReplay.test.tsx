import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { ContradictionReplay } from '../components/ContradictionReplay';
import { EvidenceXPage } from '../pages/EvidenceXPage';
import type { ConsistencyFinding } from '../types/api';

const { getTimeline, reviewFinding, notify, getConsistency } = vi.hoisted(() => ({
  getTimeline: vi.fn(), reviewFinding: vi.fn(), notify: vi.fn(), getConsistency: vi.fn(),
}));
vi.mock('../context/WorkspaceContext', () => ({
  useWorkspace: () => ({ activeInvestigationId: 'case', notify, userProfile: { display_name: 'Inspector' } }),
}));
vi.mock('../api/client', () => {
  class ApiError extends Error { status = 404; }
  return { ApiError, api: {
    getTimeline, reviewFinding, getConsistency,
    getIpdr: async () => { throw new ApiError(); },
  } };
});
const finding: ConsistencyFinding = {
  id: 'finding', investigation_id: 'case', inconsistency_type: 'TRANSACTION_MISMATCH',
  title: 'Amount differs', explanation: 'The reported amounts differ.',
  severity: 'MEDIUM', uncertainty_indicator: 'Check transaction stages',
  record_a_id: 'a', record_a_evidence_id: 'one', record_a_source: 'bank.csv',
  record_a_location: 'Row 2', record_a_summary: 'Reported amount 80',
  record_b_id: 'b', record_b_evidence_id: 'two', record_b_source: 'email.txt',
  record_b_location: 'Line 1', record_b_summary: 'Reported amount 50',
  matching_methodology: 'Shared reference', review_status: 'PENDING',
  reviewer_notes: '', created_at: '2026-01-01T00:00:00Z',
};

it('loads on demand, orders cited records and pauses at the discrepancy', async () => {
  getTimeline.mockResolvedValue({ events: [
    { investigation_id: 'case', record_id: 'a', evidence_id: 'one',
      normalized_timestamp: '2026-01-01T10:06:00', timestamp_status: 'VALID' },
    { investigation_id: 'case', record_id: 'b', evidence_id: 'two',
      normalized_timestamp: '2026-01-01T10:00:00Z', timestamp_status: 'VALID' },
  ] });
  const openSource = vi.fn();
  render(<ContradictionReplay finding={finding} openSource={openSource} />);
  expect(getTimeline).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Replay contradiction' }));
  const first = await screen.findByRole('button', { name: /10:00.*email/ });
  expect(first).toHaveAttribute('aria-current', 'step');
  fireEvent.click(screen.getAllByRole('button', { name: 'Open source' })[0]);
  expect(openSource).toHaveBeenCalledWith('two', 'Line 1', 'b');
  fireEvent.change(screen.getByRole('combobox', { name: 'Speed' }), { target: { value: '2' } });
  fireEvent.click(screen.getByRole('button', { name: 'Play' }));
  await screen.findByText('Flagged discrepancy · playback paused', {}, { timeout: 2500 });
  expect(screen.getByText(finding.explanation)).toBeVisible();
});

it('keeps both source citations available when timestamps are absent', async () => {
  getTimeline.mockResolvedValue({ events: [] });
  render(<ContradictionReplay finding={finding} openSource={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: 'Replay contradiction' }));
  await screen.findByText(/Chronological order is unavailable/);
  expect(screen.getAllByRole('button', { name: 'Open source' })).toHaveLength(2);
  expect(screen.queryByRole('button', { name: 'Play' })).toBeNull();
});

it('shares EvidenceX notes and retries a rejected decision on the same finding', async () => {
  getConsistency.mockResolvedValue({ findings: [finding], by_type: {} });
  getTimeline.mockRejectedValue(new Error('Unavailable'));
  reviewFinding.mockRejectedValueOnce(new Error('Offline')).mockResolvedValueOnce({ audit_id: 'audit' });
  render(<EvidenceXPage />);
  fireEvent.click(await screen.findByText('Replay contradiction'));
  await screen.findByText('Retry');
  expect(reviewFinding).not.toHaveBeenCalled();
  const notes = screen.getByLabelText('Replay review notes');
  fireEvent.change(notes, { target: { value: 'Compared sources' } });
  expect(screen.getByLabelText('Verification notes for finding')).toHaveValue('Compared sources');
  fireEvent.click(screen.getByText('Accept'));
  expect(screen.getByText('Confirm Flag')).toBeDisabled();
  await waitFor(() => expect(notify).toHaveBeenCalledWith('error', expect.stringContaining('Offline')));
  expect(notes).toHaveValue('Compared sources');
  fireEvent.click(screen.getByText('Accept'));
  expect(reviewFinding).toHaveBeenCalledTimes(2);
  expect(reviewFinding).toHaveBeenLastCalledWith('finding', {
    target_type: 'CONSISTENCY_FINDING', review_status: 'ACCEPTED',
    reviewer_notes: 'Compared sources', reviewer: 'Inspector',
  });
  await waitFor(() => expect(getConsistency).toHaveBeenCalledTimes(2));
});
