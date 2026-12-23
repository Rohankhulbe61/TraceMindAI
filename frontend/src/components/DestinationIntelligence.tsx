import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { DestinationMap } from './DestinationMap';
import { PaginationBar } from './PaginationBar';
import type { IpdrLead } from '../types/api';
import { api } from '../api/client';
import { formatLocation, isValidCoordinate } from '../utils/geo';

type Data = Awaited<ReturnType<typeof api.getIpdrDestinations>>;
type Reputation = Awaited<ReturnType<typeof api.getIpdrReputation>>;
type RiskLevel = 'High' | 'Medium' | 'Low' | 'Unassessed';

const riskStyles: Record<RiskLevel, { background: string; color: string; border: string }> = {
  High: {
    background: 'var(--status-critical-bg)',
    color: 'var(--status-critical)',
    border: '1px solid var(--status-critical-border)',
  },
  Medium: {
    background: 'var(--status-warning-bg)',
    color: 'var(--status-warning)',
    border: '1px solid var(--status-warning-border)',
  },
  Low: {
    background: 'var(--status-verified-bg)',
    color: 'var(--status-verified)',
    border: '1px solid var(--status-verified-border)',
  },
  Unassessed: {
    background: 'var(--status-neutral-bg)',
    color: 'var(--status-neutral)',
    border: '1px solid var(--status-neutral-border)',
  },
};

function RiskBadge({ level }: { level: RiskLevel }) {
  return (
    <span
      style={{
        ...riskStyles[level],
        borderRadius: 20,
        padding: '3px 10px',
        fontWeight: 600,
        whiteSpace: 'nowrap',
        display: 'inline-block',
      }}
    >
      {level}
    </span>
  );
}

function ProviderCard({ name, details }: { name: string; details: Record<string, unknown> }) {
  const titles: Record<string, string> = { virustotal: 'VirusTotal', abuseipdb: 'AbuseIPDB', ipinfo: 'IPinfo' };
  const stats = details.last_analysis_stats as Record<string, unknown> | null | undefined;
  return (
    <div style={{ border: '1px solid var(--border-subtle)', borderRadius: 10, padding: 12 }}>
      <strong>{titles[name] || name}</strong>
      {details.error ? (
        <p style={{ color: 'var(--status-critical)' }}>{String(details.error)}</p>
      ) : (
        <>
          {stats && (
            <p className="text-sm">
              Malicious {String(stats.malicious ?? '—')} · Suspicious {String(stats.suspicious ?? '—')} · Harmless{' '}
              {String(stats.harmless ?? '—')} · Undetected {String(stats.undetected ?? '—')}
            </p>
          )}
          {Object.entries(details)
            .filter(([key, value]) => key !== 'last_analysis_stats' && value != null && typeof value !== 'object')
            .map(([key, value]) => (
              <div key={key} className="text-sm mt-1">
                <span style={{ color: 'var(--text-secondary)' }}>
                  {key.replace(/([A-Z])/g, ' $1').replace(/_/g, ' ')} ·{' '}
                </span>
                {String(value)}
              </div>
            ))}
        </>
      )}
    </div>
  );
}

