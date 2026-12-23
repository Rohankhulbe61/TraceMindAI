import { DestinationIntelligence } from './DestinationIntelligence';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Background, Controls, ReactFlow, type Edge, type Node } from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { api } from '../api/client';
import type { IpdrAnalysis, IpdrGraph, IpdrProfile } from '../types/api';

const mb = (n: number) => `${(n / 1048576).toFixed(1)} MB`;

export function IpdrIntelligencePanel({ investigationId, analysis }: { investigationId: string; analysis: IpdrAnalysis }) {
  const [prevInvestigationId, setPrevInvestigationId] = useState(investigationId);
  const [number, setNumber] = useState('');
  const [selected, setSelected] = useState<{ profile: IpdrProfile; graph: IpdrGraph } | null>(null);
  const [publicIp, setPublicIp] = useState('');
  const [port, setPort] = useState('');
  const [protocol, setProtocol] = useState('TCP');
  const [atIst, setAtIst] = useState('');
  const [attribution, setAttribution] = useState<Awaited<ReturnType<typeof api.getIpdrAttribution>> | null>(null);
  const [rows, setRows] = useState<Array<{ source_file: string; source_row: number; fields: Record<string, string> }>>([]);
  const [error, setError] = useState('');
  const activeInvRef = useRef(investigationId);

  useEffect(() => {
    activeInvRef.current = investigationId;
  }, [investigationId]);

  if (prevInvestigationId !== investigationId) {
    setPrevInvestigationId(investigationId);
    setSelected(null);
    setRows([]);
    setAttribution(null);
    setError('');
  }

  const loadSubscriber = async (msisdn: string) => {
    const requestInvId = investigationId;
    setError('');
    try {
      const result = await api.getIpdrSubscriber(requestInvId, msisdn.trim());
      if (activeInvRef.current === requestInvId) setSelected(result);
    } catch (e) {
      if (activeInvRef.current === requestInvId) {
        setSelected(null);
        setError(e instanceof Error ? e.message : 'Subscriber lookup failed');
      }
    }
  };
  const loadRows = async (numbers: number[]) => {
    const requestInvId = investigationId;
    setError('');
    try {
      const result = await api.getIpdrRows(requestInvId, numbers.slice(0, 50));
      if (activeInvRef.current === requestInvId) setRows(result.rows);
    } catch (e) {
      if (activeInvRef.current === requestInvId) {
        setError(e instanceof Error ? e.message : 'Source row lookup failed');
      }
    }
  };
  const runAttribution = async (event: React.FormEvent) => {
    event.preventDefault();
    const requestInvId = investigationId;
    setError('');
    try {
      const result = await api.getIpdrAttribution(requestInvId, publicIp.trim(), Number(port), protocol.trim(), atIst.trim());
      if (activeInvRef.current !== requestInvId) return;
      setAttribution(result);
      if (result.matches.length) await loadRows(result.matches.map(m => m.source_row));
    } catch (e) {
      if (activeInvRef.current === requestInvId) {
        setAttribution(null);
        setError(e instanceof Error ? e.message : 'Attribution lookup failed');
      }
    }
  };
  const graph = useMemo(() => {
    const nodes: Node[] = [];
    const edges: Edge[] = [];
    if (!selected) return { nodes, edges };
    nodes.push({ id: 'subscriber', position: { x: 0, y: 230 }, data: { label: selected.profile.msisdn },
      style: { background: 'var(--graph-node-hub-bg)', color: 'var(--text-primary)', border: '1px solid var(--accent-primary)', borderRadius: 8 } });
    const grouped: Record<string, number> = { destination: 0, cell: 0, handset: 0 };
    const columnCount = (kind: string) => Math.ceil(selected.graph.edges.filter(item => item.kind === kind).length / 6);
    const baseColumn: Record<string, number> = {
      destination: 1,
      cell: 1 + columnCount('destination'),
      handset: 1 + columnCount('destination') + columnCount('cell'),
    };
    for (const item of selected.graph.edges) {
      const index = grouped[item.kind]++;
      const column = (baseColumn[item.kind] ?? 1) + Math.floor(index / 6);
      const id = `${item.kind}:${item.value}`;
      nodes.push({ id, position: { x: column * 230, y: (index % 6) * 90 }, data: { label: `${item.kind}: ${item.value}` },
        style: { background: 'var(--graph-node-bg)', color: 'var(--text-primary)', border: '1px solid var(--graph-node-border)', borderRadius: 8 } });
      edges.push({ id: `subscriber-${id}`, source: 'subscriber', target: id,
        label: `${item.sessions} sessions · ${mb(item.uplink_bytes + item.downlink_bytes)}`,
        data: { source_rows: item.source_rows },
        style: { stroke: 'var(--accent-primary)' } });
    }
    return { nodes, edges };
  }, [selected]);

  const quality = analysis.quality;
  return <div className="space-y-5">
    <div><h1 className="text-xl font-semibold">IPDR traffic analysis</h1>
      <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>
        {analysis.totals.sessions.toLocaleString()} sessions across {analysis.totals.subscribers.toLocaleString()} numbers · {mb(analysis.totals.uplink_bytes)} uploaded · {mb(analysis.totals.downlink_bytes)} downloaded
      </p></div>
    <div className="tm-surface rounded-lg p-4 text-sm">
      <strong>Data quality</strong> · {String(quality.rows_read ?? 0)} rows read · {String(quality.rows_rejected ?? 0)} rejected · {String(quality.duplicates ?? 0)} duplicates excluded
      <p className="mt-1">{String(quality.date_start_ist ?? 'No valid start')} to {String(quality.date_end_ist ?? 'no valid end')} (IST +05:30)</p>
      {analysis.source_files.map(file => <button key={file.id} type="button" className="mt-2 mr-3 underline text-sm cursor-pointer" onClick={async () => {
        try { const blob = await api.downloadIpdrSource(investigationId, file.id); const url = URL.createObjectURL(blob);
          const anchor = document.createElement('a'); anchor.href = url; anchor.download = file.filename; anchor.click(); URL.revokeObjectURL(url); }
        catch (e) { setError(e instanceof Error ? e.message : 'Download failed'); }
      }}>Download source CSV: {file.filename}</button>)}
    </div>
    <DestinationIntelligence key={investigationId} investigationId={investigationId} leads={analysis.leads} onViewRows={loadRows} />
    {error && <p role="alert" className="text-sm" style={{ color: 'var(--status-critical)' }}>{error}</p>}
    <section className="tm-surface rounded-lg p-4">
      <h2 className="font-semibold mb-3">Ranked leads ({analysis.leads.length})</h2>
      {analysis.leads.length === 0 ? <p>Nothing stands out under the configured thresholds.</p> :
        <div className="overflow-x-auto"><table className="w-full text-sm text-left"><thead><tr><th className="p-2">Rank</th><th className="p-2">Lead</th><th className="p-2">What happened</th><th className="p-2">Compared with</th><th className="p-2">Source</th></tr></thead>
          <tbody>{analysis.leads.map(lead => <tr key={lead.id} id={`ipdr-lead-${lead.id}`} tabIndex={-1} className="border-t scroll-mt-24" style={{ borderColor: 'var(--border-subtle)' }}>
            <td className="p-2 align-top">#{lead.rank}<br />{lead.score}</td><td className="p-2 align-top font-medium">{lead.title}</td>
            <td className="p-2 align-top">{lead.what_happened}<details><summary className="cursor-pointer">Why review and limits</summary><p>{lead.why_it_matters}</p><p>Innocent explanation: {lead.innocent_explanation}</p><p>{lead.ipdr_limit}</p><p>Next record: {lead.next_record}</p><p>{lead.ranking_reason}</p></details></td>
            <td className="p-2 align-top">{lead.compared_with}</td>
            <td className="p-2 align-top"><button type="button" className="underline cursor-pointer" onClick={() => void loadRows(lead.source_rows)}>
              Rows {lead.source_rows.join(', ')}{lead.source_row_count > lead.source_rows.length ? ` of ${lead.source_row_count}` : ''}</button></td>
          </tr>)}</tbody></table></div>}
    </section>
    <section className="tm-surface rounded-lg p-4 space-y-3">
      <h2 className="font-semibold">Subscriber profile and graph</h2>
      <form onSubmit={e => { e.preventDefault(); void loadSubscriber(number); }} className="flex gap-2">
        <input className="tm-input rounded p-2 text-sm" aria-label="MSISDN" placeholder="Search MSISDN" value={number} onChange={e => setNumber(e.target.value)} />
        <button type="submit" className="rounded px-3 py-2 text-sm cursor-pointer" style={{ background: 'var(--accent-primary)', color: 'var(--accent-primary-contrast)' }}>Search</button>
      </form>
      {selected && <><p className="text-sm">{selected.profile.sessions} sessions · usual session {selected.profile.median_session_duration_sec} sec, {mb(selected.profile.median_session_upload_bytes)} up and {mb(selected.profile.median_session_downlink_bytes)} down · median daily upload {mb(selected.profile.median_daily_upload_bytes)} · active hours {selected.profile.active_hours.join(', ')} IST</p>
        <p className="text-sm">{selected.profile.distinct_destinations} destinations · {selected.profile.distinct_cells} cells · {selected.profile.distinct_handsets} handsets</p>
        <p className="text-sm">Showing {selected.graph.shown} of {selected.graph.total} destination, cell, and handset links. Select an edge for source rows.</p>
        <div style={{ height: 500 }}><ReactFlow nodes={graph.nodes} edges={graph.edges} fitView nodesDraggable={false}
          onEdgeClick={(_, edge) => void loadRows((edge.data?.source_rows as number[] | undefined) ?? [])}>
          <Background /><Controls /></ReactFlow></div>
        <div className="overflow-x-auto"><table className="w-full text-sm"><thead><tr><th>Link</th><th>Sessions</th><th>Bytes</th><th>First seen IST</th><th>Last seen IST</th></tr></thead>
          <tbody>{selected.graph.edges.map(item => <tr key={`${item.kind}:${item.value}`} className="border-t" style={{ borderColor: 'var(--border-subtle)' }}>
            <td>{item.kind}: {item.value}</td><td>{item.sessions}</td><td>{mb(item.uplink_bytes + item.downlink_bytes)}</td><td>{item.first_seen_ist}</td><td>{item.last_seen_ist}</td>
          </tr>)}</tbody></table></div></>}
    </section>
    <section className="tm-surface rounded-lg p-4 space-y-3"><h2 className="font-semibold">Public address attribution</h2>
      <p className="text-sm">All four fields are required. Matching requires the time to fall within a recorded session; shared mappings remain ambiguous.</p>
      <form onSubmit={runAttribution} className="flex flex-wrap gap-2">
        <input required className="tm-input rounded p-2 text-sm" aria-label="Public IP" placeholder="Public IP" value={publicIp} onChange={e => setPublicIp(e.target.value)} />
        <input required type="number" min="0" max="65535" className="tm-input rounded p-2 text-sm" aria-label="Public port" placeholder="Source port" value={port} onChange={e => setPort(e.target.value)} />
        <input required className="tm-input rounded p-2 text-sm" aria-label="Protocol" placeholder="Protocol" value={protocol} onChange={e => setProtocol(e.target.value)} />
        <input required className="tm-input rounded p-2 text-sm" aria-label="Time IST" placeholder="YYYY-MM-DD HH:MM:SS IST" value={atIst} onChange={e => setAtIst(e.target.value)} />
        <button type="submit" className="rounded px-3 py-2 text-sm cursor-pointer" style={{ background: 'var(--accent-primary)', color: 'var(--accent-primary-contrast)' }}>Look up</button>
      </form>
      {attribution && <p role="status">{attribution.status}: {attribution.subscribers.join(', ') || 'no subscriber'}{attribution.ambiguous ? ' — more than one subscriber matches' : ''}</p>}
    </section>
    {rows.length > 0 && <aside className="tm-surface rounded-lg p-4" aria-label="Source rows"><h2 className="font-semibold mb-2">Source rows</h2>
      <div className="max-h-80 overflow-auto text-xs">{rows.map((row, index) => <details key={`${row.source_file}:${row.source_row}:${index}`} className="border-b py-1" style={{ borderColor: 'var(--border-subtle)' }}>
        <summary className="cursor-pointer">{row.source_file} · row {row.source_row} · {row.fields.msisdn} · {row.fields.start_time_ist}</summary>
        <dl className="grid grid-cols-2 gap-1 p-2">{Object.entries(row.fields).map(([key, value]) => <React.Fragment key={key}><dt className="font-medium">{key}</dt><dd>{value}</dd></React.Fragment>)}</dl>
      </details>)}</div></aside>}
    <p className="text-xs" style={{ color: 'var(--text-muted)' }}>{analysis.method}</p>
  </div>;
}
