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
    target: { files: [new File(['jpeg'], name, { type: 'image/jpeg' })] },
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
  selectReference('invalid.jpg');
  expect(screen.getByRole('alert')).toHaveTextContent('unique filenames');
  expect(searchButton()).toBeDisabled();
  selectReference();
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
  selectReference('invalid.png');
  expect(screen.queryByRole('table')).toBeNull();
  expect(searchButton()).toBeDisabled();
});
