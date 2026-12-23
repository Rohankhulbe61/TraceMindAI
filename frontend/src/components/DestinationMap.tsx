import { memo, useMemo, useRef, useState } from 'react';
import { geoGraticule10, geoNaturalEarth1, geoPath } from 'd3-geo';
import { feature } from 'topojson-client';
import world from 'world-atlas/countries-110m.json';
import type { Topology, GeometryCollection } from 'topojson-specification';
import { Crosshair, Minus, Plus, RotateCcw } from 'lucide-react';
import type { api } from '../api/client';
import type { IpdrLead } from '../types/api';
import { formatCoordinates, formatLocation, isValidCoordinate } from '../utils/geo';
import './DestinationMap.css';

type Destination = Awaited<ReturnType<typeof api.getIpdrDestinations>>['destinations'][number];
type Reputation = Awaited<ReturnType<typeof api.getIpdrReputation>>;
type ProjectedPoint = { row: Destination; x: number; y: number };
type Group = { key: string; x: number; y: number; items: Destination[] };
type View = { x: number; y: number; zoom: number };

const home: View = { x: 0, y: 0, zoom: 1 };
const W = 960;
const H = 470;
const CLUSTER_RADIUS_PX = 14;
const topology = world as unknown as Topology<{ countries: GeometryCollection }>;
const countries = feature(topology, topology.objects.countries);
const projection = geoNaturalEarth1().fitExtent([[14, 14], [W - 14, H - 14]], { type: 'Sphere' });
const path = geoPath(projection);
const sphere = path({ type: 'Sphere' }) || '';
const grid = path(geoGraticule10()) || '';
const land = countries.features.map((country) => path(country) || '');

const Land = memo(function Land() {
  return (
    <>
      <path d={sphere} className="ip-sphere" vectorEffect="non-scaling-stroke" />
      <path d={grid} className="ip-grid" vectorEffect="non-scaling-stroke" />
      {land.map((d, i) => (
        <path key={i} d={d} className="ip-land" vectorEffect="non-scaling-stroke" />
      ))}
    </>
  );
});

const riskColorVar = {
  High: 'var(--ip-risk-high)',
  Medium: 'var(--ip-risk-medium)',
  Low: 'var(--ip-risk-low)',
  Unassessed: 'var(--ip-risk-unassessed)',
} as const;

const riskPriority = ['High', 'Medium', 'Low'] as const;

const clamp = (n: number, min: number, max: number) => Math.max(min, Math.min(max, n));
const constrain = (x: number, y: number, zoom: number): View => ({
  x: clamp(x, W * (1 - zoom), 0),
  y: clamp(y, H * (1 - zoom), 0),
  zoom,
});

function zoomAt(view: View, factor: number, x = W / 2, y = H / 2): View {
  const zoom = clamp(view.zoom * factor, 1, 16);
  return constrain(
    x - ((x - view.x) * zoom) / view.zoom,
    y - ((y - view.y) * zoom) / view.zoom,
    zoom,
  );
}

function projectDestinations(rows: Destination[]): ProjectedPoint[] {
  const seen = new Set<string>();
  const points: ProjectedPoint[] = [];
  for (const row of rows) {
    if (!row.ip || seen.has(row.ip)) continue;
    if (!isValidCoordinate(row.latitude, row.longitude)) continue;
    const point = projection([row.longitude!, row.latitude!]);
    if (!point || !Number.isFinite(point[0]) || !Number.isFinite(point[1])) continue;
    seen.add(row.ip);
    points.push({ row, x: point[0], y: point[1] });
  }
  return points;
}

