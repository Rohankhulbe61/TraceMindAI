import React, { useCallback, useEffect, useState } from 'react';
import {
  Search,
  Eye,
  Sparkles,
  GitBranch,
  Users,
  CheckCircle2,
  XCircle,
  MessageSquare,
  Network,
} from 'lucide-react';
import { api } from '../api/client';
import { useWorkspace } from '../context/WorkspaceContext';
import { EvidenceGraphCanvas } from '../components/EvidenceGraphCanvas';
import { StatusBadge } from '../components/StatusBadge';
import type {
  ECVEFinding,
  EntityResolutionCandidate,
  GraphClusterInfo,
  GraphEdgeData,
  GraphNodeData,
  NLSearchHit,
  SearchResultItem,
} from '../types/api';

const SAMPLE_NL_QUERIES = [
  'Show transactions not confirmed by email or settlement',
  'Find evidence gaps or missing records',
  'What inconsistencies involve transaction amounts?',
  'Show communications sent after 14:00',
];

export const EvidenceIntelligencePage: React.FC = () => {
  const { activeInvestigationId, userProfile, openEvidenceViewer, notify } = useWorkspace();
  const [graphNodes, setGraphNodes] = useState<GraphNodeData[]>([]);
  const [graphEdges, setGraphEdges] = useState<GraphEdgeData[]>([]);
  const [graphClusters, setGraphClusters] = useState<GraphClusterInfo[]>([]);
  const [syntheticNotice, setSyntheticNotice] = useState<string>('');
  const [correlatedFindings, setCorrelatedFindings] = useState<ECVEFinding[]>([]);
  const [entityCandidates, setEntityCandidates] = useState<EntityResolutionCandidate[]>([]);
  const [entityCounts, setEntityCounts] = useState<Record<string, number>>({});
  const [loading, setLoading] = useState(false);

  const [activeTab, setActiveTab] = useState<'graph' | 'entity-resolution' | 'nl-search'>('graph');
  const [erFilter, setErFilter] = useState('');
  const [erNotes, setErNotes] = useState<Record<string, string>>({});

  const [query, setQuery] = useState('');
  const [searchMode, setSearchMode] = useState<'nl' | 'hybrid' | 'semantic' | 'entity' | 'transaction' | 'email' | 'keyword'>('nl');
  const [searchResults, setSearchResults] = useState<SearchResultItem[] | null>(null);
  const [nlResults, setNlResults] = useState<{ intent: string; hits: NLSearchHit[] } | null>(null);
  const [searching, setSearching] = useState(false);

  const [selectedNode, setSelectedNode] = useState<GraphNodeData | null>(null);
  const [selectedEdge, setSelectedEdge] = useState<GraphEdgeData | null>(null);

  const loadAll = useCallback(async () => {
    if (!activeInvestigationId) {
      setGraphNodes([]);
      setGraphEdges([]);
      setCorrelatedFindings([]);
      setEntityCandidates([]);
      return;
    }
    setLoading(true);
    try {
      const [g, res, cands] = await Promise.all([
        api.getGraph(activeInvestigationId),
        api.getAnalysisResults(activeInvestigationId),
        api.getEntityResolution(activeInvestigationId),
      ]);
      setGraphNodes(g.nodes);
      setGraphEdges(g.edges);
      setGraphClusters(g.clusters || []);
      setSyntheticNotice(g.synthetic_notice || '');
      setCorrelatedFindings(res.correlated_findings);
      setEntityCounts(res.entity_counts);
      setEntityCandidates(cands);
      const draft: Record<string, string> = {};
      cands.forEach((c) => {
        draft[c.id] = c.reviewer_notes || '';
      });
      setErNotes(draft);
    } catch (err) {
      notify('error', `Failed to load intelligence data: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setLoading(false);
    }
  }, [activeInvestigationId, notify]);

  useEffect(() => {
    setSelectedNode(null);
    setSelectedEdge(null);
    setSearchResults(null);
    setNlResults(null);
    void loadAll();
  }, [loadAll]);

  const runSearch = async (textToSearch: string, modeOverride?: typeof searchMode) => {
    const q = textToSearch.trim();
    const effMode = modeOverride || searchMode;
    if (!activeInvestigationId || !q) return;
    setSearching(true);
    try {
      if (effMode === 'nl') {
        const res = await api.nlSearch(activeInvestigationId, q);
        setSearchResults(null);
        setNlResults({ intent: res.interpreted_intent, hits: res.results });
        setActiveTab('nl-search');
      } else {
        const res = await api.searchEvidence(activeInvestigationId, q, effMode);
        setNlResults(null);
        setSearchResults(res.results);
      }
    } catch (err) {
      notify('error', `Search failed: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setSearching(false);
    }
  };

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    await runSearch(query);
  };

  const handleReviewCandidate = async (candidateId: string, status: 'CONFIRMED' | 'REJECTED' | 'PENDING') => {
    try {
      await api.reviewEntityResolution(candidateId, {
        verification_status: status,
        reviewer_notes: erNotes[candidateId] || '',
        reviewer: userProfile?.display_name || 'Lead Investigator',
      });
      notify('success', `Entity candidate ${candidateId} marked ${status}. Separate identities remain preserved until confirmed.`);
      await loadAll();
    } catch (err) {
      notify('error', `Entity review failed: ${err instanceof Error ? err.message : 'Error'}`);
    }
  };

  const filteredCandidates = entityCandidates.filter((c) => !erFilter || c.verification_status === erFilter);
  const pendingErCount = entityCandidates.filter((c) => c.verification_status === 'PENDING').length;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">TraceMind Core — Evidence Intelligence</h1>
          <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
            Natural-language & hybrid search, hierarchical entity relationship graph, and cross-source entity resolution.
          </p>
        </div>

        <div className="flex flex-wrap gap-1.5">
          <button
            type="button"
            onClick={() => setActiveTab('graph')}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-semibold cursor-pointer"
            style={
              activeTab === 'graph'
                ? { backgroundColor: 'var(--accent-primary)', color: 'var(--accent-primary-contrast)' }
                : { backgroundColor: 'var(--bg-surface)', color: 'var(--text-secondary)', border: '1px solid var(--border-subtle)' }
            }
          >
            <Network className="w-3.5 h-3.5" />
            Relationship Graph
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('entity-resolution')}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-semibold cursor-pointer"
            style={
              activeTab === 'entity-resolution'
                ? { backgroundColor: 'var(--accent-primary)', color: 'var(--accent-primary-contrast)' }
                : { backgroundColor: 'var(--bg-surface)', color: 'var(--text-secondary)', border: '1px solid var(--border-subtle)' }
            }
          >
            <Users className="w-3.5 h-3.5" />
            Entity Resolution ({pendingErCount} pending / {entityCandidates.length})
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('nl-search')}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-semibold cursor-pointer"
            style={
              activeTab === 'nl-search'
                ? { backgroundColor: 'var(--accent-primary)', color: 'var(--accent-primary-contrast)' }
                : { backgroundColor: 'var(--bg-surface)', color: 'var(--text-secondary)', border: '1px solid var(--border-subtle)' }
            }
          >
            <MessageSquare className="w-3.5 h-3.5" />
            Natural Language Search
          </button>
        </div>
      </div>

      {/* Unified Multi-mode + Natural Language Search Bar */}
      <form onSubmit={handleSearch} className="rounded-lg p-3.5 sm:p-4 space-y-2.5 tm-surface">
        <div className="flex flex-col sm:flex-row flex-wrap sm:items-center gap-2.5 sm:gap-3">
          <div className="relative flex-1 min-w-0 sm:min-w-[240px]">
            <Search className="w-4 h-4 absolute left-3 top-3 sm:top-2.5" style={{ color: 'var(--text-muted)' }} />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Ask in natural language (e.g. 'Show unconfirmed transactions') or search TXN/email/IP..."
              className="w-full pl-9 pr-3 py-2 text-sm rounded-md tm-input tm-touch"
            />
          </div>
          <select
            value={searchMode}
            onChange={(e) => setSearchMode(e.target.value as typeof searchMode)}
            className="px-3 py-2 text-sm rounded-md tm-input tm-touch"
            aria-label="Search mode"
          >
            <option value="nl">Natural Language Query</option>
            <option value="hybrid">Hybrid (Semantic + Entity)</option>
            <option value="semantic">Semantic Search</option>
            <option value="entity">By Entity</option>
            <option value="transaction">By Transaction ID</option>
            <option value="email">By Email Address</option>
            <option value="keyword">By Exact Keyword</option>
          </select>
          <button
            type="submit"
            disabled={!activeInvestigationId || searching || !query.trim()}
            className="px-4 py-2 rounded-md text-sm font-semibold tm-touch cursor-pointer disabled:opacity-50"
            style={{ backgroundColor: 'var(--accent-secondary)', color: 'var(--accent-secondary-contrast)' }}
          >
            {searching ? 'Searching...' : 'Search Investigation'}
          </button>
          {(searchResults !== null || nlResults !== null) && (
            <button
              type="button"
              onClick={() => {
                setSearchResults(null);
                setNlResults(null);
                setQuery('');
              }}
              className="text-xs underline cursor-pointer"
              style={{ color: 'var(--text-secondary)' }}
            >
              Clear
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
          <span style={{ color: 'var(--text-muted)' }}>Quick NL queries:</span>
          {SAMPLE_NL_QUERIES.map((sq) => (
            <button
              key={sq}
              type="button"
              onClick={() => {
                setQuery(sq);
                setSearchMode('nl');
                void runSearch(sq, 'nl');
              }}
              className="px-2 py-0.5 rounded tm-elevated hover:opacity-90 cursor-pointer"
              style={{ color: 'var(--text-secondary)' }}
            >
              {sq}
            </button>
          ))}
        </div>
      </form>

      {/* Hybrid / Structured Search Results */}
      {searchResults !== null && (
        <div className="rounded-lg p-4 space-y-3 tm-surface">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold flex items-center gap-2">
              <Sparkles className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
              Search Results ({searchResults.length})
            </h2>
            <span className="text-xs" style={{ color: 'var(--text-muted)' }}>Mode: {searchMode}</span>
          </div>
          {searchResults.length === 0 ? (
            <p className="text-xs py-4" style={{ color: 'var(--text-muted)' }}>No matching records found for "{query}".</p>
          ) : (
            <div className="space-y-2.5 max-h-72 overflow-y-auto">
              {searchResults.map((r) => (
                <div key={r.record_id} className="p-3 rounded tm-elevated flex flex-wrap justify-between gap-3">
                  <div className="space-y-1 flex-1 min-w-[240px]">
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <span className="font-semibold">{r.source_filename}</span>
                      <span style={{ color: 'var(--text-secondary)' }}>({r.page_or_row})</span>
                      {r.timestamp_raw && <span className="font-mono" style={{ color: 'var(--text-muted)' }}>{r.timestamp_raw}</span>}
                      <span
                        className="px-2 py-0.5 rounded font-mono"
                        style={{
                          backgroundColor: 'var(--status-verified-bg)',
                          color: 'var(--status-verified)',
                          border: '1px solid var(--status-verified-border)',
                        }}
                      >
                        Score: {r.similarity_score.toFixed(2)}
                      </span>
                    </div>
                    <p className="text-xs" style={{ color: 'var(--text-primary)' }}>{r.content}</p>
                    <p className="text-[11px]" style={{ color: 'var(--text-muted)' }}>Match basis: {r.match_reason}</p>
                  </div>
                  <button
                    onClick={() => openEvidenceViewer(r.evidence_id, r.page_or_row, r.record_id)}
                    className="self-start inline-flex items-center gap-1 px-2.5 py-1.5 rounded text-xs font-medium tm-surface cursor-pointer"
                  >
                    <Eye className="w-3.5 h-3.5" />
                    View Source
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Extracted Entity Summary Pills */}
      {Object.keys(entityCounts).length > 0 && (
        <div className="flex flex-wrap gap-2">
          {Object.entries(entityCounts).map(([etype, count]) => (
            <div key={etype} className="rounded-md px-3 py-1.5 text-xs flex items-center gap-2 tm-surface">
              <span className="font-medium" style={{ color: 'var(--text-secondary)' }}>{etype.replace(/_/g, ' ')}:</span>
              <span className="font-bold tabular-nums">{count}</span>
            </div>
          ))}
        </div>
      )}

      {/* TAB 1: Redesigned Hierarchical Graph + Inspector */}
      {activeTab === 'graph' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          <div className="lg:col-span-8">
            <EvidenceGraphCanvas
              investigationId={activeInvestigationId || ''}
              rawNodes={graphNodes}
              rawEdges={graphEdges}
              clusters={graphClusters}
              syntheticNotice={syntheticNotice}
              loading={loading}
              selectedNodeId={selectedNode?.id}
              selectedEdgeId={selectedEdge?.id}
              onSelectNode={setSelectedNode}
              onSelectEdge={setSelectedEdge}
            />
          </div>

          <div className="lg:col-span-4 rounded-lg p-4 flex flex-col max-h-[650px] overflow-y-auto tm-surface">
            <h2 className="text-sm font-semibold border-b pb-2 mb-3" style={{ borderColor: 'var(--border-subtle)' }}>
              Graph Selection Inspector
            </h2>

            {!selectedNode && !selectedEdge && (
              <p className="text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                Click any <strong>node</strong> (Evidence file, Person, Email, Account, Transaction, IP, Event, or{' '}
                <strong>Missing evidence gap placeholder</strong>) or <strong>edge</strong> to inspect source records,
                matching methodology, and verification status. Use <strong>Focused Core</strong> or{' '}
                <strong>Clustered</strong> view to keep dense evidence readable.
              </p>
            )}

            {selectedNode && (
              <div className="space-y-3 text-xs">
                <div>
                  <span className="text-[11px] uppercase tracking-wider font-semibold" style={{ color: 'var(--accent-secondary)' }}>
                    {selectedNode.category}
                  </span>
                  <h3 className="text-base font-bold break-all mt-0.5">{selectedNode.label}</h3>
                </div>

                {selectedNode.category === 'Missing evidence' && (
                  <div
                    className="p-3 rounded space-y-1.5"
                    style={{
                      backgroundColor: 'var(--status-danger-bg)',
                      border: '1px dashed var(--status-danger-border)',
                    }}
                  >
                    <div className="font-semibold">Placeholder Node (Not an uploaded file)</div>
                    <div><strong>Gap ID:</strong> {String(selectedNode.data.gap_id || '')}</div>
                    <div><strong>Category:</strong> {String(selectedNode.data.gap_category || '')}</div>
                    <div><strong>Status:</strong> {String(selectedNode.data.resolution_status || '')}</div>
                    <p style={{ color: 'var(--text-secondary)' }}>{String(selectedNode.data.description || '')}</p>
                  </div>
                )}

                {Boolean(selectedNode.data.evidence_id) && (
                  <button
                    onClick={() => openEvidenceViewer(String(selectedNode.data.evidence_id))}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded font-medium cursor-pointer"
                    style={{ backgroundColor: 'var(--accent-primary)', color: 'var(--accent-primary-contrast)' }}
                  >
                    <Eye className="w-3.5 h-3.5" />
                    Open Original Evidence
                  </button>
                )}

                {Array.isArray(selectedNode.data.mentions) && (
                  <div className="space-y-2">
                    <div className="font-semibold" style={{ color: 'var(--text-secondary)' }}>
                      Supporting Mentions ({(selectedNode.data.mentions as unknown[]).length})
                    </div>
                    {(selectedNode.data.mentions as Array<Record<string, string>>).map((m, idx) => (
                      <div key={idx} className="p-2.5 rounded tm-elevated space-y-1">
                        <div className="flex items-center justify-between font-semibold">
                          <span>{m.source_filename} ({m.location})</span>
                          <button
                            onClick={() => openEvidenceViewer(m.evidence_id, m.location, m.record_id)}
                            className="hover:underline cursor-pointer"
                            style={{ color: 'var(--accent-secondary)' }}
                          >
                            Inspect
                          </button>
                        </div>
                        <p style={{ color: 'var(--text-secondary)' }}>{m.excerpt}</p>
                      </div>
                    ))}
                  </div>
                )}

                {selectedNode.category === 'Event' && Boolean(selectedNode.data.description) && (
                  <div className="p-2.5 rounded tm-elevated space-y-1">
                    <div className="font-semibold">
                      {String(selectedNode.data.source_filename)} ({String(selectedNode.data.location)})
                    </div>
                    <p style={{ color: 'var(--text-secondary)' }}>{String(selectedNode.data.description)}</p>
                  </div>
                )}
              </div>
            )}

            {selectedEdge && (
              <div className="space-y-3 text-xs">
                <div>
                  <span className="text-[11px] uppercase tracking-wider font-semibold" style={{ color: 'var(--accent-primary)' }}>
                    Relationship Edge
                  </span>
                  <h3 className="text-base font-bold mt-0.5">
                    {selectedEdge.data.relationship_type || selectedEdge.category}
                  </h3>
                </div>
                <div className="p-2.5 rounded tm-elevated space-y-1">
                  <div><strong>Matching Method:</strong> {selectedEdge.data.matching_method || 'N/A'}</div>
                  {selectedEdge.data.similarity_score !== undefined && selectedEdge.data.similarity_score !== null && (
                    <div>
                      <strong>Algorithmic Similarity:</strong>{' '}
                      <span className="font-mono">{selectedEdge.data.similarity_score.toFixed(3)}</span>
                      <span className="block text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        (Measures cross-record signal overlap, not probability of truth.)
                      </span>
                    </div>
                  )}
                  <div className="pt-1 flex items-center gap-2">
                    <strong>Status:</strong> <StatusBadge value={selectedEdge.data.review_status || 'PENDING'} />
                  </div>
                </div>

                {selectedEdge.data.supporting_evidence && selectedEdge.data.supporting_evidence.length > 0 && (
                  <div className="space-y-2">
                    <div className="font-semibold" style={{ color: 'var(--text-secondary)' }}>Supporting Evidence Sources</div>
                    {selectedEdge.data.supporting_evidence.map((sr, i) => (
                      <div key={i} className="p-2.5 rounded tm-elevated space-y-1">
                        <div className="flex items-center justify-between font-semibold">
                          <span>{sr.source_filename} ({sr.location})</span>
                          <button
                            onClick={() => openEvidenceViewer(sr.evidence_id, sr.location, sr.record_id)}
                            className="hover:underline cursor-pointer"
                            style={{ color: 'var(--accent-secondary)' }}
                          >
                            Open Source
                          </button>
                        </div>
                        <p style={{ color: 'var(--text-secondary)' }}>{sr.excerpt}</p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 2: Intelligent Cross-Source Entity Resolution */}
      {activeTab === 'entity-resolution' && (
        <div className="rounded-lg p-5 space-y-4 tm-surface">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-sm font-semibold flex items-center gap-2">
                <Users className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
                Cross-Source Entity Resolution Candidates ({filteredCandidates.length})
              </h2>
              <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
                Identifies potentially related identities across emails, chats, logs, transactions, and documents. Separate identities are preserved until explicitly confirmed by an investigator.
              </p>
            </div>
            <select
              value={erFilter}
              onChange={(e) => setErFilter(e.target.value)}
              className="px-2.5 py-1.5 text-xs rounded tm-input"
              aria-label="Filter entity candidates"
            >
              <option value="">All Statuses</option>
              <option value="PENDING">Pending Review</option>
              <option value="CONFIRMED">Confirmed Match</option>
              <option value="REJECTED">Rejected (Distinct)</option>
            </select>
          </div>

          {filteredCandidates.length === 0 ? (
            <p className="text-xs py-6 text-center" style={{ color: 'var(--text-muted)' }}>
              No entity resolution candidates found for the current filter.
            </p>
          ) : (
            <div className="space-y-3">
              {filteredCandidates.map((c) => (
                <div key={c.id} className="p-4 rounded-lg tm-elevated space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2 text-sm font-semibold">
                      <span className="px-2 py-0.5 rounded tm-surface">{c.entity_a_value} <small className="opacity-70">({c.entity_a_type})</small></span>
                      <span style={{ color: 'var(--accent-secondary)' }}>↔</span>
                      <span className="px-2 py-0.5 rounded tm-surface">{c.entity_b_value} <small className="opacity-70">({c.entity_b_type})</small></span>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-mono px-2 py-0.5 rounded tm-surface">
                        Similarity: {c.similarity_score.toFixed(2)}
                      </span>
                      <StatusBadge value={c.uncertainty} />
                      <StatusBadge value={c.verification_status} />
                    </div>
                  </div>

                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
                    <div>
                      <div className="font-semibold" style={{ color: 'var(--text-secondary)' }}>Methodology & Attributes</div>
                      <p className="mt-0.5">{c.matching_methodology}</p>
                      <div className="flex flex-wrap gap-1.5 mt-1.5">
                        {c.matching_attributes_json.map((attr, idx) => (
                          <span key={idx} className="px-2 py-0.5 rounded text-[11px] tm-surface">{attr}</span>
                        ))}
                      </div>
                    </div>
                    <div>
                      <div className="font-semibold" style={{ color: 'var(--text-secondary)' }}>Source Records ({c.source_records_json.length})</div>
                      <div className="flex flex-wrap gap-2 mt-1">
                        {c.source_records_json.map((sr, i) => (
                          <button
                            key={i}
                            type="button"
                            onClick={() => openEvidenceViewer(sr.evidence_id, sr.location, sr.record_id)}
                            className="px-2 py-1 rounded tm-surface hover:underline cursor-pointer text-[11px]"
                            style={{ color: 'var(--accent-secondary)' }}
                          >
                            {sr.source_filename} ({sr.location})
                          </button>
                        ))}
                      </div>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2 pt-2 border-t" style={{ borderColor: 'var(--border-subtle)' }}>
                    <input
                      type="text"
                      value={erNotes[c.id] || ''}
                      onChange={(e) => setErNotes((prev) => ({ ...prev, [c.id]: e.target.value }))}
                      placeholder="Reviewer notes on why entities match or remain distinct..."
                      className="flex-1 min-w-[200px] px-2.5 py-1.5 text-xs rounded tm-input"
                    />
                    <button
                      type="button"
                      onClick={() => handleReviewCandidate(c.id, 'CONFIRMED')}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded text-xs font-semibold cursor-pointer"
                      style={{
                        backgroundColor: 'var(--status-verified-bg)',
                        color: 'var(--status-verified)',
                        border: '1px solid var(--status-verified-border)',
                      }}
                    >
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      Confirm Identity Link
                    </button>
                    <button
                      type="button"
                      onClick={() => handleReviewCandidate(c.id, 'REJECTED')}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded text-xs font-semibold cursor-pointer"
                      style={{
                        backgroundColor: 'var(--status-danger-bg)',
                        color: 'var(--status-danger)',
                        border: '1px solid var(--status-danger-border)',
                      }}
                    >
                      <XCircle className="w-3.5 h-3.5" />
                      Reject (Keep Distinct)
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* TAB 3: Natural Language Investigation Search Results */}
      {activeTab === 'nl-search' && (
        <div className="rounded-lg p-5 space-y-3 tm-surface">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold flex items-center gap-2">
                <MessageSquare className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
                Natural Language Investigation Search
              </h2>
              <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
                {nlResults
                  ? `Interpreted intent: ${nlResults.intent} (${nlResults.hits.length} results)`
                  : 'Enter a forensic question above or click a sample query to search across evidence records, timeline events, gaps, and entity links.'}
              </p>
            </div>
          </div>

          {nlResults && (
            <div className="space-y-2.5">
              {nlResults.hits.length === 0 ? (
                <p className="text-xs py-6 text-center" style={{ color: 'var(--text-muted)' }}>
                  No matching evidence, timeline events, or gaps matched your query.
                </p>
              ) : (
                nlResults.hits.map((h) => (
                  <div key={`${h.result_type}-${h.id}`} className="p-3.5 rounded-lg tm-elevated flex flex-wrap justify-between gap-3">
                    <div className="space-y-1 flex-1 min-w-[240px]">
                      <div className="flex flex-wrap items-center gap-2 text-xs">
                        <StatusBadge value={h.result_type} />
                        <span className="font-semibold">{h.title}</span>
                        <span className="font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                          Score: {h.relevance_score.toFixed(2)}
                        </span>
                      </div>
                      <p className="text-xs">{h.excerpt}</p>
                      <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        Source: {h.source_filename} ({h.location}) {h.timestamp ? `| ${h.timestamp}` : ''} — {h.match_reason}
                      </div>
                    </div>
                    {h.evidence_id && (
                      <button
                        type="button"
                        onClick={() => openEvidenceViewer(h.evidence_id, h.location, h.record_id)}
                        className="self-start inline-flex items-center gap-1 px-2.5 py-1.5 rounded text-xs font-medium tm-surface cursor-pointer"
                      >
                        <Eye className="w-3.5 h-3.5" />
                        Inspect Source
                      </button>
                    )}
                  </div>
                ))
              )}
            </div>
          )}
        </div>
      )}

      {/* Correlated Records Table */}
      <div className="rounded-lg p-5 tm-surface">
        <h2 className="text-sm font-semibold flex items-center gap-2 mb-3">
          <GitBranch className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
          Cross-Source Related Record Discovery ({correlatedFindings.length})
        </h2>
        <div className="space-y-2.5">
          {correlatedFindings.map((f) => (
            <div key={f.id} className="p-3.5 rounded-lg tm-elevated space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-xs" style={{ color: 'var(--text-muted)' }}>{f.id}</span>
                  <span className="text-sm font-semibold">{f.title}</span>
                </div>
                <div className="flex items-center gap-2">
                  {f.algorithmic_score !== null && (
                    <span
                      className="text-xs font-mono px-2 py-0.5 rounded"
                      style={{
                        backgroundColor: 'var(--status-info-bg)',
                        color: 'var(--status-info)',
                        border: '1px solid var(--status-info-border)',
                      }}
                    >
                      S = {f.algorithmic_score.toFixed(2)}
                    </span>
                  )}
                  <StatusBadge value={f.review_status} />
                </div>
              </div>
              <p className="text-xs" style={{ color: 'var(--text-secondary)' }}>{f.extracted_information}</p>
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                <span>Methodology: {f.matching_methodology}</span>
                <div className="flex flex-wrap gap-3">
                  {f.supporting_records_json.map((sr, i) => (
                    <button
                      key={i}
                      onClick={() => openEvidenceViewer(sr.evidence_id, sr.location, sr.record_id)}
                      className="hover:underline font-medium cursor-pointer"
                      style={{ color: 'var(--accent-secondary)' }}
                    >
                      Inspect {sr.source_filename} ({sr.location})
                    </button>
                  ))}
                </div>
              </div>
            </div>
          ))}
          {correlatedFindings.length === 0 && (
            <p className="text-xs py-4 text-center" style={{ color: 'var(--text-muted)' }}>
              No cross-source correlations discovered yet. Run AI analysis on uploaded evidence.
            </p>
          )}
        </div>
      </div>
    </div>
  );
};
