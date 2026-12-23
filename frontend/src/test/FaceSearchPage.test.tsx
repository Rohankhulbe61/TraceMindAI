import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import FaceSearchPage from '../pages/FaceSearchPage';
import { request } from '../api/client';

vi.mock('../context/AuthContext', () => ({ useOptionalAuth: () => null }));
vi.mock('../context/WorkspaceContext', () => ({
  useWorkspace: () => ({ activeInvestigationId: 'CASE-1', workspaceUid: 'test' }),
}));
vi.mock('../api/client', () => ({ localFaceSearch: false, request: vi.fn() }));

beforeEach(() => {
  vi.stubGlobal('createImageBitmap', vi.fn().mockResolvedValue({ width: 400, height: 300, close: vi.fn() }));
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
  render(<FaceSearchPage />);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

function selectPhoto() {
  const photo = new File(['jpeg'], 'photo.jpg', { type: 'image/jpeg' });
  fireEvent.change(screen.getByLabelText('Query photo'), { target: { files: [photo] } });
}

function selectReference(name = 'SYN-P00001.jpg') {
  fireEvent.change(screen.getByLabelText('Reference photos'), {
    target: { files: [new File(['jpeg'], name, { type: name.endsWith('.gif') ? 'image/gif' : 'image/jpeg' })] },
  });
}

const searchButton = () => screen.getByRole('button', { name: 'Search reference photos' });

it('blocks unreadable images before sending a search', async () => {
  vi.mocked(createImageBitmap).mockRejectedValueOnce(new Error('invalid'));
  selectReference();
  selectPhoto();
  expect(await screen.findByRole('alert')).toHaveTextContent('readable JPEG or PNG');
  expect(searchButton()).toBeDisabled();
  expect(screen.queryByRole('img')).toBeNull();
  expect(request).not.toHaveBeenCalled();
});

it('rejects images above the pixel limit', async () => {
  vi.mocked(createImageBitmap).mockResolvedValueOnce({ width: 4000, height: 4001, close: vi.fn() });
  selectPhoto();
  expect(await screen.findByRole('alert')).toHaveTextContent('16 megapixels');
  expect(searchButton()).toBeDisabled();
});

it('requires explicit, valid references online', async () => {
  selectPhoto();
  await screen.findByRole('img');
  expect(searchButton()).toBeDisabled();
  selectReference('invalid.gif');
  expect(screen.getByRole('alert')).toHaveTextContent('JPEG or PNG');
  expect(searchButton()).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Remove invalid.gif' }));
  selectReference('sample.jpg');
  expect(searchButton()).toBeEnabled();
});

it('shows results only for the current selection', async () => {
  vi.mocked(request).mockResolvedValueOnce({
    faces_in_photo: 1, photos_searched: 2, photos_skipped: ['bad.jpg'],
    candidates: [{ person_id: 'SYN-P00001', photo: 'SYN-P00001.jpg', similarity: 0.82 }],
  });
  selectPhoto();
  selectReference();
  await waitFor(() => expect(searchButton()).toBeEnabled());
  fireEvent.click(searchButton());
  expect(await screen.findByText('SYN-P00001')).toBeInTheDocument();
  expect(request).toHaveBeenCalledWith('/api/investigations/CASE-1/face-search',
    { method: 'POST', body: expect.any(FormData) });
  const body = vi.mocked(request).mock.calls[0][1]?.body as FormData;
  expect((body.get('references') as File).name).toBe('SYN-P00001.jpg');
  fireEvent.click(screen.getByRole('button', { name: 'Remove SYN-P00001.jpg' }));
  expect(screen.queryByRole('table')).toBeNull();
  expect(searchButton()).toBeDisabled();
});


it('accepts ordinary names and reserves existing person IDs across picker visits', async () => {
  vi.mocked(request).mockResolvedValueOnce({
    faces_in_photo: 1, photos_searched: 3, photos_skipped: ['SYN-P00003.jpg'],
    candidates: [{ person_id: 'SYN-P00002', photo: 'SYN-P00002.jpg', similarity: 0.9 }],
  });
  selectPhoto();
  selectReference('IMG 2026.jpg');
  selectReference('SYN-P00001_2.jpg');
  selectReference('IMG 2026.jpg');
  await waitFor(() => expect(searchButton()).toBeEnabled());
  fireEvent.click(searchButton());
  const table = await screen.findByRole('table');
  expect(table).toHaveTextContent('IMG 2026.jpg');
  const body = vi.mocked(request).mock.calls[0][1]?.body as FormData;
  expect(body.getAll('references').map(f => (f as File).name)).toEqual([
    'SYN-P00002.jpg', 'SYN-P00001_2.jpg', 'SYN-P00003.jpg',
  ]);
  expect(screen.getByText('IMG 2026.jpg', { selector: 'li' })).toBeInTheDocument();
});
