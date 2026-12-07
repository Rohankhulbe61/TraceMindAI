import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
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
  Legend,
} from 'recharts';
import {
  FolderPlus,
  Database,
  Upload,
  FileSearch,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Layers,
  GitCompare,
  ArrowRight,
  Activity,
  Sparkles,
  FileText,
  ShieldAlert,
} from 'lucide-react';
import { api } from '../api/client';
import { useWorkspace } from '../context/WorkspaceContext';
import { StatusBadge } from '../components/StatusBadge';
import type { DashboardMetrics, ReadinessAssessment } from '../types/api';

const PIE_COLORS = ['#7C96B2', '#6B9F82', '#D0A46F', '#C9686D'];
const REVIEW_STATUS_COLORS: Record<string, string> = {
  Pending: '#D0A46F',
  Accepted: '#6B9F82',
  Inconclusive: '#9D9399',
  Rejected: '#C9686D',
};

function getActivityMeta(eventType: string) {
  const t = eventType.toUpperCase();
  if (t.includes('UPLOAD')) return { icon: Upload, tone: 'UPLOADED', color: 'var(--accent-primary)' };
  if (t.includes('ANALYSIS')) return { icon: Sparkles, tone: 'PROCESSED', color: 'var(--accent-secondary)' };
  if (t.includes('VERIF') || t.includes('REVIEW')) return { icon: CheckCircle2, tone: 'VERIFIED', color: 'var(--status-verified)' };
  if (t.includes('GAP')) return { icon: ShieldAlert, tone: 'UNDER_REVIEW', color: 'var(--status-warning)' };
  if (t.includes('REPORT')) return { icon: FileText, tone: 'PROCESSED', color: 'var(--status-info)' };
  if (t.includes('INVESTIGATION')) return { icon: FolderPlus, tone: 'ACTIVE', color: 'var(--accent-secondary)' };
  return { icon: Activity, tone: 'INFO', color: 'var(--text-secondary)' };
}

