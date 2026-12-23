import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import FaceSearchPage from '../pages/FaceSearchPage';
import { request } from '../api/client';

vi.mock('../context/AuthContext', () => ({ useOptionalAuth: () => null }));
vi.mock('../context/WorkspaceContext', () => ({
  useWorkspace: () => ({ activeInvestigationId: 'CASE-1', workspaceUid: 'test' }),
}));
vi.mock('../api/client', () => ({ localFaceSearch: true, request: vi.fn() }));

beforeEach(() => {
  vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:test');
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  render(<FaceSearchPage />);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

function selectPhoto() {
  const photo = new File(['jpeg'], 'photo.jpg', { type: 'image/jpeg' });
  fireEvent.change(screen.getByLabelText('Query photo'), { target: { files: [photo] } });
  return screen.getByAltText('Selected query');
}

const searchButton = () => screen.getByRole('button', { name: 'Search reference photos' });

it('blocks unreadable images before sending a search', () => {
  const preview = selectPhoto();
  expect(searchButton()).toBeDisabled();
  fireEvent.error(preview);
  expect(screen.getByRole('alert')).toHaveTextContent('readable JPEG or PNG');
  expect(searchButton()).toBeDisabled();
  expect(screen.queryByRole('img')).toBeNull();
  expect(request).not.toHaveBeenCalled();
});

it('rejects images above the pixel limit', () => {
  const preview = selectPhoto();
  Object.defineProperties(preview, { naturalWidth: { value: 4000 }, naturalHeight: { value: 4001 } });
  fireEvent.load(preview);
  expect(screen.getByRole('alert')).toHaveTextContent('16 megapixels');
  expect(searchButton()).toBeDisabled();
});

it('shows results only for the current selection', async () => {
  vi.mocked(request).mockResolvedValueOnce({
    faces_in_photo: 1, photos_searched: 2, photos_skipped: ['bad.jpg'],
    candidates: [{ person_id: 'SYN-P00001', photo: 'SYN-P00001.jpg', similarity: 0.82 }],
  });
  fireEvent.load(selectPhoto());
  fireEvent.click(searchButton());
  expect(await screen.findByText('SYN-P00001')).toBeInTheDocument();
  expect(request).toHaveBeenCalledWith('/api/investigations/CASE-1/face-search',
    { method: 'POST', body: expect.any(FormData) });
  selectPhoto();
  expect(screen.queryByRole('table')).toBeNull();
  expect(searchButton()).toBeDisabled();
});
