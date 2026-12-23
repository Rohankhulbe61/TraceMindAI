import React, { Suspense, lazy } from 'react';
import { BrowserRouter, Routes, Route, Navigate, Outlet } from 'react-router-dom';
import { Analytics } from '@vercel/analytics/react';
import { ThemeProvider } from './contexts/ThemeContext';
import { AuthProvider, useAuth } from './context/AuthContext';
import { WorkspaceProvider } from './context/WorkspaceContext';
import { Layout } from './components/Layout';
import { QuotaLimitModal } from './components/guest/QuotaLimitModal';
const DashboardPage = lazy(() => import('./pages/DashboardPage').then(m => ({ default: m.DashboardPage })));
const LandingPage = lazy(() => import('./pages/LandingPage').then(m => ({ default: m.LandingPage })));
import {
  AccessDeniedPage,
  ForgotPasswordPage,
  GuestInitPage,
  ResetPasswordPage,
} from './pages/AuthFlowPages';

const InvestigationsPage = lazy(() =>
  import('./pages/InvestigationsPage').then((m) => ({ default: m.InvestigationsPage }))
);
const EvidenceRepositoryPage = lazy(() =>
  import('./pages/EvidenceRepositoryPage').then((m) => ({ default: m.EvidenceRepositoryPage }))
);
const EvidenceIntelligencePage = lazy(() =>
  import('./pages/EvidenceIntelligencePage').then((m) => ({ default: m.EvidenceIntelligencePage }))
);
const FaceSearchPage = lazy(() => import('./pages/FaceSearchPage'));
const CdrAnalysisPage = lazy(() =>
  import('./pages/CdrAnalysisPage').then((m) => ({ default: m.CdrAnalysisPage }))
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
const TranscriptionPage = lazy(() =>
  import('./pages/TranscriptionPage').then(m => ({ default: m.TranscriptionPage }))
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

const AuthLoadingScreen: React.FC = () => (
  <div
    className="min-h-screen flex items-center justify-center p-6"
    style={{ backgroundColor: 'var(--bg-primary)', color: 'var(--text-primary)' }}
  >
    <div className="w-full max-w-md rounded-2xl p-6 glass-standard space-y-3 text-center">
      <div className="h-6 w-40 mx-auto rounded-md glass-skeleton animate-pulse" />
      <div className="h-4 w-56 mx-auto rounded-md glass-skeleton animate-pulse" />
    </div>
  </div>
);

const AuthenticatedShell: React.FC = () => {
  const { status } = useAuth();
  if (status === 'loading') return <AuthLoadingScreen />;
  if (status === 'access_denied' || status === 'guest_expired') {
    return <Navigate to="/access-denied" replace />;
  }
  if (status !== 'authenticated') {
    return <Navigate to="/login" replace />;
  }
  return (
    <WorkspaceProvider>
      <Layout />
    </WorkspaceProvider>
  );
};

const RootEntryRoute: React.FC = () => {
  const { status } = useAuth();
  if (status === 'loading') return <AuthLoadingScreen />;
  if (status === 'access_denied' || status === 'guest_expired') {
    return <AccessDeniedPage />;
  }
  if (status === 'authenticated') {
    return <Navigate to="/dashboard" replace />;
  }
  return <LandingPage />;
};

const LoginRoute: React.FC = () => {
  const { status } = useAuth();
  if (status === 'loading') return <AuthLoadingScreen />;
  if (status === 'authenticated') return <Navigate to="/dashboard" replace />;
  if (status === 'access_denied' || status === 'guest_expired') {
    return <Navigate to="/access-denied" replace />;
  }
  return <LandingPage focusLogin />;
};

const PublicOnlyWrapper: React.FC = () => <Outlet />;

export const AppRoutes: React.FC = () => (
  <Suspense fallback={<PageSkeleton />}>
    <Routes>
      {/* Public Auth & Entry Routes */}
      <Route element={<PublicOnlyWrapper />}>
        <Route path="/login" element={<LoginRoute />} />
        <Route path="/guest" element={<GuestInitPage />} />
        <Route path="/forgot-password" element={<ForgotPasswordPage />} />
        <Route path="/reset-password" element={<ResetPasswordPage />} />
        <Route path="/access-denied" element={<AccessDeniedPage />} />
      </Route>

      {/* Root "/" renders LandingPage when unauthenticated, or redirects to /dashboard when authenticated */}
      <Route path="/" element={<RootEntryRoute />} />

      {/* Protected Workspace Routes */}
      <Route element={<AuthenticatedShell />}>
        <Route path="/dashboard" element={<DashboardPage />} />
        <Route path="/investigations" element={<InvestigationsPage />} />
        <Route path="/evidence" element={<EvidenceRepositoryPage />} />
        <Route path="/transcriptions" element={<TranscriptionPage />} />
        <Route path="/intelligence" element={<EvidenceIntelligencePage />} />
        <Route path="/face-search" element={<FaceSearchPage />} />
        <Route path="/cdr-analysis" element={<CdrAnalysisPage />} />
        <Route path="/chronotrace" element={<ChronoTracePage />} />
        <Route path="/evidencex" element={<EvidenceXPage />} />
        <Route path="/verification" element={<VerificationCentrePage />} />
        <Route path="/gaps" element={<EvidenceGapAnalysisPage />} />
        <Route path="/narrative" element={<NarrativeBuilderPage />} />
        <Route path="/provenance" element={<EvidenceHistoryPage />} />
        <Route path="/reports" element={<ReportsPage />} />
        <Route path="/settings" element={<SettingsPage />} />
      </Route>

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  </Suspense>
);

export function App() {
  return (
    <ThemeProvider>
      <BrowserRouter>
        <AuthProvider>
          <AppRoutes />
          <QuotaLimitModal />
          <Analytics />
        </AuthProvider>
      </BrowserRouter>
    </ThemeProvider>
  );
}

export default App;
