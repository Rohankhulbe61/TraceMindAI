import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import type { Node, NodeProps } from '@xyflow/react';
import { GraphCard, GraphGroup, type CardData } from '../components/graph/GraphCanvasElements';

vi.mock('@xyflow/react', async importOriginal => ({
  ...await importOriginal<typeof import('@xyflow/react')>(),
  Handle: () => <span />,
}));

describe('Evidence graph cards', () => {
  it('renders type, identifier and status for evidence and distinguishes gaps', () => {
    const data: CardData = { rawNode: { id: 'gap', category: 'Missing evidence',
      label: 'Settlement ledger', data: { verification_status: 'NEW' } },
      active: true, dimmed: false, cluster: false };
    const { container } = render(<GraphCard {...({ data } as NodeProps<Node<CardData>>)} />);
    expect(screen.getByText('Missing evidence')).toBeVisible();
    expect(screen.getByText('Settlement ledger')).toBeVisible();
    expect(screen.getByText('NEW')).toBeVisible();
    expect(container.querySelector('.is-gap.is-active')).toBeTruthy();
  });

  it('renders a named cluster boundary', () => {
    render(<GraphGroup {...({ data: { label: 'Transaction' } } as NodeProps<Node<{ label: string }>>)} />);
    expect(screen.getByText('Transaction')).toBeVisible();
  });
});
