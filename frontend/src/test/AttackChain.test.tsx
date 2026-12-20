import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AttackChain } from '../components/graph/AttackChain';
import { apiTime } from '../lib/apiTime';

const nodes = ['source', 'gateway', 'destination'].map(id => ({
  id, label: id, category: 'Host', data: { is_core: true },
}));
const edges = [1, 0].map(i => ({
  id: String(i), label: 'accessed', category: 'accessed',
  source: nodes[i].id, target: nodes[i + 1].id,
  data: { stage: i + 1, timestamp: '2026-12-01T03:00:00Z', event_ids: ['EVT-' + i], finding_id: 'DET-' + i },
}));

describe('Structured attack chain', () => {
  it('orders stages and exports only relationships matching the search', async () => {
    const user = userEvent.setup();
    const exportGraph = vi.fn();
    render(<AttackChain nodes={nodes} edges={edges} compact={false} changeMode={vi.fn()} exportGraph={exportGraph} />);
    expect(screen.getAllByText(/^S[12]$/, { selector: 'span' }).map(e => e.textContent)).toEqual(['S1', 'S2']);
    await user.type(screen.getByLabelText('Search attack chain'), 'evt-1');
    expect(screen.queryByText('source')).not.toBeInTheDocument();
    await user.click(screen.getByText('accessed'));
    expect(screen.getByText('EVT-1')).toBeVisible();
    await user.click(screen.getByText('Export JSON'));
    expect(exportGraph).toHaveBeenCalledWith(nodes.slice(1), [edges[0]]);
    await user.click(screen.getByText('gateway'));
    expect(screen.getByText('source')).toBeVisible();
    expect(screen.getByText('destination')).toBeVisible();
  });

  it('treats offsetless API timestamps as UTC and honors explicit offsets', () => {
    expect(apiTime('2026-12-01T03:00:00').toISOString()).toBe('2026-12-01T03:00:00.000Z');
    expect(apiTime('2026-12-01T08:30:00+05:30')).toEqual(apiTime('2026-12-01T03:00:00Z'));
  });
});
