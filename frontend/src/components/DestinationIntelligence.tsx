import { useEffect, useState } from 'react';
import { geoNaturalEarth1, geoPath } from 'd3-geo';
import { feature } from 'topojson-client';
import world from 'world-atlas/countries-110m.json';
import type { Topology, GeometryCollection } from 'topojson-specification';
import { api } from '../api/client';

type Data = Awaited<ReturnType<typeof api.getIpdrDestinations>>;
type Reputation = Awaited<ReturnType<typeof api.getIpdrReputation>>;
const topology = world as unknown as Topology<{ countries: GeometryCollection }>;
const countries = feature(topology, topology.objects.countries);
const projection = geoNaturalEarth1().fitSize([960, 470], { type: 'Sphere' });
const path = geoPath(projection);
const colors = {
  High: { background: '#4b2028', color: '#ffb4b9' },
  Medium: { background: '#47351a', color: '#ffd280' },
  Low: { background: '#163a30', color: '#8de2b5' },
  Unassessed: { background: '#303741', color: '#c5ceda' },
};

function RiskBadge({ level }: { level: keyof typeof colors }) {
  return <span style={{ ...colors[level], borderRadius: 20, padding: '4px 10px', fontWeight: 600, whiteSpace: 'nowrap' }}>{level}</span>;
}

function ProviderCard({ name, details }: { name: string; details: Record<string, unknown> }) {
  const titles: Record<string, string> = { virustotal: 'VirusTotal', abuseipdb: 'AbuseIPDB', ipinfo: 'IPinfo' };
  const stats = details.last_analysis_stats as Record<string, unknown> | null | undefined;
  return <div style={{ border: '1px solid var(--border-color, #46505b)', borderRadius: 10, padding: 12 }}>
    <strong>{titles[name] || name}</strong>
    {details.error ? <p style={{ color: '#ffb4b9' }}>{String(details.error)}</p> : <>
      {stats && <p className="text-sm">Malicious {String(stats.malicious ?? '—')} · Suspicious {String(stats.suspicious ?? '—')} · Harmless {String(stats.harmless ?? '—')} · Undetected {String(stats.undetected ?? '—')}</p>}
      {Object.entries(details).filter(([key, value]) => key !== 'last_analysis_stats' && value != null && typeof value !== 'object').map(([key, value]) =>
        <div key={key} className="text-sm mt-1"><span style={{ color: 'var(--text-secondary)' }}>{key.replace(/([A-Z])/g, ' $1').replace(/_/g, ' ')} · </span>{String(value)}</div>)}
    </>}
  </div>;
}