function clusterPoints(points: ProjectedPoint[], zoom: number): Group[] {
  const exactGroups = new Map<string, { x: number; y: number; items: Destination[] }>();
  for (const point of points) {
    const exactKey = `${point.row.latitude},${point.row.longitude}`;
    const existing = exactGroups.get(exactKey);
    if (existing) {
      existing.items.push(point.row);
    } else {
      exactGroups.set(exactKey, { x: point.x, y: point.y, items: [point.row] });
    }
  }

  const baseGroups = Array.from(exactGroups.values());
  if (zoom >= 16) {
    return baseGroups.map((group) => ({
      ...group,
      key: group.items.map((item) => item.ip).join('|'),
    }));
  }

  const merged: Array<{ sumX: number; sumY: number; weight: number; items: Destination[] }> = [];
  for (const group of baseGroups) {
    const target = merged.find((candidate) => {
      const cx = candidate.sumX / candidate.weight;
      const cy = candidate.sumY / candidate.weight;
      return Math.hypot((cx - group.x) * zoom, (cy - group.y) * zoom) < CLUSTER_RADIUS_PX;
    });
    if (target) {
      target.sumX += group.x * group.items.length;
      target.sumY += group.y * group.items.length;
      target.weight += group.items.length;
      target.items.push(...group.items);
    } else {
      merged.push({
        sumX: group.x * group.items.length,
        sumY: group.y * group.items.length,
        weight: group.items.length,
        items: [...group.items],
      });
    }
  }

  return merged.map((cluster) => ({
    key: cluster.items.map((item) => item.ip).join('|'),
    x: cluster.sumX / cluster.weight,
    y: cluster.sumY / cluster.weight,
    items: cluster.items,
  }));
}

