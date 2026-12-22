import { apiTime } from '../lib/apiTime';
import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  FolderOpen,
  FolderPlus,
  Database,
  Upload,
  CloudUpload,
  FileSearch,
  Check,
  Clock,
  Share2,
  ArrowRight,
  Activity,
  Sparkles,
  FileText,
  AlertTriangle,
  ShieldCheck,
  Info,
  Crosshair,
  ChevronRight,
  ChevronDown,
  ChevronUp,
  ArrowUp,
} from 'lucide-react';
import { api } from '../api/client';
import { useWorkspace } from '../context/WorkspaceContext';
import { StatusBadge } from '../components/StatusBadge';
import { lazy, Suspense } from 'react';
import { GlassTooltip } from '../components/GlassUI';
const EvidenceGraphCanvas = lazy(() => import('../components/EvidenceGraphCanvas').then(m => ({ default: m.EvidenceGraphCanvas })));
const CaseAnalyticsSection = lazy(() => import('../components/analytics/CaseAnalyticsSection').then(m => ({ default: m.CaseAnalyticsSection })));
import type {
  DashboardMetrics,
  GraphEdgeData,
  GraphNodeData,
  ReadinessAssessment,
} from '../types/api';

function formatRelativeTime(iso: string): string {
  const diffSec = Math.max(1, Math.floor((Date.now() - apiTime(iso).getTime()) / 1000));
  if (diffSec < 60) return `${diffSec}s ago`;
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins} min ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  return apiTime(iso).toLocaleDateString();
}

function getActivityRoute(eventType: string): string {
  const t = eventType.toUpperCase();
  if (t.includes('UPLOAD')) return '/evidence';
  if (t.includes('ANALYSIS') || t.includes('CORREL')) return '/intelligence';
  if (t.includes('GAP')) return '/gaps';
  if (t.includes('REPORT')) return '/reports';
  if (t.includes('VERIF') || t.includes('REVIEW')) return '/verification';
  return '/provenance';
}

function getActivityVisual(eventType: string) {
  const t = eventType.toUpperCase();
  if (t.includes('VERIF') || t.includes('UPLOAD') || t.includes('PROCESSED')) {
    return { icon: Check, warm: true };
  }
  if (t.includes('ANALYSIS') || t.includes('CORREL')) {
    return { icon: Share2, warm: false };
  }
  if (t.includes('GAP') || t.includes('INCONSIST') || t.includes('DISCREP')) {
    return { icon: AlertTriangle, warm: true };
  }
  if (t.includes('REPORT')) return { icon: FileText, warm: false };
  return { icon: Sparkles, warm: false };
}

function getEngineLabel(ecveLevel: string, method: string): string {
  const m = (method || '').toLowerCase();
  if (m.includes('consistency') || m.includes('evidencex') || m.includes('amount') || m.includes('numeric')) {
    return 'EvidenceX';
  }
  if (m.includes('gap')) return 'Gap Detection';
  if (m.includes('temporal') || m.includes('chronotrace')) return 'ChronoTrace';
  if (ecveLevel === 'INVESTIGATIVE_HYPOTHESIS') return 'ECVE';
  return 'TraceMind Core';
}

