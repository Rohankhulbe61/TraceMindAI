import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  CartesianGrid,
} from 'recharts';
import { Clock, AlertTriangle, HelpCircle, Eye, ArrowUpDown, Check } from 'lucide-react';
import { api, ApiError } from '../api/client';
import { IpdrAnalysisViews } from '../components/IpdrAnalysisViews';
import { useWorkspace } from '../context/WorkspaceContext';
import { PaginationBar } from '../components/PaginationBar';
import { StatusBadge } from '../components/StatusBadge';
import type { TimelineResponse, IpdrAnalysis } from '../types/api';

export const ChronoTracePage: React.FC = () => {
  const { activeInvestigationId, openEvidenceViewer, notify } = useWorkspace();
  const [timeline, setTimeline] = useState<TimelineResponse | null>(null);
  const [ipdr, setIpdr] = useState<{ investigationId: string; analysis: IpdrAnalysis } | null>(null);
  const [loading, setLoading] = useState(false);

  const [searchQ, setSearchQ] = useState('');
  const [entityFilter, setEntityFilter] = useState('');
  const [transactionOnly, setTransactionOnly] = useState(false);
  const [sourceFilter, setSourceFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [dateFilter, setDateFilter] = useState('');
  const [ascending, setAscending] = useState(true);
  const [page, setPage] = useState(1);
  const pageSize = 10;

  const loadTimeline = useCallback(async () => {
    if (!activeInvestigationId) {
      setTimeline(null);
      setIpdr(null);
      return;
    }
    setLoading(true);
    try {
      try {
        setIpdr({ investigationId: activeInvestigationId, analysis: await api.getIpdr(activeInvestigationId) });
        return;
      } catch (err) {
        if (!(err instanceof ApiError) || err.status !== 404) throw err;
        setIpdr(null);
      }
      const data = await api.getTimeline(activeInvestigationId, {
        source_filename: sourceFilter || undefined,
        timestamp_status: statusFilter || undefined,
        entity: entityFilter.trim() || undefined,
        transaction_only: transactionOnly,
        q: searchQ.trim() || undefined,
      });
      setTimeline(data);
      setPage(1);
    } catch (err) {
      notify('error', `Failed to load timeline: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setLoading(false);
    }
  }, [activeInvestigationId, entityFilter, notify, searchQ, sourceFilter, statusFilter, transactionOnly]);

  useEffect(() => {
    void loadTimeline();
  }, [loadTimeline]);

  const uniqueSources = useMemo(() => {
    const s = new Set<string>();
    timeline?.events.forEach((e) => s.add(e.source_filename));
    return Array.from(s);
  }, [timeline]);

  const filteredEvents = useMemo(() => {
    if (!timeline) return [];
    let list = [...timeline.events];
    if (dateFilter) {
      list = list.filter((e) => (e.normalized_timestamp || e.original_timestamp || '').includes(dateFilter));
    }
    if (!ascending) {
      list.reverse();
    }
    return list;
  }, [timeline, dateFilter, ascending]);

  const chartData = useMemo(() => {
    const buckets: Record<string, { hour: string; valid: number; corrected: number; flagged: number }> = {};
    filteredEvents.forEach((e) => {
      const label = e.normalized_timestamp
        ? e.normalized_timestamp.slice(0, 16).replace('T', ' ')
        : 'Missing TS';
      if (!buckets[label]) {
        buckets[label] = { hour: label, valid: 0, corrected: 0, flagged: 0 };
      }
      if (e.timestamp_status === 'VALID') {
        buckets[label].valid += 1;
      } else if (e.timestamp_status === 'CORRECTED') {
        buckets[label].corrected += 1;
      } else {
        buckets[label].flagged += 1;
      }
    });
    return Object.values(buckets);
  }, [filteredEvents]);

  if (ipdr?.investigationId === activeInvestigationId) return <IpdrAnalysisViews investigationId={activeInvestigationId} analysis={ipdr.analysis} view="timeline" />;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">ChronoTrace — Incident Timeline Reconstruction</h1>
          <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
            Preserves original timestamps, normalizes to UTC, and flags chronological discrepancies without assuming tampering.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setAscending((v) => !v)}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium tm-btn-glass cursor-pointer"
        >
          <ArrowUpDown className="w-3.5 h-3.5" />
          Order: {ascending ? 'Earliest First' : 'Latest First'}
        </button>
      </div>

      {timeline && (
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-3.5">
          <div className="rounded-lg p-3.5 tm-surface">
            <div className="text-xs" style={{ color: 'var(--text-secondary)' }}>Total Events</div>
            <div className="text-xl font-bold mt-1 tabular-nums">{timeline.total_events}</div>
          </div>
          <div className="rounded-lg p-3.5 tm-surface">
            <div className="text-xs" style={{ color: 'var(--text-secondary)' }}>Valid Timestamps</div>
            <div className="text-xl font-bold mt-1 tabular-nums" style={{ color: 'var(--status-verified)' }}>
              {timeline.valid_count}
            </div>
          </div>
          <div className="rounded-lg p-3.5 tm-surface">
            <div className="text-xs">Corrected</div>
            <div className="text-xl font-bold mt-1 tabular-nums">{timeline.corrected_count ?? 0}</div>
          </div>
          <div className="rounded-lg p-3.5 tm-surface">
            <div className="text-xs" style={{ color: 'var(--text-secondary)' }}>Discrepancies Flagged</div>
            <div className="text-xl font-bold mt-1 tabular-nums" style={{ color: 'var(--status-warning)' }}>
              {timeline.discrepancy_count}
            </div>
          </div>
          <div className="rounded-lg p-3.5 tm-surface">
            <div className="text-xs" style={{ color: 'var(--text-secondary)' }}>Missing Timestamps</div>
            <div className="text-xl font-bold mt-1 tabular-nums" style={{ color: 'var(--text-secondary)' }}>
              {timeline.missing_timestamp_count}
            </div>
          </div>
        </div>
      )}

      {chartData.length > 0 && (
        <div className="rounded-lg p-4 tm-surface">
          <h2 className="text-sm font-semibold mb-3">Temporal Event Distribution (UTC Normalized)</h2>
          <div className="h-44 w-full">
            <ResponsiveContainer width="100%" height="100%" minWidth={0} minHeight={176}>
              <BarChart data={chartData}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--grid-line)" />
                <XAxis dataKey="hour" minTickGap={42} tickFormatter={(label: string) => label.length === 16 ? label.slice(5) : label} tick={{ fontSize: 10, fill: 'var(--text-secondary)' }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: 'var(--text-secondary)' }} />
                <Tooltip
                  cursor={{ fill: 'var(--chart-cursor)' }}
                  contentStyle={{
                    backgroundColor: 'var(--glass-standard-bg)',
                    backdropFilter: 'var(--glass-standard-blur)',
                    WebkitBackdropFilter: 'var(--glass-standard-blur)',
                    border: '1px solid var(--accent-primary-border)',
                    borderRadius: '10px',
                    color: 'var(--text-primary)',
                    boxShadow: 'var(--glass-standard-shadow)',
                    fontSize: '12px',
                  }}
                />
                <Bar dataKey="valid" name="Valid Events" stackId="a" fill="var(--status-verified)" radius={[0, 0, 0, 0]} />
                <Bar dataKey="corrected" name="Corrected" stackId="a" fill="var(--accent-primary)" />
                <Bar dataKey="flagged" name="Flagged / Missing" stackId="a" fill="var(--status-warning)" radius={[3, 3, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      )}

      <div className="rounded-lg p-3.5 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-2.5 sm:gap-3 tm-surface">
        <input
          type="text"
          value={searchQ}
          onChange={(e) => setSearchQ(e.target.value)}
          placeholder="Search event descriptions..."
          className="w-full px-3 py-2 text-sm rounded-md tm-input"
        />
        <input
          type="text"
          value={entityFilter}
          onChange={(e) => setEntityFilter(e.target.value)}
          placeholder="Filter by entity / ACC / TXN..."
          className="w-full px-3 py-2 text-sm rounded-md tm-input"
          aria-label="Filter by entity or identifier"
        />
        <input
          type="date"
          value={dateFilter}
          onChange={(e) => setDateFilter(e.target.value)}
          className="w-full px-3 py-2 text-sm rounded-md tm-input"
          aria-label="Filter by date"
        />
        <select
          value={sourceFilter}
          onChange={(e) => setSourceFilter(e.target.value)}
          className="w-full px-3 py-2 text-sm rounded-md tm-input"
          aria-label="Filter by evidence source"
        >
          <option value="">All Evidence Sources</option>
          {uniqueSources.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="w-full px-3 py-2 text-sm rounded-md tm-input"
          aria-label="Filter by timestamp status"
        >
          <option value="">All Timestamp Statuses</option>
          <option value="VALID">Valid</option>
          <option value="DISCREPANCY_FLAGGED">Discrepancy Flagged</option>
          <option value="CORRECTED">Corrected</option>
          <option value="MISSING_TIMESTAMP">Missing Timestamp</option>
        </select>
        <label className="inline-flex items-center gap-2 px-3 py-2 rounded-md tm-elevated text-xs font-medium cursor-pointer">
          <input
            type="checkbox"
            checked={transactionOnly}
            onChange={(e) => setTransactionOnly(e.target.checked)}
          />
          Transactions Only
        </label>
      </div>

      {/* Advanced ChronoTrace Insights: Sequence Completeness, Clusters & Timezone Comparison */}
      {timeline?.insights && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <div className="rounded-lg p-4 space-y-2 tm-surface">
            <div className="text-xs font-semibold">Sequence Completeness</div>
            <div className="text-lg font-bold tabular-nums">
              {Math.round(timeline.insights.sequence_completeness.completeness_ratio * 100)}% temporal completeness
            </div>
            <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
              Stage coverage:{' '}
              {Math.round(
                (timeline.insights.sequence_completeness.stage_coverage_ratio ??
                  timeline.insights.sequence_completeness.completeness_ratio) * 100
              )}
              % • Timestamp completeness:{' '}
              {Math.round(
                (timeline.insights.sequence_completeness.timestamp_completeness_ratio ??
                  (timeline.total_events > 0
                    ? (timeline.total_events - timeline.missing_timestamp_count) / timeline.total_events
                    : 0)) * 100
              )}
              % ({timeline.missing_timestamp_count} missing)
            </div>
            <div className="flex flex-wrap gap-1.5 text-[11px]">
              {timeline.insights.sequence_completeness.present_stages.map((s) => (
                <span key={s} className="inline-flex items-center gap-1 px-2 py-0.5 rounded" style={{ backgroundColor: 'var(--status-verified-bg)', color: 'var(--status-verified)', border: '1px solid var(--status-verified-border)' }}>
                  <Check className="w-3 h-3" /> {s}
                </span>
              ))}
              {timeline.insights.sequence_completeness.missing_stages.map((s) => (
                <span key={s} className="px-2 py-0.5 rounded" style={{ backgroundColor: 'var(--status-warning-bg)', color: 'var(--status-warning)' }}>
                  Missing: {s}
                </span>
              ))}
            </div>
          </div>

          <div className="rounded-lg p-4 space-y-2 tm-surface">
            <div className="text-xs font-semibold">Temporal Event Clusters ({timeline.insights.clusters.length})</div>
            <div className="space-y-1.5 max-h-28 overflow-y-auto text-[11px]">
              {timeline.insights.clusters.map((cl) => (
                <div key={cl.cluster_id} className="p-2 rounded tm-elevated flex justify-between gap-2">
                  <span><strong>{cl.cluster_id}</strong>: {cl.event_count} events ({cl.categories.join(', ')})</span>
                  <span style={{ color: 'var(--text-muted)' }}>{cl.sources.length} file(s)</span>
                </div>
              ))}
            </div>
          </div>

          <div className="rounded-lg p-4 space-y-2 tm-surface">
            <div className="text-xs font-semibold">Timezone Comparison (Original vs Normalized UTC)</div>
            <div className="space-y-1.5 max-h-28 overflow-y-auto text-[11px]">
              {timeline.insights.timezone_samples.map((tz, i) => (
                <div key={i} className="p-2 rounded tm-elevated">
                  <div><strong>{tz.timezone}</strong> ({tz.source_filename})</div>
                  <div className="font-mono" style={{ color: 'var(--text-secondary)' }}>
                    {tz.original_timestamp} → {tz.normalized_utc.slice(0, 19).replace('T', ' ')} UTC
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* Horizontally Navigable Chronological Sequence Strip (capped for smooth large-case rendering) */}
      {filteredEvents.length > 0 && (() => {
        const STRIP_LIMIT = 50;
        const stripEvents = filteredEvents.slice(0, STRIP_LIMIT);
        return (
        <div className="rounded-lg p-4 tm-surface space-y-2.5">
          <div className="flex items-center justify-between text-xs">
            <span className="font-semibold">
              Horizontal Event Sequence Strip
              {filteredEvents.length > STRIP_LIMIT && (
                <span className="ml-2 font-normal" style={{ color: 'var(--text-muted)' }}>
                  (showing {stripEvents.length} of {filteredEvents.length} events; full list paginated below)
                </span>
              )}
            </span>
            <span style={{ color: 'var(--text-muted)' }}>Swipe / scroll horizontally →</span>
          </div>
          <div className="flex items-stretch gap-3 overflow-x-auto pb-2 snap-x">
            {stripEvents.map((evt, idx) => (
              <button
                key={`strip-${evt.id}`}
                type="button"
                onClick={() => openEvidenceViewer(evt.evidence_id, evt.source_location, evt.record_id)}
                className="min-w-[210px] max-w-[230px] shrink-0 snap-start text-left p-3 rounded-lg tm-elevated space-y-1.5 cursor-pointer"
                style={{
                  borderColor:
                    evt.timestamp_status === 'DISCREPANCY_FLAGGED'
                      ? 'var(--status-warning-border)'
                      : 'var(--border-subtle)',
                }}
              >
                <div className="flex items-center justify-between gap-2 text-[10px] font-mono">
                  <span style={{ color: 'var(--text-muted)' }}>#{idx + 1}</span>
                  <StatusBadge value={evt.timestamp_status} />
                </div>
                <div className="text-xs font-mono font-semibold truncate">
                  {evt.normalized_timestamp ? evt.normalized_timestamp.slice(0, 19).replace('T', ' ') + ' UTC' : 'MISSING TIMESTAMP'}
                </div>
                <div className="text-[10px] font-mono">
                  Raw {evt.original_timestamp || 'unknown'} {evt.correction_s != null && `(${evt.correction_s > 0 ? '+' : ''}${evt.correction_s} s)`}
                </div>
                <div className="text-[11px] line-clamp-2" style={{ color: 'var(--text-secondary)' }}>
                  {evt.description}
                </div>
                <div className="text-[10px] truncate" style={{ color: 'var(--accent-secondary)' }}>
                  {evt.source_filename}
                </div>
              </button>
            ))}
          </div>
        </div>
        );
      })()}

      <div className="space-y-3">
        {loading && <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>Reconstructing timeline...</p>}
        {!loading &&
          filteredEvents.slice((page - 1) * pageSize, page * pageSize).map((evt) => (
            <div
              key={evt.id}
              role="button"
              tabIndex={0}
              onClick={() => openEvidenceViewer(evt.evidence_id, evt.source_location, evt.record_id)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  openEvidenceViewer(evt.evidence_id, evt.source_location, evt.record_id);
                }
              }}
              className="rounded-lg p-4 cursor-pointer tm-surface-interactive"
              style={{
                borderColor:
                  evt.timestamp_status === 'DISCREPANCY_FLAGGED'
                    ? 'var(--status-warning-border)'
                    : 'var(--border-subtle)',
                borderStyle: evt.timestamp_status === 'MISSING_TIMESTAMP' ? 'dashed' : 'solid',
              }}
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="space-y-1.5 flex-1 min-w-0 sm:min-w-[260px]">
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <span className="inline-flex items-center gap-1 font-mono font-semibold px-2 py-0.5 rounded tm-elevated">
                      <Clock className="w-3 h-3" style={{ color: 'var(--accent-secondary)' }} />
                      {evt.normalized_timestamp ? evt.normalized_timestamp.slice(0, 19).replace('T', ' ') + ' UTC' : 'MISSING'}
                    </span>
                    <span className="font-mono" style={{ color: 'var(--text-secondary)' }}>
                      Original {evt.original_timestamp || 'MISSING'} {evt.correction_s != null && `(${evt.correction_s > 0 ? '+' : ''}${evt.correction_s} s, ${evt.skew_finding_id})`}
                    </span>
                    <span style={{ color: 'var(--text-muted)' }}>TZ: {evt.timezone_info}</span>
                    <StatusBadge value={evt.timestamp_status} />
                    <StatusBadge value={evt.review_status} />
                  </div>

                  <p className="text-sm font-medium leading-snug">{evt.description}</p>

                  <div className="flex flex-wrap items-center gap-3 text-xs" style={{ color: 'var(--text-secondary)' }}>
                    <span>Source: <strong>{evt.source_filename}</strong> ({evt.source_location})</span>
                    <span>Category: {evt.event_category}</span>
                    <span>Extraction clarity: {(evt.confidence_indicator * 100).toFixed(0)}%</span>
                  </div>

                  {evt.discrepancy_note && (
                    <div
                      className="mt-2 p-2.5 rounded text-xs flex items-start gap-2"
                      style={{
                        backgroundColor: 'var(--status-warning-bg)',
                        border: '1px solid var(--status-warning-border)',
                        color: 'var(--text-primary)',
                      }}
                    >
                      <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" style={{ color: 'var(--status-warning)' }} />
                      <span>{evt.discrepancy_note}</span>
                    </div>
                  )}
                  {evt.timestamp_status === 'MISSING_TIMESTAMP' && (
                    <div className="mt-2 p-2.5 rounded tm-elevated text-xs flex items-start gap-2" style={{ color: 'var(--text-secondary)' }}>
                      <HelpCircle className="w-4 h-4 shrink-0 mt-0.5" />
                      <span>{evt.uncertainty_note}</span>
                    </div>
                  )}
                </div>

                <span className="inline-flex items-center gap-1 text-xs font-medium shrink-0" style={{ color: 'var(--accent-secondary)' }}>
                  <Eye className="w-3.5 h-3.5" />
                  Inspect Source
                </span>
              </div>
            </div>
          ))}

        {!loading && filteredEvents.length === 0 && (
          <div className="rounded-lg p-10 text-center text-sm tm-surface" style={{ color: 'var(--text-muted)' }}>
            No timeline events found for the active investigation/filters.
          </div>
        )}
      </div>

      <PaginationBar page={page} pageSize={pageSize} totalItems={filteredEvents.length} onPageChange={setPage} />
    </div>
  );
};
