import React, { Suspense, lazy } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { Analytics } from '@vercel/analytics/react';
import { ThemeProvider } from './contexts/ThemeContext';
import { WorkspaceProvider } from './context/WorkspaceContext';
import { Layout } from './components/Layout';
import { DashboardPage } from './pages/DashboardPage';

const InvestigationsPage = lazy(() =>
  import('./pages/InvestigationsPage').then((m) => ({ default: m.InvestigationsPage }))
);
const EvidenceRepositoryPage = lazy(() =>
  import('./pages/EvidenceRepositoryPage').then((m) => ({ default: m.EvidenceRepositoryPage }))
);
const EvidenceIntelligencePage = lazy(() =>
  import('./pages/EvidenceIntelligencePage').then((m) => ({ default: m.EvidenceIntelligencePage }))
);
const ChronoTracePage = lazy(() =>
  import('./pages/ChronoTracePage').then((m) => ({ default: m.ChronoTracePage }))
);
const EvidenceXPage = lazy(() =>
  import('./pages/EvidenceXPage').then((m) => ({ default: m.EvidenceXPage }))
);
const VerificationCentrePage = lazy(() =>
  import('./pages/VerificationCentrePage').then((m) => ({ default: m.VerificationCentrePage }))
);
const ReportsPage = lazy(() =>
  import('./pages/ReportsPage').then((m) => ({ default: m.ReportsPage }))
);
const EvidenceGapAnalysisPage = lazy(() =>
  import('./pages/EvidenceGapAnalysisPage').then((m) => ({ default: m.EvidenceGapAnalysisPage }))
);
const NarrativeBuilderPage = lazy(() =>
  import('./pages/NarrativeBuilderPage').then((m) => ({ default: m.NarrativeBuilderPage }))
);
const EvidenceHistoryPage = lazy(() =>
  import('./pages/EvidenceHistoryPage').then((m) => ({ default: m.EvidenceHistoryPage }))
);
const SettingsPage = lazy(() =>
  import('./pages/SettingsPage').then((m) => ({ default: m.SettingsPage }))
);

const PageSkeleton: React.FC = () => (
  <div className="space-y-4 py-2">
    <div className="h-8 w-56 rounded-md tm-surface animate-pulse" />
    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
      {Array.from({ length: 4 }).map((_, i) => (
        <div key={i} className="h-24 rounded-lg tm-surface animate-pulse" />
      ))}
    </div>
    <div className="h-64 rounded-lg tm-surface animate-pulse" />
  </div>
);

export const AppRoutes: React.FC = () => (
  <Suspense fallback={<PageSkeleton />}>
    <Routes>
      <Route path="/" element={<Layout />}>
        <Route index element={<DashboardPage />} />
        <Route path="investigations" element={<InvestigationsPage />} />
        <Route path="evidence" element={<EvidenceRepositoryPage />} />
        <Route path="intelligence" element={<EvidenceIntelligencePage />} />
        <Route path="chronotrace" element={<ChronoTracePage />} />
        <Route path="evidencex" element={<EvidenceXPage />} />
        <Route path="verification" element={<VerificationCentrePage />} />
        <Route path="gaps" element={<EvidenceGapAnalysisPage />} />
        <Route path="narrative" element={<NarrativeBuilderPage />} />
        <Route path="provenance" element={<EvidenceHistoryPage />} />
        <Route path="reports" element={<ReportsPage />} />
        <Route path="settings" element={<SettingsPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  </Suspense>
);

export function App() {
  return (
    <ThemeProvider>
      <BrowserRouter>
        <WorkspaceProvider>
          <AppRoutes />
          <Analytics />
        </WorkspaceProvider>
      </BrowserRouter>
    </ThemeProvider>
  );
}

export default App;