export const DashboardPage: React.FC = () => {
  const {
    activeInvestigationId,
    setActiveInvestigationId,
    refreshInvestigations,
    syncInvestigationToCloud,
    syncAnalysisToCloud,
    openEvidenceViewer,
    notify,
  } = useWorkspace();
  const [metrics, setMetrics] = useState<DashboardMetrics | null>(null);
  const [readiness, setReadiness] = useState<ReadinessAssessment | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingDemo, setLoadingDemo] = useState(false);
  const navigate = useNavigate();

  const loadMetrics = async () => {
    setLoading(true);
    try {
      const data = await api.dashboard();
      setMetrics(data);
    } catch (err) {
      notify('error', `Dashboard error: ${err instanceof Error ? err.message : 'Unable to reach API'}`);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadMetrics();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!activeInvestigationId) {
      setReadiness(null);
      return;
    }
    api.getReadiness(activeInvestigationId).then(setReadiness).catch(() => setReadiness(null));
  }, [activeInvestigationId]);

  const handleLoadDemo = async () => {
    setLoadingDemo(true);
    try {
      const res = await api.loadDemo();
      const list = await refreshInvestigations();
      setActiveInvestigationId(res.investigation_id);
      const created = list.find((i) => i.id === res.investigation_id);
      if (created) await syncInvestigationToCloud(created);
      await syncAnalysisToCloud(res.investigation_id);
      notify('success', 'Loaded synthetic demonstration investigation and ran full AI analysis.');
      await loadMetrics();
    } catch (err) {
      notify('error', `Failed to load demo: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setLoadingDemo(false);
    }
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3.5">
          {Array.from({ length: 6 }).map((_, idx) => (
            <div key={idx} className="h-24 rounded-lg tm-surface animate-pulse" />
          ))}
        </div>
        <div className="h-64 rounded-lg tm-surface animate-pulse" />
      </div>
    );
  }

  if (!metrics || metrics.total_investigations === 0) {
    return (
      <div className="max-w-3xl mx-auto my-8 rounded-xl p-8 sm:p-10 text-center tm-surface">
        <div
          className="w-12 h-12 rounded-lg flex items-center justify-center mx-auto mb-4"
          style={{
            backgroundColor: 'var(--status-verified-bg)',
            color: 'var(--accent-secondary)',
            border: '1px solid var(--status-verified-border)',
          }}
        >
          <FileSearch className="w-6 h-6" />
        </div>
        <h1 className="text-2xl font-semibold tracking-tight">Welcome to TraceMind AI</h1>
        <p className="text-sm mt-2 max-w-xl mx-auto leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
          An Integrated Explainable AI Framework for Cross-Source Digital Evidence Correlation,
          ChronoTrace Timeline Reconstruction, and EvidenceX Consistency Analysis.
        </p>
        <p className="text-xs mt-2.5 max-w-lg mx-auto" style={{ color: 'var(--text-muted)' }}>
          Local Investigator Workspace is active. Create a case, upload PDF/EML/TXT/CSV/DOCX evidence, or explore the
          synthetic demonstration investigation to see all three AI engines and ECVE verification in action.
        </p>
        <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
          <button
            type="button"
            onClick={() => navigate('/investigations')}
            className="inline-flex items-center gap-2 px-4 py-2.5 rounded-md text-sm font-semibold tm-touch cursor-pointer"
            style={{ backgroundColor: 'var(--accent-primary)', color: 'var(--accent-primary-contrast)' }}
          >
            <FolderPlus className="w-4 h-4" />
            Create New Investigation
          </button>
          <button
            type="button"
            onClick={() => navigate('/evidence')}
            className="inline-flex items-center gap-2 px-4 py-2.5 rounded-md text-sm font-medium tm-elevated tm-touch cursor-pointer"
          >
            <Upload className="w-4 h-4" />
            Upload Evidence
          </button>
          <button
            type="button"
            onClick={() => void handleLoadDemo()}
            disabled={loadingDemo}
            className="inline-flex items-center gap-2 px-4 py-2.5 rounded-md text-sm font-semibold tm-touch cursor-pointer disabled:opacity-50"
            style={{ backgroundColor: 'var(--accent-secondary)', color: 'var(--accent-secondary-contrast)' }}
          >
            <Database className="w-4 h-4" />
            {loadingDemo ? 'Loading Synthetic Demo...' : 'Load Demo Investigation'}
          </button>
        </div>
      </div>
    );
  }

  const statCards = [
    {
      label: 'Investigations',
      value: metrics.total_investigations,
      icon: Layers,
      color: 'var(--text-primary)',
      to: '/investigations',
      hint: 'View all cases',
    },
    {
      label: 'Evidence Files',
      value: metrics.uploaded_evidence_files,
      icon: Upload,
      color: 'var(--accent-primary)',
      to: '/evidence',
      hint: 'Open repository',
    },
    {
      label: 'Correlated Records',
      value: metrics.potentially_correlated_records,
      icon: GitCompare,
      color: 'var(--accent-secondary)',
      to: '/intelligence',
      hint: 'Inspect graph & links',
    },
    {
      label: 'Timeline Events',
      value: metrics.timeline_events,
      icon: Clock,
      color: 'var(--status-info)',
      to: '/chronotrace',
      hint: 'Open ChronoTrace',
    },
    {
      label: 'Pending Reviews',
      value: metrics.pending_reviews,
      icon: AlertTriangle,
      color: 'var(--status-warning)',
      to: '/verification?status=PENDING',
      hint: 'Filter pending queue',
    },
    {
      label: 'Verified Findings',
      value: metrics.verified_findings,
      icon: CheckCircle2,
      color: 'var(--status-verified)',
      to: '/verification?status=ACCEPTED',
      hint: 'View accepted items',
    },
  ];

  const tooltipStyle = {
    backgroundColor: 'var(--bg-surface)',
    border: '1px solid var(--border-subtle)',
    borderRadius: '8px',
    color: 'var(--text-primary)',
    fontSize: '12px',
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Investigation Intelligence Overview</h1>
          <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
            Live metrics scoped strictly to your workspace. Algorithmic findings require human verification.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => navigate('/investigations')}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium tm-elevated cursor-pointer"
          >
            <FolderPlus className="w-3.5 h-3.5" />
            New Investigation
          </button>
          <button
            type="button"
            onClick={() => navigate('/evidence')}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium cursor-pointer"
            style={{ backgroundColor: 'var(--accent-secondary)', color: 'var(--accent-secondary-contrast)' }}
          >
            <Upload className="w-3.5 h-3.5" />
            Upload Evidence
          </button>
        </div>
      </div>

      {/* Active Investigation Readiness Assessment */}
      {readiness && (
        <div className="rounded-lg p-4 tm-surface flex flex-wrap items-center justify-between gap-3">
          <div className="space-y-1 flex-1 min-w-[240px]">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-semibold" style={{ color: 'var(--text-secondary)' }}>
                Active Investigation Readiness:
              </span>
              <StatusBadge value={readiness.readiness_level} />
              <span className="font-semibold text-sm">{readiness.readiness_label}</span>
              <span className="font-mono text-xs px-2 py-0.5 rounded tm-elevated">{readiness.readiness_score}/100</span>
            </div>
            <p className="text-xs" style={{ color: 'var(--text-muted)' }}>{readiness.explanation}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => navigate('/gaps')}
              className="px-3 py-1.5 rounded text-xs font-medium tm-elevated cursor-pointer"
            >
              Inspect Evidence Gaps
            </button>
            <button
              type="button"
              onClick={() => navigate('/narrative')}
              className="px-3 py-1.5 rounded text-xs font-medium tm-elevated cursor-pointer"
            >
              Narrative Builder
            </button>
          </div>
        </div>
      )}

      {/* 6 Primary Clickable Metric Cards */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        {statCards.map((card) => {
          const Icon = card.icon;
          return (
            <button
              key={card.label}
              type="button"
              onClick={() => navigate(card.to)}
              title={card.hint}
              className="rounded-lg p-3.5 text-left tm-surface-interactive cursor-pointer group"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] uppercase tracking-wider font-medium truncate" style={{ color: 'var(--text-secondary)' }}>
                  {card.label}
                </span>
                <Icon className="w-3.5 h-3.5 shrink-0 opacity-80 group-hover:opacity-100" style={{ color: card.color }} />
              </div>
              <div className="text-xl font-semibold mt-1.5 tabular-nums tracking-tight" style={{ color: card.color }}>
                {card.value}
              </div>
              <div className="text-[10px] mt-1 flex items-center justify-between" style={{ color: 'var(--text-muted)' }}>
                <span>{card.hint}</span>
                <ArrowRight className="w-3 h-3 opacity-0 group-hover:opacity-100 transition-opacity" style={{ color: 'var(--accent-secondary)' }} />
              </div>
            </button>
          );
        })}
      </div>

      {/* Charts Row */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-6 rounded-lg p-5 tm-surface">
          <h2 className="text-sm font-semibold">Evidence Processing & Case Activity</h2>
          <p className="text-xs mb-3.5" style={{ color: 'var(--text-secondary)' }}>
            Evidence files, ChronoTrace events, and EvidenceX flags across recent investigations.
          </p>
          <div className="h-60 w-full">
            <ResponsiveContainer width="100%" height="100%" minWidth={0} minHeight={240}>
              <BarChart data={metrics.activity_timeline} margin={{ top: 6, right: 8, left: -14, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--grid-line)" />
                <XAxis dataKey="name" tick={{ fontSize: 11, fill: 'var(--text-secondary)' }} axisLine={{ stroke: 'var(--border-subtle)' }} />
                <YAxis tick={{ fontSize: 11, fill: 'var(--text-secondary)' }} axisLine={{ stroke: 'var(--border-subtle)' }} allowDecimals={false} />
                <Tooltip contentStyle={tooltipStyle} />
                <Legend wrapperStyle={{ fontSize: 11, color: 'var(--text-secondary)' }} />
                <Bar dataKey="evidence_files" name="Evidence Files" fill="#B77966" radius={[3, 3, 0, 0]} />
                <Bar dataKey="timeline_events" name="Timeline Events" fill="#D0A46F" radius={[3, 3, 0, 0]} />
                <Bar dataKey="inconsistencies" name="Inconsistencies" fill="#7C96B2" radius={[3, 3, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="lg:col-span-3 rounded-lg p-5 tm-surface">
          <h2 className="text-sm font-semibold">Finding Distribution</h2>
          <p className="text-xs mb-3" style={{ color: 'var(--text-secondary)' }}>
            ECVE tiers & EvidenceX flags.
          </p>
          <div className="h-60 w-full">
            <ResponsiveContainer width="100%" height="100%" minWidth={0} minHeight={220}>
              <PieChart>
                <Pie
                  data={metrics.finding_distribution}
                  dataKey="value"
                  nameKey="name"
                  cx="50%"
                  cy="44%"
                  innerRadius={44}
                  outerRadius={68}
                  paddingAngle={2}
                >
                  {metrics.finding_distribution.map((_, idx) => (
                    <Cell key={idx} fill={PIE_COLORS[idx % PIE_COLORS.length]} />
                  ))}
                </Pie>
                <Tooltip contentStyle={tooltipStyle} />
                <Legend
                  verticalAlign="bottom"
                  align="center"
                  iconSize={9}
                  wrapperStyle={{ fontSize: 11, lineHeight: '16px', paddingTop: 4 }}
                />
              </PieChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="lg:col-span-3 rounded-lg p-5 tm-surface">
          <h2 className="text-sm font-semibold">Review Status</h2>
          <p className="text-xs mb-3" style={{ color: 'var(--text-secondary)' }}>
            Human verification progress.
          </p>
          <div className="h-60 w-full">
            <ResponsiveContainer width="100%" height="100%" minWidth={0} minHeight={220}>
              <BarChart data={metrics.review_status_breakdown} layout="vertical" margin={{ top: 6, right: 16, left: 4, bottom: 6 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--grid-line)" />
                <XAxis type="number" allowDecimals={false} tick={{ fontSize: 11, fill: 'var(--text-secondary)' }} axisLine={{ stroke: 'var(--border-subtle)' }} />
                <YAxis type="category" dataKey="name" width={86} tick={{ fontSize: 11, fill: 'var(--text-secondary)' }} axisLine={{ stroke: 'var(--border-subtle)' }} />
                <Tooltip contentStyle={tooltipStyle} />
                <Bar dataKey="value" name="Findings" radius={[0, 4, 4, 0]} barSize={20}>
                  {metrics.review_status_breakdown.map((entry, idx) => (
                    <Cell key={idx} fill={REVIEW_STATUS_COLORS[entry.name] || '#B77966'} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {/* Attention Queue & Recent Activity */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-7 rounded-lg p-5 tm-surface flex flex-col">
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-sm font-semibold">Findings Requiring Attention</h2>
            <button
              type="button"
              onClick={() => navigate('/verification')}
              className="text-xs font-medium inline-flex items-center gap-1 cursor-pointer"
              style={{ color: 'var(--accent-secondary)' }}
            >
              Verification Centre <ArrowRight className="w-3.5 h-3.5" />
            </button>
          </div>
          <div className="space-y-2.5 overflow-y-auto max-h-64 pr-1">
            {metrics.findings_requiring_attention.map((f) => (
              <div
                key={f.id}
                onClick={() => {
                  setActiveInvestigationId(f.investigation_id);
                  navigate('/verification');
                }}
                className="p-3 rounded-md tm-elevated cursor-pointer hover:opacity-90"
              >
                <div className="flex items-center justify-between gap-2 mb-1">
                  <StatusBadge value={f.ecve_level} />
                  <StatusBadge value={f.review_status} />
                </div>
                <div className="text-xs font-semibold line-clamp-1">{f.title}</div>
                <div className="text-[11px] line-clamp-2 mt-0.5" style={{ color: 'var(--text-secondary)' }}>
                  {f.extracted_information}
                </div>
              </div>
            ))}
            {metrics.findings_requiring_attention.length === 0 && (
              <p className="text-xs py-8 text-center" style={{ color: 'var(--text-muted)' }}>
                No pending findings requiring attention.
              </p>
            )}
          </div>
        </div>

        <div className="lg:col-span-5 rounded-lg p-5 tm-surface flex flex-col">
          <h2 className="text-sm font-semibold flex items-center gap-2 mb-3">
            <Activity className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
            Workspace Activity & Audit Trail
          </h2>
          <div className="space-y-2 overflow-y-auto max-h-64 pr-1 text-xs">
            {metrics.recent_activity.map((act) => {
              const meta = getActivityMeta(act.event_type);
              const EvIcon = meta.icon;
              return (
                <div key={act.id} className="p-2.5 rounded-md tm-elevated flex items-start gap-2.5">
                  <div
                    className="w-7 h-7 rounded-md flex items-center justify-center shrink-0 mt-0.5"
                    style={{
                      backgroundColor: 'var(--bg-surface)',
                      border: '1px solid var(--border-subtle)',
                      color: meta.color,
                    }}
                  >
                    <EvIcon className="w-3.5 h-3.5" />
                  </div>
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="font-medium leading-snug line-clamp-2">{act.title}</div>
                    <div className="flex flex-wrap items-center gap-1.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      <span>{new Date(act.created_at).toLocaleString()}</span>
                      {act.investigation_id && (
                        <span className="font-mono px-1.5 py-0.5 rounded tm-surface" style={{ color: 'var(--text-secondary)' }}>
                          {act.investigation_id}
                        </span>
                      )}
                      <StatusBadge value={meta.tone} label={act.event_type.replace(/_/g, ' ')} />
                    </div>
                  </div>
                </div>
              );
            })}
            {metrics.recent_activity.length === 0 && (
              <div className="rounded-md p-6 text-center tm-elevated space-y-1.5">
                <Activity className="w-5 h-5 mx-auto opacity-70" style={{ color: 'var(--accent-secondary)' }} />
                <div className="font-medium text-xs">No workspace activity recorded yet</div>
                <p className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                  Upload evidence, run AI analysis, verify findings, or generate a PDF dossier to populate your persisted audit trail.
                </p>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Recent Investigations & Evidence Tables (Desktop) + Card Lists (Mobile) */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="rounded-lg p-4 sm:p-5 tm-surface">
          <h2 className="text-sm font-semibold mb-3">Recent Investigations</h2>
          <div className="md:hidden space-y-2.5">
            {metrics.recent_investigations.map((inv) => (
              <div
                key={inv.id}
                onClick={() => {
                  setActiveInvestigationId(inv.id);
                  navigate('/intelligence');
                }}
                className="p-3 rounded-md tm-elevated cursor-pointer space-y-1.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-[11px]" style={{ color: 'var(--text-secondary)' }}>{inv.id}</span>
                  <StatusBadge value={inv.status} />
                </div>
                <div className="text-xs font-semibold line-clamp-2">{inv.title}</div>
                <div className="flex gap-4 text-[11px] tabular-nums" style={{ color: 'var(--text-secondary)' }}>
                  <span>Files: {inv.evidence_count}</span>
                  <span>Pending: {inv.pending_review_count}</span>
                </div>
              </div>
            ))}
          </div>
          <div className="hidden md:block overflow-x-auto">
            <table className="w-full text-xs">
              <thead style={{ color: 'var(--text-muted)', borderBottom: '1px solid var(--border-subtle)' }}>
                <tr>
                  <th className="text-left py-2 font-medium">ID</th>
                  <th className="text-left py-2 font-medium">Title</th>
                  <th className="text-right py-2 font-medium">Files</th>
                  <th className="text-right py-2 font-medium">Pending</th>
                  <th className="text-right py-2 font-medium">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y" style={{ borderColor: 'var(--border-subtle)' }}>
                {metrics.recent_investigations.map((inv) => (
                  <tr
                    key={inv.id}
                    onClick={() => {
                      setActiveInvestigationId(inv.id);
                      navigate('/intelligence');
                    }}
                    className="cursor-pointer hover:opacity-85"
                  >
                    <td className="py-2.5 font-mono" style={{ color: 'var(--text-secondary)' }}>{inv.id}</td>
                    <td className="py-2.5 font-medium max-w-[200px] truncate">{inv.title}</td>
                    <td className="py-2.5 text-right tabular-nums">{inv.evidence_count}</td>
                    <td className="py-2.5 text-right tabular-nums">{inv.pending_review_count}</td>
                    <td className="py-2.5 text-right">
                      <StatusBadge value={inv.status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="rounded-lg p-4 sm:p-5 tm-surface">
          <h2 className="text-sm font-semibold mb-3">Recent Evidence Uploads</h2>
          <div className="md:hidden space-y-2.5">
            {metrics.recent_evidence.map((ev) => (
              <div
                key={ev.id}
                onClick={() => openEvidenceViewer(ev.id)}
                className="p-3 rounded-md tm-elevated cursor-pointer space-y-1.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold truncate">{ev.original_filename}</span>
                  <span className="font-mono text-[11px] shrink-0" style={{ color: 'var(--text-muted)' }}>{ev.file_format}</span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  <StatusBadge value={ev.storage_mode} />
                  <StatusBadge value={ev.extraction_status} />
                </div>
              </div>
            ))}
          </div>
          <div className="hidden md:block overflow-x-auto">
            <table className="w-full text-xs">
              <thead style={{ color: 'var(--text-muted)', borderBottom: '1px solid var(--border-subtle)' }}>
                <tr>
                  <th className="text-left py-2 font-medium">Filename</th>
                  <th className="text-left py-2 font-medium">Format</th>
                  <th className="text-left py-2 font-medium">Mode</th>
                  <th className="text-right py-2 font-medium">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y" style={{ borderColor: 'var(--border-subtle)' }}>
                {metrics.recent_evidence.map((ev) => (
                  <tr
                    key={ev.id}
                    onClick={() => openEvidenceViewer(ev.id)}
                    className="cursor-pointer hover:opacity-85"
                  >
                    <td className="py-2.5 font-medium">{ev.original_filename}</td>
                    <td className="py-2.5 font-mono" style={{ color: 'var(--text-secondary)' }}>{ev.file_format}</td>
                    <td className="py-2.5">
                      <StatusBadge value={ev.storage_mode} />
                    </td>
                    <td className="py-2.5 text-right">
                      <StatusBadge value={ev.extraction_status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
};