export const DashboardPage: React.FC = () => {
  const {
    activeInvestigationId,
    activeInvestigation,
    setActiveInvestigationId,
    refreshInvestigations,
    openEvidenceViewer,
    notify,
  } = useWorkspace();

  const [metrics, setMetrics] = useState<DashboardMetrics | null>(null);
  const [readiness, setReadiness] = useState<ReadinessAssessment | null>(null);
  const [graphNodes, setGraphNodes] = useState<GraphNodeData[]>([]);
  const [graphEdges, setGraphEdges] = useState<GraphEdgeData[]>([]);
  const [entityCounts, setEntityCounts] = useState<Record<string, number>>({});
  const [graphNotice, setGraphNotice] = useState('');
  const [graphLoading, setGraphLoading] = useState(false);
  const [backendHealthy, setBackendHealthy] = useState<boolean | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingDemo, setLoadingDemo] = useState(false);
  const [showMoreAnalytics, setShowMoreAnalytics] = useState(false);
  const navigate = useNavigate();

  const loadMetrics = async () => {
    setLoading(true);
    try {
      const [data, healthRes] = await Promise.all([
        api.dashboard(),
        api.health().then(() => true).catch(() => false),
      ]);
      setMetrics(data);
      setBackendHealthy(healthRes);
    } catch (err) {
      setBackendHealthy(false);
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
      setGraphNodes([]);
      setEntityCounts({});
      setGraphEdges([]);
      return;
    }
    api.getReadiness(activeInvestigationId).then(setReadiness).catch(() => setReadiness(null));
    setGraphLoading(true);
    api
      .getGraph(activeInvestigationId)
      .then((g) => {
        setGraphNodes(Array.isArray(g?.nodes) ? g.nodes : []);
        setGraphEdges(Array.isArray(g?.edges) ? g.edges : []);
        setEntityCounts(g?.stats?.entity_counts_distinct ?? {});
        setGraphNotice(g?.synthetic_notice || '');
      })
      .catch(() => {
        setGraphNodes([]);
      setEntityCounts({});
        setGraphEdges([]);
      })
      .finally(() => setGraphLoading(false));
  }, [activeInvestigationId]);

  const handleLoadDemo = async () => {
    setLoadingDemo(true);
    try {
      const res = await api.loadDemo();
      await refreshInvestigations();
      setActiveInvestigationId(res.investigation_id);
      notify('success', 'Loaded synthetic demonstration investigation and ran full AI analysis.');
      await loadMetrics();
    } catch (err) {
      notify('error', `Failed to load demo: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setLoadingDemo(false);
    }
  };

  const extractedEntityCount = Object.values(entityCounts).reduce((total, n) => total + n, 0);

  if (loading) {
    return (
      <div className="space-y-4 pt-1">
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3.5">
          {Array.from({ length: 4 }).map((_, idx) => (
            <div key={idx} className="h-[88px] rounded-2xl glass-skeleton" />
          ))}
        </div>
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-3.5">
          <div className="lg:col-span-8 h-36 rounded-2xl glass-skeleton" />
          <div className="lg:col-span-4 h-36 rounded-2xl glass-skeleton" />
        </div>
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-3.5">
          <div className="lg:col-span-8 h-64 rounded-2xl glass-skeleton" />
          <div className="lg:col-span-4 h-64 rounded-2xl glass-skeleton" />
        </div>
      </div>
    );
  }

  if (!metrics || metrics.total_investigations === 0) {
    return (
      <div className="max-w-3xl mx-auto my-8 rounded-2xl p-8 sm:p-10 text-center tm-surface">
        <div className="w-12 h-12 rounded-xl flex items-center justify-center mx-auto mb-4 tm-icon-tile-warm">
          <FileSearch className="w-6 h-6" />
        </div>
        <h2 className="text-2xl font-semibold tracking-tight">Welcome to TraceMind AI</h2>
        <p className="text-sm mt-2 max-w-xl mx-auto leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
          An Integrated Explainable AI Framework for Cross-Source Digital Evidence Correlation,
          ChronoTrace Timeline Reconstruction, and EvidenceX Consistency Analysis.
        </p>
        <p className="text-xs mt-2.5 max-w-lg mx-auto" style={{ color: 'var(--text-muted)' }}>
          Create a case workspace, upload PDF/EML/TXT/CSV/DOCX evidence, or explore the synthetic demo
          investigation to populate all three intelligence engines and ECVE verification.
        </p>
        <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
          <button
            type="button"
            onClick={() => navigate('/investigations')}
            className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl text-sm font-semibold tm-touch cursor-pointer tm-btn-champagne"
          >
            <FolderPlus className="w-4 h-4" />
            Create New Investigation
          </button>
          <button
            type="button"
            onClick={() => navigate('/evidence')}
            className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl text-sm font-medium tm-btn-glass tm-touch cursor-pointer"
          >
            <Upload className="w-4 h-4" />
            Upload Evidence
          </button>
          <button
            type="button"
            onClick={() => void handleLoadDemo()}
            disabled={loadingDemo}
            className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl text-sm font-semibold tm-touch cursor-pointer disabled:opacity-50 tm-btn-glass"
            style={{ borderColor: 'var(--accent-primary-border)', color: 'var(--accent-primary)' }}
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
      label: 'Active Investigations',
      value: metrics.total_investigations.toLocaleString(),
      pill: `${metrics.recent_investigations.length} active`,
      icon: FolderOpen,
      warmIcon: false,
      to: '/investigations',
    },
    {
      label: 'Evidence Records',
      value: metrics.processed_evidence_records.toLocaleString(),
      pill: `+${metrics.uploaded_evidence_files} files`,
      icon: FileText,
      warmIcon: false,
      to: '/evidence',
    },
    {
      label: 'Entities Extracted',
      value: extractedEntityCount.toLocaleString(),
      pill: `+${metrics.potentially_correlated_records} links`,
      icon: Share2,
      warmIcon: false,
      to: '/intelligence',
    },
    {
      label: 'Inconsistencies',
      value: metrics.inconsistencies_requiring_review.toLocaleString(),
      pill: `${metrics.inconsistencies_requiring_review} pending`,
      icon: AlertTriangle,
      warmIcon: metrics.inconsistencies_requiring_review > 0,
      isAlert: metrics.inconsistencies_requiring_review > 0,
      to: '/evidencex',
    },
  ];

  const pipelineStages = [
    {
      label: 'Ingest Evidence',
      icon: CloudUpload,
      status: metrics.uploaded_evidence_files > 0 ? 'completed' : 'pending',
      detail: `${metrics.uploaded_evidence_files} source file(s) hashed & ingested`,
      to: '/evidence',
    },
    {
      label: 'Extract Entities',
      icon: FileSearch,
      status: metrics.processed_evidence_records > 0 ? 'completed' : 'pending',
      detail: `${metrics.processed_evidence_records} evidence record(s) indexed`,
      to: '/intelligence',
    },
    {
      label: 'Correlate Sources',
      icon: Share2,
      status: metrics.potentially_correlated_records > 0 ? 'completed' : metrics.processed_evidence_records > 0 ? 'active' : 'pending',
      detail: `${metrics.potentially_correlated_records} cross-source link(s)`,
      to: '/intelligence',
    },
    {
      label: 'Reconstruct Timeline',
      icon: Clock,
      status: metrics.timeline_events > 0 ? 'completed' : metrics.processed_evidence_records > 0 ? 'active' : 'pending',
      detail: `${metrics.timeline_events} chronological event(s)`,
      to: '/chronotrace',
    },
    {
      label: 'Verify (ECVE)',
      icon: ShieldCheck,
      status:
        metrics.verified_findings > 0 && metrics.pending_reviews === 0
          ? 'completed'
          : metrics.pending_reviews > 0 || metrics.verified_findings > 0
            ? 'active'
            : 'pending',
      detail: `${metrics.verified_findings} verified, ${metrics.pending_reviews} awaiting review`,
      to: '/verification',
    },
  ];

  const totalCaseFindings = activeInvestigation?.finding_count || 0;
  const pendingCaseReviews = activeInvestigation?.pending_review_count || 0;
  const reviewedCaseFindings = Math.max(0, totalCaseFindings - pendingCaseReviews);
  const totalSteps = 10;
  const completedSteps = Math.min(
    totalSteps,
    (metrics.uploaded_evidence_files > 0 ? 2 : 0) +
      (metrics.processed_evidence_records > 0 ? 2 : 0) +
      (metrics.potentially_correlated_records > 0 ? 2 : 0) +
      (metrics.timeline_events > 0 ? 2 : 0) +
      (totalCaseFindings > 0
        ? Math.round((reviewedCaseFindings / totalCaseFindings) * 2)
        : 0)
  );
  const progressPct = Math.round((completedSteps / totalSteps) * 100);

  const resolveEngineHealth = (hasOutput: boolean) => {
    if (backendHealthy === null) {
      return { status: 'Not Checked', dotColor: 'var(--status-neutral)', tone: 'neutral' as const };
    }
    if (backendHealthy === false) {
      return { status: 'Offline', dotColor: 'var(--status-critical)', tone: 'critical' as const };
    }
    if (hasOutput || Boolean(activeInvestigation?.last_analyzed_at)) {
      return { status: 'Operational', dotColor: 'var(--status-verified)', tone: 'verified' as const };
    }
    return { status: 'Standby', dotColor: 'var(--status-warning)', tone: 'warning' as const };
  };

  const systemEngines = [
    {
      name: 'TraceMind Core',
      ...resolveEngineHealth(metrics.potentially_correlated_records > 0),
      to: '/intelligence',
    },
    {
      name: 'ChronoTrace',
      ...resolveEngineHealth(metrics.timeline_events > 0),
      to: '/chronotrace',
    },
    {
      name: 'EvidenceX',
      ...resolveEngineHealth(metrics.inconsistencies_requiring_review > 0 || Boolean(activeInvestigation?.last_analyzed_at)),
      to: '/evidencex',
    },
    {
      name: 'ECVE',
      ...resolveEngineHealth(metrics.verified_findings > 0 || metrics.pending_reviews > 0),
      to: '/verification',
    },
  ];

  return (
    <div className="space-y-4 pt-1">
      {/* ROW 1: 4 Frosted KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3.5">
        {statCards.map((card) => {
          const Icon = card.icon;
          return (
            <button
              key={card.label}
              type="button"
              onClick={() => navigate(card.to)}
              className="rounded-2xl p-4 text-left tm-surface-interactive cursor-pointer flex items-center gap-3.5"
            >
              <div
                className={`w-11 h-11 rounded-xl flex items-center justify-center shrink-0 ${
                  'isAlert' in card && card.isAlert ? '' : card.warmIcon ? 'tm-icon-tile-warm' : 'tm-icon-tile'
                }`}
                style={
                  'isAlert' in card && card.isAlert
                    ? {
                        backgroundColor: 'var(--status-critical-bg)',
                        border: '1px solid var(--status-critical-border)',
                        color: 'var(--status-critical)',
                      }
                    : undefined
                }
              >
                <Icon className="w-5 h-5" />
              </div>

              <div className="min-w-0 flex-1">
                <div className="flex items-center justify-between gap-2">
                  <div className="text-2xl sm:text-[26px] font-semibold tabular-nums tracking-tight leading-none">
                    {card.value}
                  </div>
                  <span className="inline-flex items-center gap-0.5 px-2 py-0.5 rounded-full text-[10.5px] font-medium shrink-0 tm-pill-warm whitespace-nowrap">
                    <ArrowUp className="w-2.5 h-2.5" />
                    {card.pill}
                  </span>
                </div>
                <div className="text-xs mt-1.5 whitespace-nowrap truncate" style={{ color: 'var(--text-secondary)' }}>
                  {card.label}
                </div>
              </div>
            </button>
          );
        })}
      </div>

      {/* ROW 2: Investigation Pipeline (8 cols) + Case Progress (4 cols) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-3.5">
        <div className="lg:col-span-8 rounded-2xl px-5 py-4 tm-surface flex flex-col justify-between">
          <h2 className="text-[15px] font-semibold tracking-tight">Investigation Pipeline</h2>

          <div className="flex items-center justify-between gap-2 sm:gap-3 pt-3 pb-0.5 overflow-x-auto no-scrollbar">
            {pipelineStages.map((stage, idx) => {
              const Icon = stage.icon;
              const isHighlighted = stage.status === 'active';
              const isCompleted = stage.status === 'completed';
              return (
                <React.Fragment key={stage.label}>
                  <GlassTooltip label={`${stage.status.toUpperCase()}: ${stage.detail}`} className="min-w-[78px] flex-1 justify-center">
                    <button
                      type="button"
                      onClick={() => navigate(stage.to)}
                      className="flex flex-col items-center gap-2 w-full group cursor-pointer"
                    >
                      <div
                        className={`w-12 h-12 rounded-xl flex items-center justify-center relative transition-colors ${
                          isHighlighted ? 'tm-icon-tile-warm' : 'tm-icon-tile'
                        }`}
                        style={
                          isCompleted && !isHighlighted
                            ? { borderColor: 'var(--accent-primary-border)' }
                            : undefined
                        }
                      >
                        <Icon
                          className="w-5 h-5"
                          style={{
                            color: isHighlighted
                              ? 'var(--accent-primary)'
                              : isCompleted
                                ? 'var(--text-primary)'
                                : 'var(--text-muted)',
                          }}
                        />
                        {isCompleted && (
                          <span
                            className="absolute -top-1 -right-1 w-3.5 h-3.5 rounded-full flex items-center justify-center"
                            style={{ backgroundColor: 'var(--status-verified)', color: '#FFFFFF' }}
                            title="Completed"
                          >
                            <Check className="w-2.5 h-2.5" />
                          </span>
                        )}
                      </div>
                      <span
                        className="text-[11.5px] font-medium text-center leading-tight"
                        style={{ color: isHighlighted || isCompleted ? 'var(--text-primary)' : 'var(--text-secondary)' }}
                      >
                        {stage.label}
                      </span>
                    </button>
                  </GlassTooltip>

                  {idx < pipelineStages.length - 1 && (
                    <ArrowRight
                      className="w-4 h-4 shrink-0 -mt-5"
                      style={{ color: 'var(--text-muted)' }}
                    />
                  )}
                </React.Fragment>
              );
            })}
          </div>
        </div>

        <div className="lg:col-span-4 rounded-2xl px-5 py-4 tm-surface flex flex-col justify-between space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-[15px] font-semibold tracking-tight">Case Progress</h2>
            <span
              className="px-2.5 py-0.5 rounded-full text-[11px] font-mono glass-card truncate max-w-[140px]"
              style={{ color: 'var(--text-secondary)' }}
              title={activeInvestigation?.id || ''}
            >
              {activeInvestigation?.id || 'NO CASE'}
            </span>
          </div>

          <div className="flex items-center gap-3 min-w-0">
            <div className="w-10 h-10 rounded-xl flex items-center justify-center shrink-0 tm-icon-tile">
              <FolderOpen className="w-4 h-4" />
            </div>
            <div
              className="text-[13.5px] font-medium leading-snug line-clamp-2"
              title={activeInvestigation?.title || 'Select an investigation'}
            >
              {activeInvestigation?.title || 'Select an active investigation'}
            </div>
          </div>

          <div className="space-y-2">
            <div
              className="h-2.5 rounded-full overflow-hidden"
              style={{ backgroundColor: 'var(--progress-track)' }}
            >
              <div
                className="h-full rounded-full transition-all duration-300 tm-progress-fill"
                style={{ width: `${Math.max(6, Math.min(100, progressPct))}%` }}
              />
            </div>

            <div className="flex items-center justify-between text-xs">
              <span style={{ color: 'var(--text-secondary)' }} title={readiness ? `Readiness Score: ${readiness.readiness_score}/100` : undefined}>
                {completedSteps} / {totalSteps} analysis steps completed
              </span>
              <span className="font-semibold tabular-nums text-[13px]">{progressPct}%</span>
            </div>
          </div>
        </div>
      </div>

      {/* ROW 3: Evidence Relationship Graph (8 cols) + Recent Activity (4 cols) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-3.5 items-stretch">
        <div className="lg:col-span-8 min-h-[265px]">
          {activeInvestigationId ? (
            <Suspense fallback={<div className="h-64 animate-pulse tm-surface rounded-2xl" />}><EvidenceGraphCanvas
              investigationId={activeInvestigationId}
              entityCounts={entityCounts}
              rawNodes={graphNodes}
              rawEdges={graphEdges}
              syntheticNotice={graphNotice}
              loading={graphLoading}
              compact
              onExpand={() => navigate('/intelligence')}
            /></Suspense>
          ) : (
            <div className="h-full rounded-2xl p-6 tm-surface flex items-center justify-center text-xs" style={{ color: 'var(--text-muted)' }}>
              Select an investigation to view the Evidence Relationship Graph.
            </div>
          )}
        </div>

        <div className="lg:col-span-4 rounded-2xl p-5 tm-surface flex flex-col">
          <h2 className="text-[15px] font-semibold tracking-tight mb-3.5">Recent Activity</h2>

          <div className="space-y-2.5 flex-1">
            {metrics.recent_activity.slice(0, 3).map((act) => {
              const vis = getActivityVisual(act.event_type);
              const Icon = vis.icon;
              return (
                <button
                  key={act.id}
                  type="button"
                  onClick={() => navigate(getActivityRoute(act.event_type))}
                  className="w-full rounded-xl px-3.5 py-3 glass-card hover:border-[var(--border-strong)] transition-colors flex items-center justify-between gap-3 text-left cursor-pointer"
                >
                  <div className="flex items-center gap-3 min-w-0">
                    <div
                      className={`w-9 h-9 rounded-xl flex items-center justify-center shrink-0 ${
                        vis.warm ? 'tm-icon-tile-warm' : 'tm-icon-tile'
                      }`}
                    >
                      <Icon className="w-4 h-4" />
                    </div>
                    <div className="min-w-0">
                      <div className="text-[13px] font-medium truncate">{act.title}</div>
                      <div className="text-[11px] truncate mt-0.5" style={{ color: 'var(--text-muted)' }}>
                        {act.investigation_id || 'Workspace'} · {formatRelativeTime(act.created_at)}
                      </div>
                    </div>
                  </div>
                  <ChevronRight className="w-4 h-4 shrink-0" style={{ color: 'var(--text-muted)' }} />
                </button>
              );
            })}

            {metrics.recent_activity.length === 0 && (
              <div className="rounded-xl p-6 text-center glass-card space-y-1.5">
                <Activity className="w-5 h-5 mx-auto opacity-70" style={{ color: 'var(--accent-primary)' }} />
                <div className="font-medium text-xs">No workspace activity yet</div>
                <p className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                  Upload evidence or run analysis to record activity events.
                </p>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* ROW 4: Recent Findings (7 cols) + System Status (5 cols) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-stretch">
        <div className="lg:col-span-7 rounded-2xl p-5 tm-surface flex flex-col">
          <div className="flex items-center justify-between gap-2 mb-3.5">
            <h2 className="text-[15px] font-semibold tracking-tight flex items-center gap-2">
              <Crosshair className="w-4 h-4" style={{ color: 'var(--accent-primary)' }} />
              Recent Findings
            </h2>
            <button
              type="button"
              onClick={() => navigate('/verification')}
              className="inline-flex items-center gap-1 text-xs font-medium cursor-pointer hover:underline"
              style={{ color: 'var(--text-secondary)' }}
            >
              View All <ArrowRight className="w-3.5 h-3.5" />
            </button>
          </div>

          <div className="space-y-2.5 flex-1">
            {metrics.findings_requiring_attention.slice(0, 2).map((f) => {
              const engineLabel = getEngineLabel(f.ecve_level, f.matching_methodology);
              const titleLow = f.title.toLowerCase();
              const severity: 'HIGH' | 'MEDIUM' | 'LOW' =
                f.ecve_level === 'INVESTIGATIVE_HYPOTHESIS'
                  ? f.score_breakdown_json?.confidence === 'HIGH' ? 'HIGH'
                    : f.score_breakdown_json?.confidence === 'MEDIUM' ? 'MEDIUM' : 'LOW'
                  : titleLow.includes('mismatch') ||
                titleLow.includes('conflict') ||
                titleLow.includes('discrepancy') ||
                (f.algorithmic_score !== null && f.algorithmic_score >= 0.72)
                  ? 'HIGH'
                  : f.ecve_level === 'OBSERVED_FACT'
                    ? 'LOW'
                    : 'MEDIUM';
              const sevColor =
                severity === 'HIGH'
                  ? 'var(--status-critical)'
                  : severity === 'MEDIUM'
                    ? 'var(--status-warning)'
                    : 'var(--status-verified)';
              const sevBg =
                severity === 'HIGH'
                  ? 'var(--status-critical-bg)'
                  : severity === 'MEDIUM'
                    ? 'var(--status-warning-bg)'
                    : 'var(--status-verified-bg)';
              const sevBorder =
                severity === 'HIGH'
                  ? 'var(--status-critical-border)'
                  : severity === 'MEDIUM'
                    ? 'var(--status-warning-border)'
                    : 'var(--status-verified-border)';
              return (
                <button
                  key={f.id}
                  type="button"
                  onClick={() => {
                    setActiveInvestigationId(f.investigation_id);
                    navigate(engineLabel === 'EvidenceX' ? '/evidencex' : engineLabel === 'Gap Detection' ? '/gaps' : '/verification');
                  }}
                  className="w-full rounded-xl px-3.5 py-3 glass-card hover:border-[var(--border-strong)] transition-colors flex flex-wrap sm:flex-nowrap items-center justify-between gap-3 text-left cursor-pointer"
                >
                  <div className="flex items-center gap-3 min-w-0 flex-1">
                    <div
                      className="w-9 h-9 rounded-xl flex items-center justify-center shrink-0"
                      style={{
                        backgroundColor: sevBg,
                        border: `1px solid ${sevBorder}`,
                        color: sevColor,
                      }}
                    >
                      {severity === 'HIGH' ? <AlertTriangle className="w-4 h-4" /> : <Info className="w-4 h-4" />}
                    </div>
                    <div className="min-w-0">
                      <div className="text-[13px] font-medium truncate">{f.title}</div>
                      <div className="text-[11px] truncate mt-0.5" style={{ color: 'var(--text-muted)' }}>
                        {f.extracted_information}
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    <span
                      className="px-2.5 py-1 rounded-lg text-[11px] font-medium glass-card"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      {engineLabel}
                    </span>
                    <StatusBadge
                      value={severity}
                      label={severity === 'HIGH' ? 'High' : severity === 'MEDIUM' ? 'Medium' : 'Low'}
                    />
                  </div>
                </button>
              );
            })}

            {metrics.findings_requiring_attention.length === 0 && (
              <div className="rounded-xl p-6 text-center glass-card text-xs" style={{ color: 'var(--text-muted)' }}>
                No pending findings requiring attention.
              </div>
            )}
          </div>
        </div>

        <div className="lg:col-span-5 rounded-2xl p-5 tm-surface flex flex-col justify-between">
          <div className="flex items-center justify-between gap-2 mb-3.5">
            <h2 className="text-[15px] font-semibold tracking-tight flex items-center gap-2">
              <Activity className="w-4 h-4" style={{ color: 'var(--accent-primary)' }} />
              System Status
            </h2>
            <StatusBadge
              value={backendHealthy === true ? 'HEALTHY' : backendHealthy === false ? 'OFFLINE' : 'NOT_CHECKED'}
              label={backendHealthy === true ? 'Healthy' : backendHealthy === false ? 'Offline' : 'Not Checked'}
            />
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 flex-1">
            {systemEngines.map((eng) => (
              <button
                key={eng.name}
                type="button"
                onClick={() => navigate(eng.to)}
                className="rounded-xl px-2.5 py-4 glass-card hover:border-[var(--border-strong)] transition-colors flex flex-col items-center justify-center gap-2 cursor-pointer text-center"
              >
                <div className="text-xs font-semibold leading-tight">{eng.name}</div>
                <div className="inline-flex items-center gap-1.5 text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                  <span
                    className="w-2 h-2 rounded-full shrink-0"
                    style={{ backgroundColor: eng.dotColor }}
                  />
                  <span>{eng.status}</span>
                </div>
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Expandable Secondary Analytics & Tables Drawer (Preserves Full Metrics Without Cluttering Above-the-Fold) */}
      <div className="pt-1">
        <button
          type="button"
          onClick={() => setShowMoreAnalytics((v) => !v)}
          className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl text-xs font-medium glass-card hover:border-[var(--border-strong)] cursor-pointer"
          style={{ color: 'var(--text-secondary)' }}
        >
          {showMoreAnalytics ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
          <span>{showMoreAnalytics ? 'Hide Case Analytics & Tables' : 'View Case Analytics, Charts & Evidence Tables'}</span>
        </button>

        {showMoreAnalytics && (
          <Suspense fallback={<div className="h-48 animate-pulse tm-surface rounded-2xl" />}><CaseAnalyticsSection
            metrics={metrics}
            onSelectInvestigation={(invId) => {
              setActiveInvestigationId(invId);
              navigate('/intelligence');
            }}
            onOpenEvidence={(evId) => openEvidenceViewer(evId)}
          /></Suspense>
        )}
      </div>
    </div>
  );
};
