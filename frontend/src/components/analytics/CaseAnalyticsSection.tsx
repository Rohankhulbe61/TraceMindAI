import React, { useMemo, useState } from 'react';
import {
  BarChart,
  Bar,
  PieChart,
  Pie,
  Cell,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  CartesianGrid,
} from 'recharts';
import { ArrowUpDown, BarChart3, PieChart as PieIcon, CheckSquare, FolderOpen, FileText } from 'lucide-react';
import type { DashboardMetrics } from '../../types/api';
import { StatusBadge } from '../StatusBadge';

/* Coordinated Forensic Data-Visualisation Palette (No Gradients, No Neon) */
export const CHART_PALETTE = {
  evidenceFiles: '#D4A373',
  timelineEvents: '#A7B2C0',
  inconsistencies: '#D65B5B',
  correlatedFindings: '#D4A373',
  investigativeHypotheses: '#A99BB5',
  observedFacts: '#A7B2C0',
  pending: '#D9A441',
  accepted: '#36B37E',
  inconclusive: '#929292',
  rejected: '#D65B5B',
} as const;

const THEME_CHART_PALETTE = {
  evidenceFiles: 'var(--chart-champagne)',
  timelineEvents: 'var(--chart-slate)',
  inconsistencies: 'var(--chart-critical)',
  correlatedFindings: 'var(--chart-champagne)',
  investigativeHypotheses: 'var(--chart-hypotheses)',
  observedFacts: 'var(--chart-slate)',
  pending: 'var(--chart-warning)',
  accepted: 'var(--chart-verified)',
  inconclusive: 'var(--chart-graphite)',
  rejected: 'var(--chart-critical)',
} as const;

const FINDING_COLOR_BY_NAME: Record<string, string> = {
  'Observed Facts': THEME_CHART_PALETTE.observedFacts,
  Correlated: THEME_CHART_PALETTE.correlatedFindings,
  'Correlated Findings': THEME_CHART_PALETTE.correlatedFindings,
  Hypotheses: THEME_CHART_PALETTE.investigativeHypotheses,
  'Investigative Hypotheses': THEME_CHART_PALETTE.investigativeHypotheses,
  Inconsistencies: THEME_CHART_PALETTE.inconsistencies,
};

const REVIEW_COLOR_BY_NAME: Record<string, string> = {
  Pending: THEME_CHART_PALETTE.pending,
  Accepted: THEME_CHART_PALETTE.accepted,
  Inconclusive: THEME_CHART_PALETTE.inconclusive,
  Rejected: THEME_CHART_PALETTE.rejected,
};

interface TooltipPayloadItem {
  name?: string;
  value?: number;
  color?: string;
  payload?: { name?: string; title?: string; value?: number; fill?: string };
}

interface ForensicTooltipProps {
  active?: boolean;
  payload?: TooltipPayloadItem[];
  label?: string;
  totalForPct?: number;
}

