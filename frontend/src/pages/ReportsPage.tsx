import React, { useEffect, useState } from 'react';
import { FileDown, FileText, ShieldAlert, CheckCircle2 } from 'lucide-react';
import { api } from '../api/client';
import { useWorkspace } from '../context/WorkspaceContext';
import type { VerificationOverview } from '../types/api';

export const ReportsPage: React.FC = () => {
  const { activeInvestigation, activeInvestigationId, notify } = useWorkspace();
  const [verification, setVerification] = useState<VerificationOverview | null>(null);
  const [outline, setOutline] = useState<string[]>([]);
  const [generating, setGenerating] = useState(false);

  useEffect(() => {
    if (!activeInvestigationId) {
      setVerification(null);
      return;
    }
    let current = true;
    setOutline([]);
    setVerification(null);
    api.getReportOutline(activeInvestigationId).then(res => {
      if (current) setOutline(res.sections || []);
    }).catch(() => { if (current) setOutline([]); });
    api.getVerification(activeInvestigationId).then(res => {
      if (current) setVerification(res);
    }).catch(() => { if (current) setVerification(null); });
    return () => { current = false; };
  }, [activeInvestigationId]);

  const handleDownloadPdf = async () => {
    if (!activeInvestigationId) return;
    setGenerating(true);
    try {
      const blob = await api.downloadReportPdf(activeInvestigationId);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `TraceMind_Report_${activeInvestigationId}.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      notify('success', `Generated PDF investigation dossier for ${activeInvestigationId}.`);
    } catch (err) {
      notify('error', `Report generation failed: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setGenerating(false);
    }
  };

  const allFindings = verification
    ? [
        ...verification.observed_facts,
        ...verification.correlated_findings,
        ...verification.investigative_hypotheses,
      ]
    : [];
  const explained = verification?.observed_facts.filter(f => f.score_breakdown_json?.label === 'explained').length ?? 0;
  const reviewedCount = allFindings.filter((f) => f.review_status !== 'PENDING').length;
  const acceptedCount = allFindings.filter((f) => f.review_status === 'ACCEPTED').length;
  const pendingCount = allFindings.filter((f) => f.review_status === 'PENDING' && f.score_breakdown_json?.label !== 'explained').length;

  return (
    <div className="space-y-6 max-w-4xl">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Investigation Reports</h1>
        <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
          Export the investigation, supporting evidence and human review decisions as a PDF.
        </p>
      </div>

      {!activeInvestigation ? (
        <div className="rounded-lg p-8 text-center text-sm tm-surface" style={{ color: 'var(--text-muted)' }}>
          Select an investigation to generate its PDF report.
        </div>
      ) : (
        <div className="rounded-lg p-6 space-y-5 tm-surface">
          <div className="flex flex-wrap items-start justify-between gap-4 border-b pb-4" style={{ borderColor: 'var(--border-subtle)' }}>
            <div>
              <div className="font-mono text-xs" style={{ color: 'var(--text-muted)' }}>{activeInvestigation.id}</div>
              <h2 className="text-lg font-bold">{activeInvestigation.title}</h2>
              <p className="text-xs mt-1" style={{ color: 'var(--text-secondary)' }}>{activeInvestigation.description}</p>
            </div>
            <button
              onClick={() => void handleDownloadPdf()}
              disabled={generating}
              className="inline-flex items-center gap-2 px-4 py-2.5 rounded-md text-sm font-semibold cursor-pointer disabled:opacity-50 tm-btn-champagne"
            >
              <FileDown className="w-4 h-4" />
              {generating ? 'Generating PDF...' : 'Generate & Download PDF Report'}
            </button>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
            <div className="p-3 rounded tm-elevated">
              <div style={{ color: 'var(--text-secondary)' }}>Evidence Files</div>
              <div className="text-lg font-bold mt-0.5 tabular-nums">{activeInvestigation.evidence_count}</div>
            </div>
            <div className="p-3 rounded tm-elevated">
              <div style={{ color: 'var(--text-secondary)' }}>Analysis summary</div>
              <div className="text-lg font-bold mt-0.5 tabular-nums">{(verification?.observed_facts.length ?? 0) - explained} findings</div>
              <div>{explained} explained by context · {verification?.correlated_findings.length ?? 0} correlations · {verification?.investigative_hypotheses.length ?? 0} {verification?.investigative_hypotheses.length === 1 ? "hypothesis" : "hypotheses"}</div>
            </div>
            <div
              className="p-3 rounded"
              style={{
                backgroundColor: 'var(--status-verified-bg)',
                border: '1px solid var(--status-verified-border)',
              }}
            >
              <div style={{ color: 'var(--status-verified)' }}>Human Verified (Accepted)</div>
              <div className="text-lg font-bold mt-0.5 tabular-nums" style={{ color: 'var(--status-verified)' }}>
                {acceptedCount}
              </div>
              <div>{allFindings.filter(f => f.review_status === 'REJECTED').length} rejected · {allFindings.filter(f => f.review_status === 'INCONCLUSIVE').length} inconclusive</div>
            </div>
            <div
              className="p-3 rounded"
              style={{
                backgroundColor: 'var(--status-warning-bg)',
                border: '1px solid var(--status-warning-border)',
              }}
            >
              <div style={{ color: 'var(--status-warning)' }}>Pending Human Review</div>
              <div className="text-lg font-bold mt-0.5 tabular-nums" style={{ color: 'var(--status-warning)' }}>
                {pendingCount}
              </div>
            </div>
          </div>

          <div className="p-4 rounded-lg tm-elevated space-y-2">
            <div className="flex items-center gap-2 text-sm font-semibold">
              <FileText className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
              Included Report Structure
            </div>
            <ol className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 text-xs list-decimal list-inside" style={{ color: 'var(--text-secondary)' }}>
              {outline.map(title => <li key={title}>{title}</li>)}
              {!outline.length && <li>Report outline unavailable</li>}
            </ol>
          </div>

          <div
            className="p-3.5 rounded-md text-xs flex items-start gap-2.5"
            style={{
              backgroundColor: 'var(--status-warning-bg)',
              border: '1px solid var(--status-warning-border)',
            }}
          >
            <ShieldAlert className="w-4 h-4 shrink-0 mt-0.5" style={{ color: 'var(--status-warning)' }} />
            <div>
              <strong>Reporting Standard:</strong> Generated PDFs explicitly label all AI-assisted outputs as
              decision-support suggestions separate from human-reviewed decisions, and clearly mark synthetic
              demonstration investigations when applicable.
            </div>
          </div>

          {reviewedCount === 0 && allFindings.length > 0 && (
            <div className="flex items-center gap-2 text-xs" style={{ color: 'var(--text-secondary)' }}>
              <CheckCircle2 className="w-4 h-4" />
              Tip: Review findings in the Verification Centre before exporting so human decisions appear in the report.
            </div>
          )}
        </div>
      )}
    </div>
  );
};
