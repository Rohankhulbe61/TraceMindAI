import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { DestinationMap } from '../components/DestinationMap';
import { DestinationIntelligence } from '../components/DestinationIntelligence';
import { CdrTowerMap } from '../components/CdrTowerMap';
import { api } from '../api/client';
import type { CdrTower, IpdrLead } from '../types/api';

type DestRow = Awaited<ReturnType<typeof api.getIpdrDestinations>>['destinations'][number];

function makeDest(overrides: Partial<DestRow> & { ip: string }): DestRow {
  return {
    country: 'India',
    city: 'Mumbai',
    latitude: 19.076,
    longitude: 72.8777,
    accuracy_radius_km: 50,
    asn: 15169,
    organization: 'Example Network',
    sessions: 12,
    application: 'HTTPS',
    address_type: 'public',
    ...overrides,
  };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('DestinationMap rendering and marker behavior', () => {
  it('renders valid markers including (0, 0) and date-line coordinates, and excludes invalid coordinates', () => {
    const rows: DestRow[] = [
      makeDest({ ip: '198.51.100.1', country: 'Null Island', city: 'Origin', latitude: 0, longitude: 0 }),
      makeDest({ ip: '198.51.100.2', country: 'Fiji', city: 'Suva East', latitude: -18.14, longitude: 180 }),
      makeDest({ ip: '198.51.100.3', country: 'Fiji', city: 'Suva West', latitude: -18.14, longitude: -180 }),
      makeDest({ ip: '198.51.100.4', latitude: Number.NaN, longitude: 10 }),
      makeDest({ ip: '198.51.100.5', latitude: 95, longitude: 10 }),
      makeDest({ ip: '198.51.100.6', latitude: 10, longitude: -181 }),
      makeDest({ ip: '198.51.100.7', latitude: null, longitude: null }),
    ];

    const { container } = render(
      <DestinationMap rows={rows} results={{}} linked={new Map()} selected="" onSelect={vi.fn()} />,
    );

    const svg = container.querySelector('.ip-viewport svg');
    expect(svg).toHaveAttribute('viewBox', '0 0 960 470');
    expect(svg).toHaveAttribute('preserveAspectRatio', 'xMidYMid meet');

    expect(screen.getByRole('button', { name: 'Inspect 198.51.100.1' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Inspect 198.51.100.2' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Inspect 198.51.100.3' })).toBeInTheDocument();

    for (const invalidIp of ['198.51.100.4', '198.51.100.5', '198.51.100.6', '198.51.100.7']) {
      expect(screen.queryByRole('button', { name: `Inspect ${invalidIp}` })).not.toBeInTheDocument();
    }

    // Coordinates near +/-180 should remain within the SVG viewport percentages.
    const eastDot = screen.getByRole('button', { name: 'Inspect 198.51.100.2' });
    const westDot = screen.getByRole('button', { name: 'Inspect 198.51.100.3' });
    expect(Number.parseFloat(eastDot.style.left)).toBeGreaterThan(80);
    expect(Number.parseFloat(westDot.style.left)).toBeLessThan(20);
  });

  it('shows appropriate empty states when no coordinates or no matching destinations exist', () => {
    const { rerender } = render(
      <DestinationMap
        rows={[makeDest({ ip: '10.0.0.1', latitude: null, longitude: null, address_type: 'non-public' })]}
        results={{}}
        linked={new Map()}
        selected=""
        onSelect={vi.fn()}
      />,
    );
    expect(screen.getByText('No usable geographic coordinates are available for these destinations.')).toBeInTheDocument();

    rerender(<DestinationMap rows={[]} results={{}} linked={new Map()} selected="" onSelect={vi.fn()} />);
    expect(screen.getByText('No destinations match the current filters.')).toBeInTheDocument();
  });

  it('clusters multiple IPs at identical or nearby coordinates and lets investigators inspect each one', () => {
    const rows: DestRow[] = [
      makeDest({ ip: '8.8.8.8', city: 'Mountain View', country: 'United States', latitude: 37.386, longitude: -122.0838, asn: 15169, organization: 'GOOGLE', sessions: 50 }),
      makeDest({ ip: '8.8.4.4', city: 'Mountain View', country: 'United States', latitude: 37.386, longitude: -122.0838, asn: 15169, organization: 'GOOGLE', sessions: 20 }),
      makeDest({ ip: '8.8.8.9', city: 'Palo Alto', country: 'United States', latitude: 37.4419, longitude: -122.143, asn: 15169, organization: 'GOOGLE', sessions: 5 }),
    ];

    const onSelect = vi.fn();
    const { rerender } = render(
      <DestinationMap rows={rows} results={{}} linked={new Map()} selected="" onSelect={onSelect} />,
    );

    const clusterBtn = screen.getByRole('button', { name: 'Inspect 3 IPs at Mountain View, United States' });
    expect(clusterBtn).toHaveTextContent('3');
    fireEvent.mouseEnter(clusterBtn);
    expect(screen.getByRole('tooltip')).toHaveTextContent('3 IPs at Mountain View, United States');

    fireEvent.click(clusterBtn);
    expect(onSelect).toHaveBeenCalledWith('8.8.8.8');

    rerender(<DestinationMap rows={rows} results={{}} linked={new Map()} selected="8.8.8.8" onSelect={onSelect} />);
    expect(clusterBtn).toHaveAttribute('aria-pressed', 'true');
    const inspector = screen.getByLabelText('Selected destination details');
    expect(within(inspector).getByText('3 IPs at this approximate location')).toBeInTheDocument();
    expect(within(inspector).getByText(/not the same physical device or person/i)).toBeInTheDocument();
    expect(within(inspector).getByText(/AS15169 · GOOGLE/)).toBeInTheDocument();

    const picker = within(inspector).getByLabelText('IPs at this location');
    fireEvent.change(picker, { target: { value: '8.8.4.4' } });
    expect(onSelect).toHaveBeenLastCalledWith('8.8.4.4');

    // Center on the selected location, then zoom in to 16x to separate the nearby coordinate (8.8.8.9) from the identical pair (8.8.8.8, 8.8.4.4).
    fireEvent.click(within(inspector).getByRole('button', { name: /Center/i }));
    const zoomIn = screen.getByRole('button', { name: 'Zoom in' });
    fireEvent.click(zoomIn);
    fireEvent.click(zoomIn);
    expect(screen.getByRole('button', { name: 'Inspect 2 IPs at Mountain View, United States' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Inspect 8.8.8.9' })).toBeInTheDocument();
  });

  it('smoothly renders 120 destination IP markers without errors', () => {
    const rows: DestRow[] = Array.from({ length: 120 }, (_, i) =>
      makeDest({
        ip: `198.51.${Math.floor(i / 250)}.${(i % 250) + 1}`,
        latitude: -60 + (i % 120),
        longitude: -170 + ((i * 13) % 340),
        city: `City-${i}`,
        country: `Country-${i % 10}`,
        sessions: i + 1,
      }),
    );

    const { container } = render(
      <DestinationMap rows={rows} results={{}} linked={new Map()} selected="" onSelect={vi.fn()} />,
    );
    expect(container.querySelectorAll('button.ip-dot').length).toBeGreaterThan(30);
  });
});

describe('DestinationIntelligence synchronization and stale-data prevention', () => {
  it('synchronizes map and table across pages, updates reputation colors, filters apps, preserves selection on collapse, and prevents stale investigation data', async () => {
    const caseADestinations: DestRow[] = Array.from({ length: 12 }, (_, idx) =>
      makeDest({
        ip: `203.0.113.${idx + 1}`,
        city: `City-${idx + 1}`,
        country: 'CountryA',
        latitude: -40 + idx * 7,
        longitude: -120 + idx * 22,
        application: idx === 11 ? 'WhatsApp' : 'HTTPS',
        sessions: 100 - idx,
      }),
    );
    const caseBDestinations: DestRow[] = [
      makeDest({
        ip: '198.51.100.99',
        city: 'Berlin',
        country: 'Germany',
        latitude: 52.52,
        longitude: 13.405,
        application: 'SSH',
        sessions: 7,
      }),
    ];

    let resolveCaseStale!: (value: { destinations: DestRow[]; external_enabled: boolean }) => void;
    const getDestinations = vi
      .spyOn(api, 'getIpdrDestinations')
      .mockResolvedValueOnce({ destinations: caseADestinations, external_enabled: true });
    vi.spyOn(api, 'getIpdrReputation').mockResolvedValue({
      risk: { level: 'High', reasons: ['VirusTotal malicious detections: 5'] },
      providers: { virustotal: { last_analysis_stats: { malicious: 5, suspicious: 0, harmless: 60, undetected: 5 } } },
    });

    const lead: IpdrLead = {
      id: 'lead-11',
      rank: 1,
      score: 90,
      kind: 'session_upload',
      msisdn: '919000000001',
      title: 'Large upload to 203.0.113.11',
      what_happened: 'Uploaded data.',
      compared_with: 'Baseline.',
      why_it_matters: 'Check.',
      innocent_explanation: 'Backup.',
      ipdr_limit: 'No content.',
      next_record: 'Logs.',
      source_rows: [42],
      source_row_count: 1,
      ranking_reason: 'Volume.',
      dest_ip: '203.0.113.11',
    };
    const onViewRows = vi.fn();

    const { rerender } = render(
      <DestinationIntelligence investigationId="case-a" leads={[lead]} onViewRows={onViewRows} />,
    );

    // Geographic accuracy disclaimer must be present.
    expect(
      screen.getByText(/IP geolocation represents an approximate network infrastructure location and does not establish a person's precise physical location\./i),
    ).toBeInTheDocument();

    // Wait for case-a destinations; WhatsApp (idx 11) should be hidden by default.
    await screen.findByRole('button', { name: 'Inspect 203.0.113.11' });
    expect(screen.queryByRole('button', { name: 'Inspect 203.0.113.12' })).not.toBeInTheDocument();

    // Selecting marker on page 2 navigates table to page 2 and highlights row.
    fireEvent.click(screen.getByRole('button', { name: 'Inspect 203.0.113.11' }));
    const rowButton = await screen.findByRole('button', { name: '203.0.113.11' });
    expect(rowButton.closest('tr')).toHaveAttribute('data-selected', 'true');
    expect(screen.getByText('Selected on map')).toBeInTheDocument();

    // Source rows can be opened from the selected marker inspector.
    fireEvent.click(screen.getByRole('button', { name: 'View source rows (42)' }));
    expect(onViewRows).toHaveBeenCalledWith([42]);

    // Collapsing and expanding map preserves selected IP.
    fireEvent.click(screen.getByRole('button', { name: 'Collapse map' }));
    expect(screen.queryByRole('button', { name: 'Inspect 203.0.113.11' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Expand map' }));
    expect(screen.getByRole('button', { name: 'Inspect 203.0.113.11' })).toHaveAttribute('aria-pressed', 'true');

    // Reputation update updates marker color/risk without removing the marker.
    const checkButtons = screen.getAllByRole('button', { name: 'Check providers' });
    fireEvent.click(checkButtons[0]);
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Inspect 203.0.113.11' })).toHaveAttribute('data-risk', 'High');
    });

    // Unchecking "Hide recognized applications" reveals WhatsApp on both map and table.
    fireEvent.click(screen.getByRole('checkbox', { name: /Hide recognized applications/i }));
    expect(screen.getByRole('button', { name: 'Inspect 203.0.113.12' })).toBeInTheDocument();

    // Table-to-map selection when map is collapsed re-expands map and highlights marker.
    fireEvent.click(screen.getByRole('button', { name: 'Collapse map' }));
    fireEvent.click(screen.getByRole('button', { name: '203.0.113.1' }));
    expect(screen.getByRole('button', { name: 'Inspect 203.0.113.1' })).toHaveAttribute('aria-pressed', 'true');

    // Investigation switching clears stale selection/results and ignores late responses from prior case.
    getDestinations.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveCaseStale = resolve;
        }),
    );
    rerender(<DestinationIntelligence investigationId="case-stale" leads={[]} />);
    expect(screen.queryByText('203.0.113.1')).not.toBeInTheDocument();

    getDestinations.mockResolvedValueOnce({ destinations: caseBDestinations, external_enabled: false });
    rerender(<DestinationIntelligence investigationId="case-b" leads={[]} />);

    await screen.findByRole('button', { name: 'Inspect 198.51.100.99' });
    // Late resolution for case-stale must NOT overwrite case-b.
    resolveCaseStale({ destinations: caseADestinations, external_enabled: true });
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Inspect 198.51.100.99' })).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Inspect 203.0.113.1' })).not.toBeInTheDocument();
    });
  });
});

