import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { SarvamTools } from '../components/SarvamTools';

const mocks = vi.hoisted(() => ({
  list: vi.fn().mockResolvedValue([]),
  translate: vi.fn().mockResolvedValue({ text: 'नमस्ते' }),
  search: vi.fn().mockResolvedValue({ considered: 1, sent: 1, results: [] }),
  speak: vi.fn(), document: vi.fn(), audio: vi.fn(), job: vi.fn(),
}));
vi.mock('../api/client', () => ({
  api: { listEvidence: mocks.list },
  sarvamTools: mocks,
}));

describe('Sarvam tools', () => {
  it('only sends text after an explicit translation action', async () => {
    render(<SarvamTools caseId="case" onChat={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Language' }));
    fireEvent.change(screen.getByPlaceholderText('Enter text or paste a reply'), { target: { value: 'Hello' } });
    fireEvent.change(screen.getByLabelText('Language'), { target: { value: 'hi-IN' } });
    expect(mocks.translate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Translate' }));
    await waitFor(() => expect(mocks.translate).toHaveBeenCalledWith('Hello', 'hi-IN'));
    await waitFor(() => expect(screen.getByPlaceholderText('Enter text or paste a reply')).toHaveValue('नमस्ते'));
  });

  it('requires a case and a query before searching', async () => {
    render(<SarvamTools caseId="" onChat={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    fireEvent.change(screen.getByPlaceholderText('Describe what to find'), { target: { value: 'invoice' } });
    expect(screen.getByRole('button', { name: 'Search with Sarvam' })).toBeDisabled();
    expect(mocks.search).not.toHaveBeenCalled();
  });
});