export function DestinationIntelligence({ investigationId }: { investigationId: string }) {
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState('');
  const [hide, setHide] = useState(true);
  const [mapOpen, setMapOpen] = useState(true);
  const [results, setResults] = useState<Record<string, Reputation>>({});
  const [selected, setSelected] = useState('');
  const [loading, setLoading] = useState('');
  const [dns, setDns] = useState<Record<string, string>>({});
  useEffect(() => {
    let active = true;
    api.getIpdrDestinations(investigationId).then(d => { if (active) setData(d); })
      .catch(() => { if (active) setError('Destination intelligence unavailable'); });
    return () => { active = false; };
  }, [investigationId]);
  const rows = (data?.destinations ?? []).filter(d =>
    !hide || !/^(whatsapp|facebook|instagram|youtube|google|netflix|spotify)$/i.test(d.application.trim()));
  const located = rows.filter(d => d.latitude != null && d.longitude != null);
  const check = async (ip: string) => {
    setSelected(ip); setError('');
    if (results[ip]) return;
    setLoading(ip);
    try {
      const value = await api.getIpdrReputation(investigationId, ip);
      setResults(prev => ({ ...prev, [ip]: value }));
    } catch { setError('Reputation lookup failed. Please retry.'); }
    finally { setLoading(''); }
  };
  return <section className="tm-surface rounded-lg p-4 space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div><h2 className="text-xl font-semibold">Destination intelligence</h2>
        <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>Top 100 destinations · {rows.length} visible · {located.length} mapped</p></div>
      <label className="text-sm"><input type="checkbox" checked={hide} onChange={e => setHide(e.target.checked)} /> Hide recognized applications</label>
    </div>
    {error && <p role="alert" style={{ color: '#ffb4b9' }}>{error}</p>}
    <div style={{ borderRadius: 12, overflow: 'hidden', border: '1px solid #385060' }}>
      <div className="flex items-center justify-between p-3" style={{ background: '#203746', color: '#fff' }}>
        <strong>Destination map</strong>
        <button type="button" className="underline text-sm" onClick={() => setMapOpen(!mapOpen)}>{mapOpen ? 'Collapse map' : 'Expand map'}</button>
      </div>
      {mapOpen && <div style={{ background: '#152b39', color: '#d6e7f0' }}>
        <svg viewBox="0 0 960 470" role="img" aria-label="World map with approximate destination locations" style={{ width: '100%', display: 'block' }}>
          {countries.features.map((country, i) => <path key={i} d={path(country) || ''} fill="#526b70" stroke="#263e48" strokeWidth=".6" />)}
          {located.map(d => {
            const point = projection([d.longitude!, d.latitude!]);
            const level = results[d.ip]?.risk.level;
            return point && <circle key={d.ip} cx={point[0]} cy={point[1]} r="5" fill={level === 'High' ? '#ff727f' : level === 'Medium' ? '#ffca62' : level === 'Low' ? '#62dca2' : '#ffad55'} stroke="#fff"><title>{d.ip} · {d.city || d.country}</title></circle>;
          })}
        </svg>
        <p className="text-xs p-3">{located.length} destinations located. Approximate infrastructure locations. Anycast and reserved IPs may lack usable coordinates.</p>
      </div>}
    </div>
    <div className="overflow-auto">
      <table className="w-full text-sm" style={{ borderCollapse: 'collapse', textAlign: 'left' }}>
        <thead style={{ background: '#293541', color: '#e6edf5' }}><tr>
          {['IP address', 'Application', 'DNS (PTR)', 'Network', 'Location', 'Sessions', 'Risk', 'Reputation'].map(label => <th key={label} style={{ padding: 10 }}>{label}</th>)}
        </tr></thead>
        <tbody>{rows.map((d, i) => <tr key={d.ip} style={{ background: i % 2 ? 'rgba(128,145,160,.09)' : undefined, borderBottom: '1px solid rgba(128,145,160,.25)' }}>
          <td style={{ padding: 10, fontFamily: 'monospace', whiteSpace: 'nowrap' }}>{d.ip}</td>
          <td style={{ padding: 10 }}>{d.application}</td>
          <td style={{ padding: 10 }}>{dns[d.ip] || (d.address_type === 'public' && data?.external_enabled ?
            <button type="button" className="underline" onClick={async () => {
              try { const r = await api.getIpdrDns(investigationId, d.ip); setDns(prev => ({ ...prev, [d.ip]: r.hostname || r.source })); }
              catch { setDns(prev => ({ ...prev, [d.ip]: 'DNS unavailable' })); }
            }}>Resolve PTR</button> : '—')}</td>
          <td style={{ padding: 10 }}>{d.organization || (d.address_type === 'documentation' ? 'Documentation IP' : 'Unknown')}</td>
          <td style={{ padding: 10 }}>{[d.city, d.country].filter(Boolean).join(', ') || 'Unavailable'}</td>
          <td style={{ padding: 10 }}>{d.sessions}</td>
          <td style={{ padding: 10 }}><RiskBadge level={results[d.ip]?.risk.level || 'Unassessed'} /></td>
          <td style={{ padding: 10 }}>{data?.external_enabled && d.address_type === 'public' ?
            <button type="button" disabled={!!loading} onClick={() => void check(d.ip)}
              style={{ background: '#285777', color: '#fff', borderRadius: 7, padding: '6px 10px', cursor: 'pointer', whiteSpace: 'nowrap' }}>
              {loading === d.ip ? 'Checking…' : results[d.ip] ? 'View results' : 'Check providers'}
            </button> : '—'}</td>
        </tr>)}</tbody>
      </table>
    </div>
    {selected && <div className="space-y-3" style={{ border: '1px solid #526575', borderRadius: 12, padding: 16 }}>
      <div className="flex justify-between items-center"><strong>Reputation · {selected}</strong>
        <button type="button" className="underline" onClick={() => setSelected('')}>Close results</button></div>
      {loading === selected ? <p>Contacting providers…</p> : results[selected] && <>
        <RiskBadge level={results[selected].risk.level} />
        <p className="text-sm">{results[selected].risk.reasons.join(' · ')}</p>
        <div className="grid gap-3 md:grid-cols-3">{Object.entries(results[selected].providers).map(([name, details]) =>
          <ProviderCard key={name} name={name} details={details} />)}</div>
      </>}
    </div>}
    <p className="text-xs" style={{ color: 'var(--text-secondary)' }}>Risk is a screening estimate from available reputation data. Unassessed means no usable result. PTR reflects current reverse DNS. GeoLite2 data by <a href="https://www.maxmind.com" className="underline">MaxMind</a>.</p>
  </section>;
}
