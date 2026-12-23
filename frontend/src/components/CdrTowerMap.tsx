import { useMemo } from 'react';
import type { CdrTower } from '../types/api';
// Natural Earth 1:110m land polygons, reduced to coordinate rings rounded to four decimals.
// Source: https://github.com/nvkelso/natural-earth-vector/blob/ca96624a56bd078437bca8184e78163e5039ad19/geojson/ne_110m_land.geojson
import land from '../assets/natural-earth-land.json';

const WIDTH = 720;
const HEIGHT = 360;
const wrapLongitude = (longitude: number) => ((longitude + 180) % 360 + 360) % 360 - 180;

function centerLongitude(longitudes: number[]) {
  const sorted = longitudes.toSorted((a, b) => a - b);
  let gap = -1;
  let start = sorted[0];
  for (let index = 0; index < sorted.length; index++) {
    const next = sorted[index + 1] ?? sorted[0] + 360;
    if (next - sorted[index] > gap) {
      gap = next - sorted[index];
      start = next;
    }
  }
  return wrapLongitude(start + (360 - gap) / 2);
}

function prepareMap(towers: CdrTower[]) {
  const points = towers.flatMap((tower, index) =>
    tower.latitude === undefined || tower.longitude === undefined ? [] :
      [{ index, latitude: tower.latitude, longitude: tower.longitude, cellId: tower.cell_id }],
  );
  if (!points.length) return null;
  const centerLon = centerLongitude(points.map((point) => point.longitude));
  const latitudes = points.map((point) => point.latitude);
  const centerLat = (Math.min(...latitudes) + Math.max(...latitudes)) / 2;
  const longitudeScale = Math.max(0.15, Math.cos(centerLat * Math.PI / 180));
  const maxOffsetX = Math.max(0.012, ...points.map((point) => Math.abs(wrapLongitude(point.longitude - centerLon)) * longitudeScale));
  const maxOffsetY = Math.max(0.012, ...latitudes.map((latitude) => Math.abs(latitude - centerLat)));
  const scale = Math.min((WIDTH / 2 - 72) / maxOffsetX, (HEIGHT / 2 - 42) / maxOffsetY);
  const x = (longitude: number) => WIDTH / 2 + (longitude - centerLon) * longitudeScale * scale;
  const y = (latitude: number) => HEIGHT / 2 - (latitude - centerLat) * scale;
  // Natural Earth land rings are split at the date line. Draw neighboring copies for wrapped views.
  const paths = [-360, 0, 360].map((offset) =>
    land.map((polygon) => polygon.map((ring) =>
      ring.map(([lon, lat], index) => `${index === 0 ? 'M' : 'L'}${x(lon + offset).toFixed(1)},${y(lat).toFixed(1)}`).join('') + 'Z',
    ).join('')).join(''),
  );
  return {
    paths,
    markers: points.map((point) => ({
      ...point, x: x(centerLon + wrapLongitude(point.longitude - centerLon)), y: y(point.latitude),
    })),
    longitudeAt: (pixel: number) => wrapLongitude(centerLon + (pixel - WIDTH / 2) / (longitudeScale * scale)),
    latitudeAt: (pixel: number) => centerLat - (pixel - HEIGHT / 2) / scale,
  };
}

function degrees(value: number, positive: string, negative: string) {
  return `${Math.abs(value).toFixed(3)}°${value < 0 ? negative : positive}`;
}

export function CdrTowerMap({ towers, activeTowers }: { towers: CdrTower[]; activeTowers: Set<number> }) {
  const map = useMemo(() => prepareMap(towers), [towers]);
  if (!map) return <p className="rounded-md border border-[var(--border-subtle)] p-3 text-sm">
    No tower coordinates are available for the displayed steps. The timeline still shows recorded cell IDs.
  </p>;

  const markers = [...map.markers].sort((a, b) => Number(activeTowers.has(a.index)) - Number(activeTowers.has(b.index)));
  return <figure className="min-w-0 space-y-1">
    <svg role="img" aria-label="Map of reported cell tower coordinates" className="block w-full rounded-lg border border-[var(--border-subtle)]"
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`} style={{ background: 'var(--glass-solid-bg)' }}>
      {map.paths.map((path, index) => <path key={index} d={path} fill="var(--glass-subtle-bg)"
        fillRule="evenodd" stroke="var(--border-strong)" strokeWidth={1} />)}
      <g fill="var(--text-secondary)" fontSize={13}>
        {[144, 288, 432, 576].map((pixel) => <g key={pixel}>
          <line x1={pixel} x2={pixel} y1={0} y2={HEIGHT} stroke="var(--border-subtle)" strokeDasharray="4 5" />
          <text x={pixel} y={HEIGHT - 9} textAnchor="middle">{degrees(map.longitudeAt(pixel), 'E', 'W')}</text>
        </g>)}
        {[72, 144, 216, 288].map((pixel) => {
          const latitude = map.latitudeAt(pixel);
          return Math.abs(latitude) <= 90 && <g key={pixel}>
            <line x1={0} x2={WIDTH} y1={pixel} y2={pixel} stroke="var(--border-subtle)" strokeDasharray="4 5" />
            <text x={8} y={pixel - 5}>{degrees(latitude, 'N', 'S')}</text>
          </g>;
        })}
      </g>
      {markers.map((marker) => {
        const active = activeTowers.has(marker.index);
        return <circle key={marker.index} cx={marker.x} cy={marker.y} r={active ? 8 : 5}
          fill={active ? 'var(--accent-primary)' : 'var(--text-secondary)'}
          stroke={active ? 'var(--text-primary)' : 'var(--glass-solid-bg)'} strokeWidth={2}>
          <title>{`Cell ${marker.cellId}${active ? ' (current step)' : ''} · ${marker.latitude}, ${marker.longitude}`}</title>
        </circle>;
      })}
    </svg>
    <figcaption className="flex flex-wrap justify-between gap-x-3 text-xs">
      <span>Highlighted markers match the current playback step.</span>
      <a className="underline" href="https://www.naturalearthdata.com/about/terms-of-use/" target="_blank" rel="noreferrer">
        Basemap by Natural Earth
      </a>
    </figcaption>
  </figure>;
}
