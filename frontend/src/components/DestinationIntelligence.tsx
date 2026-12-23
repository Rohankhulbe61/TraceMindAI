import { useEffect, useRef, useState } from 'react';
import * as maplibregl from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import { api } from '../api/client';

type Data = Awaited<ReturnType<typeof api.getIpdrDestinations>>;

export function DestinationIntelligence({ investigationId }: { investigationId: string }) {
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState('');
  const [hide, setHide] = useState(true);
  const [mapOpen, setMapOpen] = useState(false);
  const [result, setResult] = useState('');
  const container = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let active = true;
    api.getIpdrDestinations(investigationId).then(d => { if (active) setData(d); })
      .catch(() => { if (active) setError('Destination intelligence unavailable'); });
    return () => { active = false; };
  }, [investigationId]);
  const rows = (data?.destinations ?? []).filter(d =>
    !hide || !/^(whatsapp|facebook|instagram|youtube|google|netflix|spotify)$/i.test(d.application.trim()));
  useEffect(() => {
    if (!mapOpen || !data?.map_style || !container.current) return;
    const map = new maplibregl.Map({ container: container.current, style: data.map_style,
      center: [15, 20], zoom: 1 });
    map.addControl(new maplibregl.NavigationControl());
    for (const d of rows) {
      if (d.latitude == null || d.longitude == null) continue;
      const label = document.createElement('span');
      label.textContent = d.ip + ' · ' + (d.city || d.country || 'Approximate');
      new maplibregl.Marker().setLngLat([d.longitude, d.latitude])
        .setPopup(new maplibregl.Popup().setDOMContent(label)).addTo(map);
    }
    return () => { map.remove(); };
  }, [mapOpen, data, hide]); // rows derived from data and hide
  return <section className="tm-surface rounded-lg p-4 space-y-3">
    <h2 className="font-semibold">Destination intelligence</h2>
    {error && <p role="alert">{error}</p>}
    <label><input type="checkbox" checked={hide} onChange={e => setHide(e.target.checked)} /> Hide recognized applications</label>
    <p className="text-sm">Top 100 destinations by session count. Locations are approximate infrastructure locations. GeoLite2 data by <a href="https://www.maxmind.com" target="_blank" rel="noreferrer" className="underline">MaxMind</a>.</p>
    <div className="overflow-auto"><table className="w-full text-sm"><thead><tr>
      <th>IP</th><th>Application</th><th>Network</th><th>Location</th><th>Sessions</th><th>Reputation</th>
    </tr></thead><tbody>{rows.map(d => <tr key={d.ip}>
      <td>{d.ip}</td><td>{d.application}</td><td>{d.organization || 'Unknown'}</td>
      <td>{[d.city, d.country].filter(Boolean).join(', ') || 'Unknown'}</td><td>{d.sessions}</td>
      <td>{data?.external_enabled && <button type="button" className="underline" onClick={async () => {
        try { setResult(JSON.stringify(await api.getIpdrReputation(investigationId, d.ip), null, 2)); }
        catch { setResult('Reputation lookup failed'); }
      }}>Check providers</button>}</td>
    </tr>)}</tbody></table></div>
    {data?.map_style && <button type="button" onClick={() => setMapOpen(!mapOpen)} className="underline">
      {mapOpen ? 'Close map' : 'Open MapTiler map'}</button>}
    {mapOpen && <div ref={container} style={{ height: 340 }} />}
    {result && <pre className="overflow-auto text-xs">{result}</pre>}
  </section>;
}