export function DestinationIntelligence({
  investigationId,
  leads = [],
  onViewRows,
}: {
  investigationId: string;
  leads?: IpdrLead[];
  onViewRows?: (numbers: number[]) => void;
}) {
  const [prevInvestigationId, setPrevInvestigationId] = useState(investigationId);
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState('');
  const [hide, setHide] = useState(true);
  const [mapOpen, setMapOpen] = useState(true);
  const [results, setResults] = useState<Record<string, Reputation>>({});
  const [mapIp, setMapIp] = useState('');
  const [onlyLeads, setOnlyLeads] = useState(false);
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState('');
  const [loading, setLoading] = useState('');
  const [dns, setDns] = useState<Record<string, string>>({});
  const activeInvestigationRef = useRef(investigationId);

  if (prevInvestigationId !== investigationId) {
    setPrevInvestigationId(investigationId);
    setData(null);
    setError('');
    setResults({});
    setMapIp('');
    setOnlyLeads(false);
    setQuery('');
    setPage(1);
    setSelected('');
    setLoading('');
    setDns({});
  }

  useEffect(() => {
    activeInvestigationRef.current = investigationId;
    let active = true;
    api
      .getIpdrDestinations(investigationId)
      .then((d) => {
        if (active && activeInvestigationRef.current === investigationId) {
          setData(d);
          setError('');
        }
      })
      .catch(() => {
        if (active && activeInvestigationRef.current === investigationId) {
          setData(null);
          setError('Destination intelligence unavailable');
        }
      });
    return () => {
      active = false;
    };
  }, [investigationId]);

  const linked = useMemo(() => {
    const map = new Map<string, IpdrLead[]>();
    for (const lead of leads) {
      if (!lead.dest_ip) continue;
      const list = map.get(lead.dest_ip) ?? [];
      list.push(lead);
      map.set(lead.dest_ip, list);
    }
    return map;
  }, [leads]);

  const rows = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return (data?.destinations ?? []).filter(
      (d) =>
        (!hide || !/^(whatsapp|facebook|instagram|youtube|google|netflix|spotify)$/i.test(d.application.trim())) &&
        (!onlyLeads || linked.has(d.ip)) &&
        (!needle ||
          [d.ip, d.country, d.city, d.organization, d.asn != null ? `AS${d.asn}` : '', d.application]
            .join(' ')
            .toLowerCase()
            .includes(needle)),
    );
  }, [data, hide, onlyLeads, linked, query]);

  const located = useMemo(
    () => rows.filter((d) => isValidCoordinate(d.latitude, d.longitude)),
    [rows],
  );

  const pageSize = 10;

  const selectIp = useCallback(
    (ip: string) => {
      setMapIp(ip);
      if (ip) {
        const index = rows.findIndex((row) => row.ip === ip);
        if (index >= 0) {
          setPage(Math.floor(index / pageSize) + 1);
        }
      }
    },
    [rows],
  );

  function resetFilter() {
    setMapIp('');
    setSelected('');
    setPage(1);
  }

  const check = useCallback(
    async (ip: string) => {
      const requestInvestigationId = investigationId;
      selectIp(ip);
      setSelected(ip);
      setError('');
      if (results[ip]) return;
      setLoading(ip);
      try {
        const value = await api.getIpdrReputation(requestInvestigationId, ip);
        if (activeInvestigationRef.current === requestInvestigationId) {
          setResults((prev) => ({ ...prev, [ip]: value }));
        }
      } catch {
        if (activeInvestigationRef.current === requestInvestigationId) {
          setError('Reputation lookup failed. Please retry.');
        }
      } finally {
        if (activeInvestigationRef.current === requestInvestigationId) {
          setLoading('');
        }
      }
    },
    [investigationId, results, selectIp],
  );

  const resolvePtr = useCallback(
    async (ip: string) => {
      const requestInvestigationId = investigationId;
      try {
        const r = await api.getIpdrDns(requestInvestigationId, ip);
        if (activeInvestigationRef.current === requestInvestigationId) {
          setDns((prev) => ({ ...prev, [ip]: r.hostname || r.source }));
        }
      } catch {
        if (activeInvestigationRef.current === requestInvestigationId) {
          setDns((prev) => ({ ...prev, [ip]: 'DNS unavailable' }));
        }
      }
    },
    [investigationId],
  );

  useEffect(() => {
    if (selected) document.getElementById('ipdr-results')?.scrollIntoView?.({ block: 'nearest' });
  }, [selected, results]);

  const visibleRows = rows.slice((page - 1) * pageSize, page * pageSize);

  return (
    <section className="tm-surface rounded-lg p-4 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold">Destination intelligence</h2>
          <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>
            Top 1,000 destinations · {rows.length} visible · {located.length} mapped
          </p>
        </div>
        <label className="text-sm">
          <input
            type="checkbox"
            checked={hide}
            onChange={(e) => {
              resetFilter();
              setHide(e.target.checked);
            }}
          />{' '}
          Hide recognized applications
        </label>
      </div>

      <div className="flex flex-wrap items-center gap-4 text-sm">
        <input
          type="search"
          aria-label="Filter destinations"
          className="tm-input rounded p-2 grow"
          placeholder="Filter IPs, networks, locations or apps"
          value={query}
          onChange={(e) => {
            resetFilter();
            setQuery(e.target.value);
          }}
        />
        <label>
          <input
            type="checkbox"
            checked={onlyLeads}
            onChange={(e) => {
              resetFilter();
              setOnlyLeads(e.target.checked);
            }}
          />{' '}
          Traffic leads only
        </label>
      </div>

      {error && (
        <p role="alert" style={{ color: 'var(--status-critical)' }}>
          {error}
        </p>
      )}

      <div id="ipdr-map" style={{ borderRadius: 12, overflow: 'hidden', border: '1px solid var(--border-subtle)' }}>
        <div
          className="flex items-center justify-between p-3"
          style={{
            background: 'var(--bg-elevated-solid)',
            color: 'var(--text-primary)',
            borderBottom: mapOpen ? '1px solid var(--border-subtle)' : undefined,
          }}
        >
          <strong>Destination map</strong>
          <button type="button" className="underline text-sm cursor-pointer" onClick={() => setMapOpen(!mapOpen)}>
            {mapOpen ? 'Collapse map' : 'Expand map'}
          </button>
        </div>
        {mapOpen && (
          <DestinationMap
            rows={rows}
            results={results}
            linked={linked}
            selected={mapIp}
            onSelect={selectIp}
            externalEnabled={Boolean(data?.external_enabled)}
            onCheckReputation={(ip) => void check(ip)}
            onViewRows={onViewRows}
          />
        )}
      </div>

      <p className="text-xs" style={{ color: 'var(--text-secondary)' }}>
        IP geolocation represents an approximate network infrastructure location and does not establish a person&apos;s
        precise physical location. Traffic leads flag session patterns independently of provider risk.{' '}
        {rows.length - located.length} visible IPs lack usable coordinates.
      </p>

      <div className="overflow-auto">
        <table className="w-full text-sm" style={{ borderCollapse: 'collapse', textAlign: 'left' }}>
          <thead style={{ background: 'var(--bg-elevated-solid)', color: 'var(--text-primary)' }}>
            <tr>
              {['IP address', 'Application', 'DNS (PTR)', 'Network', 'Location', 'Sessions', 'Risk', 'Reputation'].map(
                (label) => (
                  <th key={label} style={{ padding: 10, borderBottom: '1px solid var(--border-subtle)' }}>
                    {label}
                  </th>
                ),
              )}
            </tr>
          </thead>
          <tbody>
            {visibleRows.map((d, i) => {
              const isRowSelected = mapIp === d.ip;
              const networkLabel =
                [d.asn != null ? `AS${d.asn}` : null, d.organization].filter(Boolean).join(' · ') ||
                (d.address_type === 'documentation' ? 'Documentation IP' : 'Unknown');
              return (
                <tr
                  key={d.ip}
                  data-selected={isRowSelected ? 'true' : undefined}
                  style={{
                    background: isRowSelected
                      ? 'var(--accent-primary-soft)'
                      : i % 2
                        ? 'var(--bg-surface)'
                        : undefined,
                    borderBottom: '1px solid var(--border-subtle)',
                  }}
                >
                  <td style={{ padding: 10, fontFamily: 'monospace', whiteSpace: 'nowrap' }}>
                    <button
                      type="button"
                      className="underline cursor-pointer"
                      aria-pressed={isRowSelected}
                      onClick={() => {
                        setMapOpen(true);
                        selectIp(d.ip);
                        document.getElementById('ipdr-map')?.scrollIntoView?.({ block: 'center' });
                      }}
                    >
                      {d.ip}
                    </button>
                    {isRowSelected && (
                      <div className="text-xs font-sans" style={{ color: 'var(--accent-primary)' }}>
                        Selected on map
                      </div>
                    )}
                    {linked.has(d.ip) && (
                      <div className="text-xs font-sans" style={{ color: 'var(--status-warning)' }}>
                        Traffic lead
                      </div>
                    )}
                  </td>
                  <td style={{ padding: 10 }}>{d.application}</td>
                  <td style={{ padding: 10 }}>
                    {dns[d.ip] ||
                      (d.address_type === 'public' && data?.external_enabled ? (
                        <button type="button" className="underline cursor-pointer" onClick={() => void resolvePtr(d.ip)}>
                          Resolve PTR
                        </button>
                      ) : (
                        '—'
                      ))}
                  </td>
                  <td style={{ padding: 10 }}>{networkLabel}</td>
                  <td style={{ padding: 10 }}>{formatLocation(d.city, d.country)}</td>
                  <td style={{ padding: 10 }}>{d.sessions}</td>
                  <td style={{ padding: 10 }}>
                    <RiskBadge level={results[d.ip]?.risk.level || 'Unassessed'} />
                  </td>
                  <td style={{ padding: 10 }}>
                    {data?.external_enabled && d.address_type === 'public' ? (
                      <button
                        type="button"
                        disabled={!!loading}
                        onClick={() => void check(d.ip)}
                        className="tm-btn-champagne"
                        style={{
                          borderRadius: 7,
                          padding: '6px 10px',
                          cursor: 'pointer',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {loading === d.ip ? 'Checking…' : results[d.ip] ? 'View results' : 'Check providers'}
                      </button>
                    ) : (
                      '—'
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <PaginationBar page={page} pageSize={pageSize} totalItems={rows.length} onPageChange={setPage} />

      {selected && (
        <div
          id="ipdr-results"
          className="space-y-3"
          style={{ border: '1px solid var(--border-strong)', borderRadius: 12, padding: 16 }}
        >
          <div className="flex justify-between items-center">
            <strong>Reputation · {selected}</strong>
            <button type="button" className="underline cursor-pointer" onClick={() => setSelected('')}>
              Close results
            </button>
          </div>
          {loading === selected ? (
            <p>Contacting providers…</p>
          ) : (
            results[selected] && (
              <>
                <RiskBadge level={results[selected].risk.level} />
                <p className="text-sm">{results[selected].risk.reasons.join(' · ')}</p>
                <div className="grid gap-3 md:grid-cols-3">
                  {Object.entries(results[selected].providers).map(([name, details]) => (
                    <ProviderCard key={name} name={name} details={details} />
                  ))}
                </div>
              </>
            )
          )}
        </div>
      )}

      <p className="text-xs" style={{ color: 'var(--text-secondary)' }}>
        Risk is a screening estimate from available reputation data. Unassessed means no usable result. PTR reflects
        current reverse DNS. GeoLite2 data by{' '}
        <a href="https://www.maxmind.com" className="underline" target="_blank" rel="noreferrer">
          MaxMind
        </a>
        .
      </p>
    </section>
  );
}
