import { SessionReplay, SessionRange } from './SessionReplay';
import { useState } from 'react';
import { api } from '../api/client';
import type { IpdrAnalysis, IpdrLead } from '../types/api';

type View = 'timeline' | 'consistency' | 'verification';
const mb = (value: number) => `${(value / 1048576).toFixed(1)} MB`;

export function IpdrAnalysisViews({ investigationId, analysis, view }: {
  investigationId: string; analysis: IpdrAnalysis; view: View;
}) {
  const [rows, setRows] = useState<Array<{ source_file: string; source_row: number; fields: Record<string, string> }>>([]);
  const [error, setError] = useState('');
  const showRows = async (numbers: number[]) => {
    setError('');
    try { setRows((await api.getIpdrRows(investigationId, numbers.slice(0, 50))).rows); }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not load source rows'); }
  };
  const sourceButton = (numbers: number[]) => <button type="button" className="underline cursor-pointer text-sm"
    onClick={() => void showRows(numbers)}>Rows {numbers.join(', ')}</button>;
  const leadCard = (lead: IpdrLead) => <article key={lead.id} className="tm-surface rounded-lg p-4 space-y-1 text-sm">
    <h3 className="font-semibold">#{lead.rank} {lead.title} · priority {lead.score}</h3>
    <p>{lead.what_happened}</p>
    <p><strong>Compared with:</strong> {lead.compared_with}</p>
    <p><strong>Why review:</strong> {lead.why_it_matters}</p>
    <p><strong>Possible innocent explanation:</strong> {lead.innocent_explanation}</p>
    <p><strong>IPDR limit:</strong> {lead.ipdr_limit}</p>
    <p><strong>Next record:</strong> {lead.next_record}</p>
    <p>{lead.ranking_reason}</p>
    {sourceButton(lead.source_rows)}{lead.source_row_count > lead.source_rows.length && <span> · {lead.source_row_count} source rows in total</span>}
    {view === 'consistency' && <SessionReplay investigationId={investigationId} numbers={lead.source_rows} />}
  </article>;

  const quality = analysis.quality;
  return <div className="space-y-5">
    {view === 'timeline' && <>
      <header><h1 className="text-xl font-semibold">ChronoTrace — IPDR Activity</h1>
        <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>All times use the source IST (+05:30) columns. This is a traffic summary, not a raw-session timeline.</p></header>
      <div className="tm-surface rounded-lg p-4 text-sm">{analysis.totals.sessions.toLocaleString()} sessions · {String(quality.date_start_ist ?? 'No start')} to {String(quality.date_end_ist ?? 'no end')} IST</div>
      <section className="tm-surface rounded-lg p-4"><h2 className="font-semibold mb-3">Activity by day</h2>
        <div className="overflow-x-auto"><table className="w-full text-sm text-left"><thead><tr><th className="p-2">Day (IST)</th><th className="p-2">Sessions</th><th className="p-2">Upload</th><th className="p-2">Download</th></tr></thead><tbody>
          {(analysis.overview.day ?? []).map(day => <tr key={day.value} className="border-t" style={{ borderColor: 'var(--border-subtle)' }}>
            <td className="p-2">{day.value}</td><td className="p-2">{day.sessions}</td><td className="p-2">{mb(day.uplink_bytes)}</td><td className="p-2">{mb(day.downlink_bytes)}</td></tr>)}
        </tbody></table></div></section>
      <section className="tm-surface rounded-lg p-4"><h2 className="font-semibold mb-3">Active hours (IST)</h2>
        <div className="flex flex-wrap gap-2">{(analysis.overview.hour ?? []).map(hour => <span key={hour.value} className="tm-elevated rounded px-2 py-1 text-sm">{hour.value}:00 · {hour.sessions} sessions · {mb(hour.uplink_bytes)} up</span>)}</div></section>
      <section><h2 className="font-semibold mb-3">Timed review leads</h2><div className="space-y-3">{analysis.leads.length ? analysis.leads.map(leadCard) : <p>Nothing stands out under the configured thresholds.</p>}</div></section>
    </>}
    {view === 'consistency' && <>
      <header><h1 className="text-xl font-semibold">EvidenceX — IPDR Data Checks</h1>
        <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>Quality and attribution checks from this IPDR file. No email or document rules are applied.</p></header>
      <section className="tm-surface rounded-lg p-4 space-y-2 text-sm"><h2 className="font-semibold">Row accounting</h2>
        <p>{String(quality.rows_read ?? 0)} read · {String(quality.rows_accepted ?? 0)} accepted · {String(quality.rows_rejected ?? 0)} rejected · {String(quality.duplicates ?? 0)} duplicates excluded · {analysis.totals.sessions} analyzed sessions</p>
        {Object.entries((quality.rejection_reasons as Record<string, number> | undefined) ?? {}).map(([reason, count]) => <p key={reason}>{count} rejected: {reason}</p>)}
        <p>Complete public tuple: {Math.round(Number(quality.public_tuple_coverage ?? 0) * 100)}% of analyzed sessions.</p></section>
      {Number(quality.rows_read) >= 2 &&
        <SessionRange key={investigationId} investigationId={investigationId} count={Number(quality.rows_read)} />}
      <section className="space-y-3"><h2 className="font-semibold">Ambiguous public tuple overlaps</h2>
        <p className="text-sm">{analysis.attribution_summary?.ambiguous_interval_events ?? 0} overlapping session starts. A public IP alone never identifies a number.</p>
        {(analysis.attribution_summary?.examples ?? []).map((example, index) => <article key={`${example.public_ip}-${example.public_port}-${index}`} className="tm-surface rounded-lg p-4 text-sm">
          <p className="font-medium">{example.public_ip}:{example.public_port}/{example.protocol} at {example.at_ist}</p>
          <p>Matching numbers: {example.subscribers.join(', ')} · attribution is ambiguous.</p>{sourceButton(example.source_rows)}
          <SessionReplay investigationId={investigationId} numbers={example.source_rows} /></article>)}
        {!analysis.attribution_summary?.ambiguous_interval_events && <p className="text-sm">No exact public tuple overlap was found.</p>}</section>
      <section className="space-y-3"><h2 className="font-semibold">Traffic patterns for review</h2>
        {analysis.leads.length ? analysis.leads.map(leadCard) : <p className="text-sm">Nothing stands out under the configured thresholds.</p>}</section>
      {!!analysis.gaps?.length && <section className="tm-surface rounded-lg p-4 space-y-2"><h2 className="font-semibold">Lead-specific gaps</h2>{analysis.gaps.map(gap => <p key={gap.lead_id} className="text-sm">{gap.reason} {gap.request}</p>)}</section>}
    </>}
    {view === 'verification' && <>
      <header><h1 className="text-xl font-semibold">ECVE — IPDR Review Leads</h1>
        <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>Review prompts based on computed traffic patterns. They do not establish identity, content, intent, or guilt.</p></header>
      <div className="tm-surface rounded-lg p-4 text-sm">{analysis.leads.length} ranked leads · {analysis.totals.sessions.toLocaleString()} analyzed sessions · source rows available below each lead</div>
      <div className="space-y-3">{analysis.leads.length ? analysis.leads.map(leadCard) : <p>Nothing stands out under the configured thresholds.</p>}</div>
    </>}
    {error && <p role="alert" className="text-sm" style={{ color: 'var(--status-critical)' }}>{error}</p>}
    {!!rows.length && <aside aria-label="IPDR source rows" className="tm-surface rounded-lg p-4"><h2 className="font-semibold mb-2">Source rows</h2>
      <div className="max-h-80 overflow-auto">{rows.map((row, index) => <details key={`${row.source_file}-${row.source_row}-${index}`} className="border-t py-2 text-sm" style={{ borderColor: 'var(--border-subtle)' }}>
        <summary className="cursor-pointer">{row.source_file} · row {row.source_row} · {row.fields.msisdn}</summary>
        <dl className="grid grid-cols-2 gap-1 mt-2 text-xs">{Object.entries(row.fields).map(([key, value]) => <div key={key}><dt className="font-medium">{key}</dt><dd>{value}</dd></div>)}</dl></details>)}</div></aside>}
  </div>;
}