const ForensicChartTooltip: React.FC<ForensicTooltipProps> = ({
  active,
  payload,
  label,
  totalForPct,
}) => {
  if (!active || !payload || payload.length === 0) return null;
  const headerLabel = label || payload[0]?.payload?.title || payload[0]?.name || '';

  return (
    <div
      className="rounded-xl px-3 py-2.5 text-xs space-y-1.5 min-w-[155px]"
      style={{
        backgroundColor: 'var(--bg-popover)',
        backdropFilter: 'blur(26px) saturate(115%)',
        WebkitBackdropFilter: 'blur(26px) saturate(115%)',
        border: '1px solid var(--accent-primary-border)',
        boxShadow: 'var(--glass-tooltip-shadow)',
        color: 'var(--text-primary)',
      }}
    >
      {headerLabel && (
        <div className="font-semibold text-[11px] pb-1 border-b" style={{ borderColor: 'var(--divider-subtle)', color: 'var(--text-primary)' }}>
          {headerLabel}
        </div>
      )}
      <div className="space-y-1">
        {payload.map((entry, idx) => {
          const val = typeof entry.value === 'number' ? entry.value : 0;
          const swatch = entry.color || entry.payload?.fill || 'var(--accent-primary)';
          const pct = totalForPct && totalForPct > 0 ? Math.round((val / totalForPct) * 100) : null;
          return (
            <div key={`${entry.name || idx}`} className="flex items-center justify-between gap-4">
              <span className="inline-flex items-center gap-1.5" style={{ color: 'var(--text-secondary)' }}>
                <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: swatch }} />
                <span>{entry.name || entry.payload?.name}</span>
              </span>
              <span className="font-mono font-semibold tabular-nums" style={{ color: 'var(--text-primary)' }}>
                {val.toLocaleString()}{pct !== null ? ` (${pct}%)` : ''}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
};

interface CaseAnalyticsSectionProps {
  metrics: DashboardMetrics;
  onSelectInvestigation: (investigationId: string) => void;
  onOpenEvidence: (evidenceId: string) => void;
}

type InvSortKey = 'id' | 'title' | 'evidence_count' | 'pending_review_count' | 'updated_at';
type EvSortKey = 'original_filename' | 'file_format' | 'uploaded_at';

export const CaseAnalyticsSection: React.FC<CaseAnalyticsSectionProps> = ({
  metrics,
  onSelectInvestigation,
  onOpenEvidence,
}) => {
  const [invSort, setInvSort] = useState<{ key: InvSortKey; dir: 'asc' | 'desc' }>({
    key: 'updated_at',
    dir: 'desc',
  });
  const [evSort, setEvSort] = useState<{ key: EvSortKey; dir: 'asc' | 'desc' }>({
    key: 'uploaded_at',
    dir: 'desc',
  });
  const [activePieIdx, setActivePieIdx] = useState<number | null>(null);
  const [activeReviewIdx, setActiveReviewIdx] = useState<number | null>(null);

  const totalFindings = useMemo(
    () => metrics.finding_distribution.reduce((acc, item) => acc + (Number(item.value) || 0), 0),
    [metrics.finding_distribution]
  );

  const normalizedReviewBreakdown = useMemo(() => {
    const order = ['Pending', 'Accepted', 'Inconclusive', 'Rejected'];
    const map = new Map(metrics.review_status_breakdown.map((r) => [r.name, Number(r.value) || 0]));
    return order.map((name) => ({ name, value: map.get(name) ?? 0 }));
  }, [metrics.review_status_breakdown]);

  const sortedInvestigations = useMemo(() => {
    const items = [...metrics.recent_investigations];
    items.sort((a, b) => {
      const av = a[invSort.key];
      const bv = b[invSort.key];
      let cmp = 0;
      if (typeof av === 'number' && typeof bv === 'number') cmp = av - bv;
      else cmp = String(av || '').localeCompare(String(bv || ''));
      return invSort.dir === 'asc' ? cmp : -cmp;
    });
    return items;
  }, [metrics.recent_investigations, invSort]);

  const sortedEvidence = useMemo(() => {
    const items = [...metrics.recent_evidence];
    items.sort((a, b) => {
      const cmp = String(a[evSort.key] || '').localeCompare(String(b[evSort.key] || ''));
      return evSort.dir === 'asc' ? cmp : -cmp;
    });
    return items;
  }, [metrics.recent_evidence, evSort]);

  const toggleInvSort = (key: InvSortKey) => {
    setInvSort((prev) =>
      prev.key === key ? { key, dir: prev.dir === 'asc' ? 'desc' : 'asc' } : { key, dir: 'desc' }
    );
  };

  const toggleEvSort = (key: EvSortKey) => {
    setEvSort((prev) =>
      prev.key === key ? { key, dir: prev.dir === 'asc' ? 'desc' : 'asc' } : { key, dir: 'desc' }
    );
  };

  return (
    <div className="space-y-4 mt-4">
      {/* Row 1: Three Coordinated Glassmorphic Analytics Charts */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* Chart 1: Evidence Processing & Case Activity */}
        <section className="lg:col-span-6 rounded-2xl p-5 glass-surface flex flex-col justify-between">
          <div className="flex items-start justify-between gap-2 mb-3">
            <div>
              <h3 className="text-sm font-semibold flex items-center gap-2" style={{ color: 'var(--text-primary)' }}>
                <BarChart3 className="w-4 h-4 shrink-0" style={{ color: 'var(--accent-primary)' }} />
                Evidence Processing & Case Activity
              </h3>
              <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
                Files, ChronoTrace timeline events, and EvidenceX flags across cases.
              </p>
            </div>
          </div>

          <div className="h-56 w-full">
            <ResponsiveContainer width="100%" height="100%" minWidth={0} minHeight={210}>
              <BarChart
                data={metrics.activity_timeline}
                margin={{ top: 8, right: 10, left: -16, bottom: 2 }}
                barGap={5}
                barCategoryGap="24%"
              >
                <CartesianGrid vertical={false} stroke="var(--chart-grid-line)" />
                <XAxis
                  dataKey="name"
                  tick={{ fontSize: 11, fill: 'var(--text-secondary)' }}
                  tickLine={false}
                  axisLine={{ stroke: 'var(--chart-axis-line)' }}
                />
                <YAxis
                  tick={{ fontSize: 11, fill: 'var(--text-secondary)' }}
                  tickLine={false}
                  axisLine={false}
                  allowDecimals={false}
                />
                <Tooltip
                  cursor={{ fill: 'var(--chart-cursor)' }}
                  content={<ForensicChartTooltip />}
                />
                <Bar
                  dataKey="evidence_files"
                  name="Evidence Files"
                  fill={THEME_CHART_PALETTE.evidenceFiles}
                  stroke="var(--chart-bar-stroke)"
                  strokeWidth={0.75}
                  radius={[4, 4, 0, 0]}
                  maxBarSize={24}
                  activeBar={{ stroke: 'var(--text-primary)', strokeWidth: 1 }}
                  animationDuration={220}
                />
                <Bar
                  dataKey="timeline_events"
                  name="Timeline Events"
                  fill={THEME_CHART_PALETTE.timelineEvents}
                  stroke="var(--chart-bar-stroke)"
                  strokeWidth={0.75}
                  radius={[4, 4, 0, 0]}
                  maxBarSize={24}
                  activeBar={{ stroke: 'var(--text-primary)', strokeWidth: 1 }}
                  animationDuration={220}
                />
                <Bar
                  dataKey="inconsistencies"
                  name="Inconsistencies"
                  fill={THEME_CHART_PALETTE.inconsistencies}
                  stroke="var(--chart-bar-stroke)"
                  strokeWidth={0.75}
                  radius={[4, 4, 0, 0]}
                  maxBarSize={24}
                  activeBar={{ stroke: 'var(--text-primary)', strokeWidth: 1 }}
                  animationDuration={220}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>

          <div className="pt-3 mt-1 border-t flex flex-wrap items-center gap-x-5 gap-y-1.5 text-[11px]" style={{ borderColor: 'var(--divider-subtle)', color: 'var(--text-secondary)' }}>
            <span className="inline-flex items-center gap-1.5">
              <span className="w-2.5 h-2.5 rounded-xs" style={{ backgroundColor: THEME_CHART_PALETTE.evidenceFiles }} />
              Evidence Files
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="w-2.5 h-2.5 rounded-xs" style={{ backgroundColor: THEME_CHART_PALETTE.timelineEvents }} />
              Timeline Events
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="w-2.5 h-2.5 rounded-xs" style={{ backgroundColor: THEME_CHART_PALETTE.inconsistencies }} />
              Inconsistencies
            </span>
          </div>
        </section>

        {/* Chart 2: Finding Distribution Donut */}
        <section className="lg:col-span-3 rounded-2xl p-5 glass-surface flex flex-col justify-between">
          <div>
            <h3 className="text-sm font-semibold flex items-center gap-2" style={{ color: 'var(--text-primary)' }}>
              <PieIcon className="w-4 h-4 shrink-0" style={{ color: 'var(--accent-primary)' }} />
              Finding Distribution
            </h3>
            <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
              ECVE tiers & EvidenceX flags.
            </p>
          </div>

          <div className="h-44 w-full relative my-1">
            <ResponsiveContainer width="100%" height="100%" minWidth={0} minHeight={176}>
              <PieChart>
                <Pie
                  data={metrics.finding_distribution}
                  dataKey="value"
                  nameKey="name"
                  cx="50%"
                  cy="50%"
                  innerRadius={48}
                  outerRadius={70}
                  paddingAngle={3}
                  stroke="var(--chart-donut-stroke)"
                  strokeWidth={2}
                  onMouseEnter={(_, idx) => setActivePieIdx(idx)}
                  onMouseLeave={() => setActivePieIdx(null)}
                  animationDuration={220}
                >
                  {metrics.finding_distribution.map((entry, idx) => (
                    <Cell
                      key={entry.name}
                      fill={FINDING_COLOR_BY_NAME[entry.name] || THEME_CHART_PALETTE.observedFacts}
                      opacity={activePieIdx === null || activePieIdx === idx ? 1 : 0.45}
                    />
                  ))}
                </Pie>
                <Tooltip content={<ForensicChartTooltip totalForPct={totalFindings} />} />
              </PieChart>
            </ResponsiveContainer>

            {/* Clean Central Total Readout */}
            <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center text-center">
              <span className="text-lg font-semibold tabular-nums leading-none" style={{ color: 'var(--text-primary)' }}>
                {totalFindings.toLocaleString()}
              </span>
              <span className="text-[10px] uppercase tracking-wider mt-1" style={{ color: 'var(--text-secondary)' }}>
                Total
              </span>
            </div>
          </div>

          <div className="pt-2.5 border-t grid grid-cols-2 gap-x-3 gap-y-1.5 text-[11px]" style={{ borderColor: 'var(--divider-subtle)', color: 'var(--text-secondary)' }}>
            {metrics.finding_distribution.map((entry) => (
              <div key={entry.name} className="flex items-center justify-between gap-1.5 min-w-0">
                <span className="inline-flex items-center gap-1.5 truncate">
                  <span
                    className="w-2 h-2 rounded-full shrink-0"
                    style={{ backgroundColor: FINDING_COLOR_BY_NAME[entry.name] || THEME_CHART_PALETTE.observedFacts }}
                  />
                  <span className="truncate">{entry.name}</span>
                </span>
                <span className="font-mono tabular-nums shrink-0" style={{ color: 'var(--text-primary)' }}>
                  {entry.value}
                </span>
              </div>
            ))}
          </div>
        </section>

        {/* Chart 3: Review Status Horizontal Bar */}
        <section className="lg:col-span-3 rounded-2xl p-5 glass-surface flex flex-col justify-between">
          <div>
            <h3 className="text-sm font-semibold flex items-center gap-2" style={{ color: 'var(--text-primary)' }}>
              <CheckSquare className="w-4 h-4 shrink-0" style={{ color: 'var(--accent-primary)' }} />
              Review Status
            </h3>
            <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
              Human verification progress.
            </p>
          </div>

          <div className="h-44 w-full my-1">
            <ResponsiveContainer width="100%" height="100%" minWidth={0} minHeight={176}>
              <BarChart
                data={normalizedReviewBreakdown}
                layout="vertical"
                margin={{ top: 4, right: 16, left: 4, bottom: 4 }}
              >
                <CartesianGrid horizontal={false} stroke="var(--chart-grid-line)" />
                <XAxis
                  type="number"
                  allowDecimals={false}
                  tick={{ fontSize: 10.5, fill: 'var(--text-secondary)' }}
                  tickLine={false}
                  axisLine={{ stroke: 'var(--chart-axis-line)' }}
                />
                <YAxis
                  type="category"
                  dataKey="name"
                  width={84}
                  tick={{ fontSize: 11, fill: 'var(--text-primary)' }}
                  tickLine={false}
                  axisLine={false}
                />
                <Tooltip
                  cursor={{ fill: 'var(--chart-bar-track)' }}
                  content={<ForensicChartTooltip />}
                />
                <Bar
                  dataKey="value"
                  name="Findings"
                  radius={[0, 5, 5, 0]}
                  barSize={16}
                  background={{ fill: 'var(--chart-bar-track)', radius: 5 }}
                  onMouseEnter={(_, idx) => setActiveReviewIdx(idx)}
                  onMouseLeave={() => setActiveReviewIdx(null)}
                  animationDuration={220}
                >
                  {normalizedReviewBreakdown.map((entry, idx) => (
                    <Cell
                      key={entry.name}
                      fill={REVIEW_COLOR_BY_NAME[entry.name] || THEME_CHART_PALETTE.inconclusive}
                      opacity={activeReviewIdx === null || activeReviewIdx === idx ? 1 : 0.45}
                    />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>

          <div className="pt-2.5 border-t grid grid-cols-2 gap-x-3 gap-y-1.5 text-[11px]" style={{ borderColor: 'var(--divider-subtle)', color: 'var(--text-secondary)' }}>
            {normalizedReviewBreakdown.map((entry) => (
              <div key={entry.name} className="flex items-center justify-between gap-1.5">
                <span className="inline-flex items-center gap-1.5 truncate">
                  <span
                    className="w-2 h-2 rounded-full shrink-0"
                    style={{ backgroundColor: REVIEW_COLOR_BY_NAME[entry.name] }}
                  />
                  <span>{entry.name}</span>
                </span>
                <span className="font-mono tabular-nums" style={{ color: 'var(--text-primary)' }}>
                  {entry.value}
                </span>
              </div>
            ))}
          </div>
        </section>
      </div>

      {/* Row 2: Refined Recent Investigations & Recent Evidence Uploads Tables */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* Recent Investigations */}
        <section className="rounded-2xl p-5 glass-surface">
          <div className="flex items-center justify-between gap-2 mb-3.5">
            <h3 className="text-sm font-semibold flex items-center gap-2" style={{ color: 'var(--text-primary)' }}>
              <FolderOpen className="w-4 h-4 shrink-0" style={{ color: 'var(--accent-primary)' }} />
              Recent Investigations
            </h3>
            <span className="text-[11px] font-mono" style={{ color: 'var(--text-secondary)' }}>
              {sortedInvestigations.length} shown
            </span>
          </div>

          {/* Mobile Stacked Cards */}
          <div className="md:hidden space-y-2.5">
            {sortedInvestigations.map((inv) => (
              <button
                key={inv.id}
                type="button"
                onClick={() => onSelectInvestigation(inv.id)}
                className="w-full text-left p-3.5 rounded-xl glass-card hover:border-[var(--border-strong)] cursor-pointer space-y-1.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-[11px]" style={{ color: 'var(--accent-primary)' }}>{inv.id}</span>
                  <StatusBadge value={inv.status} />
                </div>
                <div className="text-xs font-medium line-clamp-2" style={{ color: 'var(--text-primary)' }}>{inv.title}</div>
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] tabular-nums" style={{ color: 'var(--text-secondary)' }}>
                  <span>Files: {inv.evidence_count}</span>
                  <span>Pending: {inv.pending_review_count}</span>
                  <span>Updated: {new Date(inv.updated_at).toLocaleDateString()}</span>
                </div>
              </button>
            ))}
          </div>

          {/* Desktop Table */}
          <div className="hidden md:block overflow-x-auto">
            <table className="w-full text-xs">
              <thead style={{ borderBottom: '1px solid var(--border-subtle)' }}>
                <tr className="text-[10.5px] uppercase tracking-wider" style={{ color: 'var(--text-secondary)' }}>
                  <th className="text-left py-2.5 px-2 font-semibold">
                    <button type="button" onClick={() => toggleInvSort('id')} className="inline-flex items-center gap-1 cursor-pointer hover:text-[var(--text-primary)]">
                      ID <ArrowUpDown className="w-3 h-3 opacity-60" />
                    </button>
                  </th>
                  <th className="text-left py-2.5 px-2 font-semibold">
                    <button type="button" onClick={() => toggleInvSort('title')} className="inline-flex items-center gap-1 cursor-pointer hover:text-[var(--text-primary)]">
                      Case Title <ArrowUpDown className="w-3 h-3 opacity-60" />
                    </button>
                  </th>
                  <th className="text-right py-2.5 px-2 font-semibold">
                    <button type="button" onClick={() => toggleInvSort('evidence_count')} className="inline-flex items-center gap-1 cursor-pointer hover:text-[var(--text-primary)]">
                      Files <ArrowUpDown className="w-3 h-3 opacity-60" />
                    </button>
                  </th>
                  <th className="text-right py-2.5 px-2 font-semibold">
                    <button type="button" onClick={() => toggleInvSort('pending_review_count')} className="inline-flex items-center gap-1 cursor-pointer hover:text-[var(--text-primary)]">
                      Pending <ArrowUpDown className="w-3 h-3 opacity-60" />
                    </button>
                  </th>
                  <th className="text-right py-2.5 px-2 font-semibold">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y" style={{ borderColor: 'var(--table-divider)' }}>
                {sortedInvestigations.map((inv) => (
                  <tr
                    key={inv.id}
                    tabIndex={0}
                    onClick={() => onSelectInvestigation(inv.id)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        onSelectInvestigation(inv.id);
                      }
                    }}
                    className="cursor-pointer transition-colors hover:bg-[var(--bg-hover)] focus:outline-none focus:bg-[var(--bg-hover)]"
                  >
                    <td className="py-3 px-2 font-mono text-[11px] whitespace-nowrap" style={{ color: 'var(--accent-primary)' }}>
                      {inv.id}
                    </td>
                    <td className="py-3 px-2 font-medium max-w-[210px] truncate" title={inv.title} style={{ color: 'var(--text-primary)' }}>
                      {inv.title}
                    </td>
                    <td className="py-3 px-2 text-right font-mono tabular-nums" style={{ color: 'var(--text-primary)' }}>
                      {inv.evidence_count}
                    </td>
                    <td className="py-3 px-2 text-right font-mono tabular-nums" style={{ color: inv.pending_review_count > 0 ? 'var(--status-warning)' : 'var(--text-secondary)' }}>
                      {inv.pending_review_count}
                    </td>
                    <td className="py-3 px-2 text-right">
                      <StatusBadge value={inv.status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        {/* Recent Evidence Uploads */}
        <section className="rounded-2xl p-5 glass-surface">
          <div className="flex items-center justify-between gap-2 mb-3.5">
            <h3 className="text-sm font-semibold flex items-center gap-2" style={{ color: 'var(--text-primary)' }}>
              <FileText className="w-4 h-4 shrink-0" style={{ color: 'var(--accent-primary)' }} />
              Recent Evidence Uploads
            </h3>
            <span className="text-[11px] font-mono" style={{ color: 'var(--text-secondary)' }}>
              {sortedEvidence.length} shown
            </span>
          </div>

          {/* Mobile Stacked Cards */}
          <div className="md:hidden space-y-2.5">
            {sortedEvidence.map((ev) => (
              <button
                key={ev.id}
                type="button"
                onClick={() => onOpenEvidence(ev.id)}
                className="w-full text-left p-3.5 rounded-xl glass-card hover:border-[var(--border-strong)] cursor-pointer space-y-1.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium truncate" style={{ color: 'var(--text-primary)' }}>{ev.original_filename}</span>
                  <span className="font-mono text-[11px] shrink-0" style={{ color: 'var(--accent-primary)' }}>{ev.file_format}</span>
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                  <span>{new Date(ev.uploaded_at).toLocaleString()}</span>
                  <StatusBadge value={ev.extraction_status} />
                </div>
              </button>
            ))}
          </div>

          {/* Desktop Table */}
          <div className="hidden md:block overflow-x-auto">
            <table className="w-full text-xs">
              <thead style={{ borderBottom: '1px solid var(--border-subtle)' }}>
                <tr className="text-[10.5px] uppercase tracking-wider" style={{ color: 'var(--text-secondary)' }}>
                  <th className="text-left py-2.5 px-2 font-semibold">
                    <button type="button" onClick={() => toggleEvSort('original_filename')} className="inline-flex items-center gap-1 cursor-pointer hover:text-[var(--text-primary)]">
                      Filename <ArrowUpDown className="w-3 h-3 opacity-60" />
                    </button>
                  </th>
                  <th className="text-left py-2.5 px-2 font-semibold">
                    <button type="button" onClick={() => toggleEvSort('file_format')} className="inline-flex items-center gap-1 cursor-pointer hover:text-[var(--text-primary)]">
                      Format <ArrowUpDown className="w-3 h-3 opacity-60" />
                    </button>
                  </th>
                  <th className="text-left py-2.5 px-2 font-semibold">
                    <button type="button" onClick={() => toggleEvSort('uploaded_at')} className="inline-flex items-center gap-1 cursor-pointer hover:text-[var(--text-primary)]">
                      Uploaded <ArrowUpDown className="w-3 h-3 opacity-60" />
                    </button>
                  </th>
                  <th className="text-right py-2.5 px-2 font-semibold">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y" style={{ borderColor: 'var(--table-divider)' }}>
                {sortedEvidence.map((ev) => (
                  <tr
                    key={ev.id}
                    tabIndex={0}
                    onClick={() => onOpenEvidence(ev.id)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        onOpenEvidence(ev.id);
                      }
                    }}
                    className="cursor-pointer transition-colors hover:bg-[var(--bg-hover)] focus:outline-none focus:bg-[var(--bg-hover)]"
                  >
                    <td className="py-3 px-2 font-medium max-w-[190px] truncate" title={ev.original_filename} style={{ color: 'var(--text-primary)' }}>
                      {ev.original_filename}
                    </td>
                    <td className="py-3 px-2 font-mono text-[11px]" style={{ color: 'var(--accent-primary)' }}>
                      {ev.file_format}
                    </td>
                    <td className="py-3 px-2 font-mono text-[11px] whitespace-nowrap" style={{ color: 'var(--text-secondary)' }}>
                      {new Date(ev.uploaded_at).toLocaleDateString()}
                    </td>
                    <td className="py-3 px-2 text-right">
                      <StatusBadge value={ev.extraction_status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </div>
  );
};