describe('CdrTowerMap projection, overlaps, and coordinate validation', () => {
  it('handles zero coordinates, date-line wrapping, overlapping towers, and invalid coordinates', () => {
    const towers: CdrTower[] = [
      { cell_id: 'DL-E', operator: '', plmn: '', lac: '1', tac: '', coordinate_status: 'mapped', latitude: 0, longitude: 179.9 },
      { cell_id: 'DL-W', operator: '', plmn: '', lac: '1', tac: '', coordinate_status: 'mapped', latitude: 0, longitude: -179.9 },
      { cell_id: 'DUP-A', operator: '', plmn: '', lac: '1', tac: '', coordinate_status: 'mapped', latitude: 0, longitude: 179.9 },
      { cell_id: 'BAD-NAN', operator: '', plmn: '', lac: '1', tac: '', coordinate_status: 'mapped', latitude: Number.NaN, longitude: 10 },
      { cell_id: 'CONFLICT', operator: '', plmn: '', lac: '1', tac: '', coordinate_status: 'conflicting', latitude: 20, longitude: 20 },
    ];

    const { container, rerender } = render(<CdrTowerMap towers={towers} activeTowers={new Set([0, 2])} />);
    const map = screen.getByRole('img', { name: 'Map of reported cell tower coordinates' });
    expect(map).toHaveAttribute('preserveAspectRatio', 'xMidYMid meet');

    expect(within(map).getByText('Cell DL-E (current step) · 0, 179.9')).toBeInTheDocument();
    expect(within(map).getByText('Cell DUP-A (current step) · 0, 179.9')).toBeInTheDocument();
    expect(within(map).getByText('Cell DL-W · 0, -179.9')).toBeInTheDocument();
    expect(within(map).queryByText(/BAD-NAN/)).not.toBeInTheDocument();
    expect(within(map).queryByText(/CONFLICT/)).not.toBeInTheDocument();

    // DL-E (179.9) should be to the left of DL-W (-179.9) across the international date line, and DL-E/DUP-A fanned into distinct coordinates.
    const circles = Array.from(container.querySelectorAll('circle[stroke-width="2"]'));
    expect(circles).toHaveLength(3);
    const coords = new Set(circles.map((c) => `${c.getAttribute('cx')},${c.getAttribute('cy')}`));
    expect(coords.size).toBe(3);
    expect(within(map).getByText('2')).toBeInTheDocument();

    // Verify (0, 0) renders validly as well.
    rerender(
      <CdrTowerMap
        towers={[{ cell_id: 'ZERO', operator: '', plmn: '', lac: '1', tac: '', coordinate_status: 'mapped', latitude: 0, longitude: 0 }]}
        activeTowers={new Set([0])}
      />,
    );
    expect(within(screen.getByRole('img', { name: 'Map of reported cell tower coordinates' })).getByText('Cell ZERO (current step) · 0, 0')).toBeInTheDocument();
  });
});
