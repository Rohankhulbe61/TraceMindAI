import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { ContradictionReplay } from '../components/ContradictionReplay';
import type { ConsistencyFinding } from '../types/api';

const { getTimeline } = vi.hoisted(() => ({ getTimeline: vi.fn() }));
vi.mock('../api/client', () => ({ api: { getTimeline } }));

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
