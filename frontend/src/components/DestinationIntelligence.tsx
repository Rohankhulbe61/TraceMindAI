import { useEffect, useState } from 'react';
import { geoNaturalEarth1, geoPath } from 'd3-geo';
import { feature } from 'topojson-client';
import world from 'world-atlas/countries-110m.json';
import type { Topology, GeometryCollection } from 'topojson-specification';
import { api } from '../api/client';

type Data = Awaited<ReturnType<typeof api.getIpdrDestinations>>;
const topology = world as unknown as Topology<{ countries: GeometryCollection }>;
const countries = feature(topology, topology.objects.countries);
const projection = geoNaturalEarth1().fitSize([960, 470], { type: 'Sphere' });
const path = geoPath(projection);

export function DestinationIntelligence({ investigationId }: { investigationId: string }) {
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState('');
  const [hide, setHide] = useState(true);
  const [mapOpen, setMapOpen] = useState(true);
  const [result, setResult] = useState('');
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
  return <section className="tm-surface rounded-lg p-4 space-y-3">
    <h2 className="font-semibold">Destination intelligence</h2>
    {error && <p role="alert">{error}</p>}
    <label><input type="checkbox" checked={hide} onChange={e => setHide(e.target.checked)} /> Hide recognized applications</label>
    <p className="text-sm">Top 100 destinations by session count. PTR results show current reverse DNS and may differ from the original domain. GeoLite2 data by <a href="https://www.maxmind.com" className="underline">MaxMind</a>.</p>
    <button type="button" className="underline" onClick={() => setMapOpen(!mapOpen)}>{mapOpen ? 'Close map' : 'Open map'}</button>
    {mapOpen && <div>
      <svg viewBox="0 0 960 470" role="img" aria-label="World map with approximate destination locations" style={{ width: '100%', background: '#152b39' }}>
        {countries.features.map((country, i) => <path key={i} d={path(country) || ''} fill="#526b70" stroke="#263e48" strokeWidth=".6" />)}
        {located.map(d => {
          const point = projection([d.longitude!, d.latitude!]);
          return point && <circle key={d.ip} cx={point[0]} cy={point[1]} r="4" fill="#ffad55" stroke="#fff"><title>{d.ip} · {d.city || d.country}</title></circle>;
        })}
      </svg>
      <p className="text-sm">{located.length} destinations located. Locations are approximate infrastructure locations. Reserved and private addresses have no public location.</p>
    </div>}
    <div className="overflow-auto"><table className="w-full text-sm"><thead><tr>
      <th>IP</th><th>Application</th><th>DNS (PTR)</th><th>Network</th><th>Location</th><th>Sessions</th><th>Reputation</th>
    </tr></thead><tbody>{rows.map(d => <tr key={d.ip}>
      <td>{d.ip}</td><td>{d.application}</td>
      <td>{dns[d.ip] || (d.address_type === 'public' && data?.external_enabled ?
        <button type="button" className="underline" onClick={async () => {
          try { const r = await api.getIpdrDns(investigationId, d.ip); setDns(prev => ({ ...prev, [d.ip]: r.hostname || r.source })); }
          catch { setDns(prev => ({ ...prev, [d.ip]: 'DNS unavailable' })); }
        }}>Resolve PTR</button> : '—')}</td>
      <td>{d.organization || (d.address_type === 'documentation' ? 'Documentation IP' : 'Unknown')}</td>
      <td>{[d.city, d.country].filter(Boolean).join(', ') || 'Unavailable'}</td><td>{d.sessions}</td>
      <td>{data?.external_enabled && d.address_type === 'public' && <button type="button" className="underline" onClick={async () => {
        try { setResult(JSON.stringify(await api.getIpdrReputation(investigationId, d.ip), null, 2)); }
        catch { setResult('Reputation lookup failed'); }
      }}>Check providers</button>}</td>
    </tr>)}</tbody></table></div>
    {result && <pre className="overflow-auto text-xs">{result}</pre>}
  </section>;
}
