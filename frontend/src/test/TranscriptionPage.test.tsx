import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { TranscriptionPage, formatTime } from '../pages/TranscriptionPage';

const mocks = vi.hoisted(() => ({ request: vi.fn(), fetchBlob: vi.fn(), notify: vi.fn() }));
vi.mock('../api/client', () => ({ request: mocks.request, fetchBlob: mocks.fetchBlob }));
vi.mock('../context/WorkspaceContext', () => ({ useWorkspace: () => ({
  investigations: [{ id: 'case', title: 'Case' }], activeInvestigationId: 'case',
  setActiveInvestigationId: vi.fn(), notify: mocks.notify,
}) }));

describe('transcription workspace', () => {
  it('formats timestamps', () => {
    expect(formatTime(3671.9)).toBe('01:01:11');
  });

  it('searches, edits and saves a transcript', async () => {
    const job = { id: 'job', investigation_id: 'case', filename: 'recording.wav', media_type: 'audio',
      size_bytes: 1024, status: 'COMPLETED', progress: 100, duration: 4, language: 'hi', error: null,
      segments: [{ start: 0, end: 2, text: 'नमस्ते', speaker: 'A', words: [] },
        { start: 2, end: 4, text: 'Second line', speaker: null, words: [] }] };
    mocks.request.mockImplementation((_path: string, opts?: { method?: string; body?: string }) => {
      if (opts?.method === 'PATCH') return Promise.resolve({ ...job, segments: JSON.parse(opts.body!).segments });
      return Promise.resolve([job]);
    });
    mocks.fetchBlob.mockResolvedValue(new Blob(['audio']));
    if (!URL.createObjectURL) URL.createObjectURL = vi.fn(() => 'blob:test');
    if (!URL.revokeObjectURL) URL.revokeObjectURL = vi.fn();
    render(<TranscriptionPage />);
    const search = await screen.findByPlaceholderText('Search transcript');
    fireEvent.change(search, { target: { value: 'Second' } });
    expect(screen.queryByLabelText('Transcript segment 1')).not.toBeInTheDocument();
    fireEvent.change(search, { target: { value: '' } });
    fireEvent.change(screen.getByLabelText('Transcript segment 1'), { target: { value: 'Edited' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(mocks.request).toHaveBeenCalledWith('/api/transcriptions/job',
      expect.objectContaining({ method: 'PATCH', body: expect.stringContaining('Edited') })));
  });
});