export function DestinationMap({
  rows,
  results,
  linked,
  selected,
  onSelect,
  externalEnabled = false,
  onCheckReputation,
  onViewRows,
}: {
  rows: Destination[];
  results: Record<string, Reputation>;
  linked: Map<string, IpdrLead[]>;
  selected: string;
  onSelect: (ip: string) => void;
  externalEnabled?: boolean;
  onCheckReputation?: (ip: string) => void;
  onViewRows?: (numbers: number[]) => void;
}) {
  const [view, setView] = useState<View>(home);
  const [hoverKey, setHoverKey] = useState('');
  const drag = useRef<{ id: number; x: number; y: number; start: View } | null>(null);

  const projectedPoints = useMemo(() => projectDestinations(rows), [rows]);
  const groups = useMemo(
    () => clusterPoints(projectedPoints, view.zoom),
    [projectedPoints, view.zoom],
  );

  const active = useMemo(() => rows.find((row) => row.ip === selected), [rows, selected]);
  const site = useMemo(
    () => groups.find((group) => group.items.some((row) => row.ip === selected)),
    [groups, selected],
  );
  const hoveredGroup = useMemo(
    () => (hoverKey ? groups.find((group) => group.key === hoverKey) : undefined),
    [groups, hoverKey],
  );

  const orderedGroups = useMemo(() => {
    return [...groups].sort((a, b) => {
      const aSelected = a === site ? 2 : a.items.some((d) => linked.has(d.ip)) ? 1 : 0;
      const bSelected = b === site ? 2 : b.items.some((d) => linked.has(d.ip)) ? 1 : 0;
      return aSelected - bSelected;
    });
  }, [groups, site, linked]);

  function focus(group: Group) {
    const zoom = Math.max(4, view.zoom);
    setView(constrain(W / 2 - group.x * zoom, H / 2 - group.y * zoom, zoom));
  }

  const activeAsnOrg = active
    ? [active.asn != null ? `AS${active.asn}` : null, active.organization].filter(Boolean).join(' · ') ||
      (active.address_type === 'documentation' ? 'Documentation IP' : 'Network unavailable')
    : '';
  const activeRiskLevel = results[selected]?.risk.level || 'Unassessed';

  return (
    <div className="ip-map">
      <div className="ip-map-tools">
        <span>Drag to pan · Double-click to zoom · Select a marker to inspect</span>
        <div>
          <button
            type="button"
            aria-label="Zoom out"
            disabled={view.zoom <= 1}
            onClick={() => setView((prev) => zoomAt(prev, 0.5))}
          >
            <Minus size={16} />
          </button>
          <span>{view.zoom}×</span>
          <button
            type="button"
            aria-label="Zoom in"
            disabled={view.zoom >= 16}
            onClick={() => setView((prev) => zoomAt(prev, 2))}
          >
            <Plus size={16} />
          </button>
          <button type="button" aria-label="Reset map" onClick={() => setView(home)}>
            <RotateCcw size={15} />
          </button>
        </div>
      </div>

      <div
        className="ip-viewport"
        role="group"
        tabIndex={0}
        aria-label="Destination map. Use arrow keys to pan and plus or minus to zoom"
        onKeyDown={(e) => {
          if (e.target !== e.currentTarget) return;
          const moves: Record<string, number[]> = {
            ArrowLeft: [60, 0],
            ArrowRight: [-60, 0],
            ArrowUp: [0, 60],
            ArrowDown: [0, -60],
          };
          if (moves[e.key]) {
            e.preventDefault();
            const [dx, dy] = moves[e.key];
            setView((prev) => constrain(prev.x + dx, prev.y + dy, prev.zoom));
          } else if (['+', '=', '-'].includes(e.key)) {
            setView((prev) => zoomAt(prev, e.key === '-' ? 0.5 : 2));
          } else if (e.key === 'Home') {
            setView(home);
          }
        }}
        onDoubleClick={(e) => {
          if ((e.target as Element).closest('button')) return;
          const box = e.currentTarget.getBoundingClientRect();
          if (!box.width || !box.height) return;
          setView((prev) =>
            zoomAt(prev, 2, ((e.clientX - box.left) * W) / box.width, ((e.clientY - box.top) * H) / box.height),
          );
        }}
        onPointerDown={(e) => {
          if (e.button !== 0 || view.zoom === 1 || (e.target as Element).closest('button')) return;
          e.currentTarget.setPointerCapture(e.pointerId);
          drag.current = { id: e.pointerId, x: e.clientX, y: e.clientY, start: view };
        }}
        onPointerMove={(e) => {
          const p = drag.current;
          if (!p || p.id !== e.pointerId) return;
          const box = e.currentTarget.getBoundingClientRect();
          if (!box.width || !box.height) return;
          setView(
            constrain(
              p.start.x + ((e.clientX - p.x) * W) / box.width,
              p.start.y + ((e.clientY - p.y) * H) / box.height,
              p.start.zoom,
            ),
          );
        }}
        onLostPointerCapture={() => {
          drag.current = null;
        }}
        style={{ cursor: view.zoom > 1 ? 'grab' : 'zoom-in', touchAction: view.zoom > 1 ? 'none' : 'pan-y' }}
      >
        <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMidYMid meet" aria-hidden="true">
          <g transform={`translate(${view.x},${view.y}) scale(${view.zoom})`}>
            <Land />
          </g>
        </svg>

        {orderedGroups.map((group) => {
          const x = group.x * view.zoom + view.x;
          const y = group.y * view.zoom + view.y;
          if (x < -16 || y < -16 || x > W + 16 || y > H + 16) return null;
          const items = group.items;
          const first = items[0];
          const locationText = formatLocation(first.city, first.country);
          const label =
            items.length > 1 ? `${items.length} IPs at ${locationText}` : first.ip;
          const level =
            riskPriority.find((candidate) =>
              items.some((d) => results[d.ip]?.risk.level === candidate),
            ) || 'Unassessed';
          const hasLead = items.some((d) => linked.has(d.ip));
          const isSelected = group === site;
          return (
            <button
              key={group.key}
              type="button"
              aria-label={`Inspect ${label}`}
              aria-pressed={isSelected}
              data-risk={level}
              className={`ip-dot${hasLead ? ' ip-signal' : ''}`}
              style={{
                left: `${(x / W) * 100}%`,
                top: `${(y / H) * 100}%`,
                color: riskColorVar[level],
              }}
              onMouseEnter={() => setHoverKey(group.key)}
              onMouseLeave={() => setHoverKey('')}
              onClick={() => {
                setHoverKey('');
                const alreadyInGroup = items.some((item) => item.ip === selected);
                onSelect(alreadyInGroup ? selected : first.ip);
              }}
            >
              <span />
              {items.length > 1 && <b>{items.length}</b>}
            </button>
          );
        })}

        {groups.length === 0 && (
          <span className="ip-empty">
            {rows.length === 0
              ? 'No destinations match the current filters.'
              : 'No usable geographic coordinates are available for these destinations.'}
          </span>
        )}

        {hoveredGroup && (
          <div className="ip-tip" role="tooltip">
            {hoveredGroup.items.length > 1
              ? `${hoveredGroup.items.length} IPs at ${formatLocation(hoveredGroup.items[0].city, hoveredGroup.items[0].country)} · Click to inspect`
              : `${hoveredGroup.items[0].ip} · ${formatLocation(hoveredGroup.items[0].city, hoveredGroup.items[0].country)} · ${hoveredGroup.items[0].sessions.toLocaleString()} sessions`}
          </div>
        )}
      </div>

      <div className="ip-key">
        {Object.entries(riskColorVar).map(([name, color]) => (
          <span key={name}>
            <i style={{ background: color }} />
            {name}
          </span>
        ))}
        <span>
          <i style={{ border: '2px solid var(--ip-lead-ring)' }} />
          Traffic lead
        </span>
        <span>Numbers group IPs sharing approximate coordinates</span>
      </div>

      {active && (
        <div className="ip-inspect" aria-label="Selected destination details">
          {site && site.items.length > 1 && (
            <div className="mb-2 flex flex-wrap items-center gap-2 text-xs">
              <strong>{site.items.length} IPs at this approximate location</strong>
              <select
                aria-label="IPs at this location"
                value={selected}
                onChange={(e) => onSelect(e.target.value)}
              >
                {site.items.map((row) => (
                  <option key={row.ip} value={row.ip}>
                    {row.ip} · {row.application} ({row.sessions.toLocaleString()} sessions)
                  </option>
                ))}
              </select>
              <span style={{ color: 'var(--ip-muted)' }}>
                Shared or nearby IP coordinates reflect network infrastructure, not the same physical device or person.
              </span>
            </div>
          )}

          <div className="flex items-center flex-wrap gap-3">
            <strong>{active.ip}</strong>
            <span>{formatLocation(active.city, active.country)}</span>
            {isValidCoordinate(active.latitude, active.longitude) && (
              <span style={{ color: 'var(--ip-muted)' }}>
                ({formatCoordinates(active.latitude!, active.longitude!)})
              </span>
            )}
            <span>{activeAsnOrg}</span>
            <span>
              {active.application} · {active.sessions.toLocaleString()} sessions
            </span>
            <span style={{ color: riskColorVar[activeRiskLevel], fontWeight: 600 }}>
              {activeRiskLevel}
            </span>
            {externalEnabled && active.address_type === 'public' && onCheckReputation && (
              <button
                type="button"
                className="ip-inspect-action"
                onClick={() => onCheckReputation(active.ip)}
              >
                {results[active.ip] ? 'View reputation' : 'Check reputation'}
              </button>
            )}
            {site && (
              <button
                type="button"
                className="ip-inspect-action inline-flex items-center gap-1"
                onClick={() => focus(site)}
              >
                <Crosshair size={14} /> Center
              </button>
            )}
            <button type="button" className="ip-inspect-action" onClick={() => onSelect('')}>
              Clear
            </button>
          </div>

          {linked.get(selected)?.map((lead) => (
            <div key={lead.id} className="mt-2 flex flex-wrap items-center gap-3 text-xs">
              <button
                type="button"
                className="ip-inspect-action text-left"
                onClick={() => {
                  const el = document.getElementById(`ipdr-lead-${lead.id}`);
                  el?.focus();
                  el?.scrollIntoView({ block: 'center' });
                }}
              >
                #{lead.rank} · {lead.title} →
              </button>
              {onViewRows && lead.source_rows.length > 0 && (
                <button
                  type="button"
                  className="ip-inspect-action"
                  onClick={() => onViewRows(lead.source_rows)}
                >
                  View source rows ({lead.source_rows.join(', ')})
                </button>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
