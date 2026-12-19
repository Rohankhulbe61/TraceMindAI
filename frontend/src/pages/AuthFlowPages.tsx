import { Captcha } from '../components/auth/Captcha';
import { isCaptchaEnabled } from '../components/auth/captchaUtils';
import React, { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Fingerprint,
  KeyRound,
  Lock,
  Mail,
  RefreshCw,
  ShieldAlert,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';

const AuthShell: React.FC<{
  title: string;
  subtitle: string;
  children: React.ReactNode;
}> = ({ title, subtitle, children }) => (
  <div
    className="min-h-screen flex items-center justify-center p-4 sm:p-6"
    style={{ backgroundColor: 'var(--bg-primary)', color: 'var(--text-primary)' }}
  >
    <div className="w-full max-w-md rounded-2xl p-6 sm:p-7 glass-standard space-y-5">
      <div className="flex items-center gap-3">
        <div className="w-10 h-10 rounded-xl flex items-center justify-center shrink-0 tm-icon-tile-warm">
          <Fingerprint className="w-5 h-5" style={{ color: 'var(--accent-primary)' }} />
        </div>
        <div>
          <h1 className="text-lg font-semibold tracking-tight">{title}</h1>
          <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
            {subtitle}
          </p>
        </div>
      </div>
      {children}
    </div>
  </div>
);

export const GuestInitPage: React.FC = () => {
  const { status, continueAsGuest, isConfigured } = useAuth();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [captchaToken, setCaptchaToken] = useState<string>();
  const [challenge, setChallenge] = useState(0);
  const needsChallenge = isCaptchaEnabled();

  const runInit = async (token?: string) => {
    setError(null);
    setRetrying(true);
    try {
      const res = await continueAsGuest(token);
      if (res.ok) {
        navigate('/dashboard', { replace: true });
      } else {
        setCaptchaToken(undefined);
        setChallenge((n) => n + 1);
        setError(res.error || 'Could not initialize guest workspace.');
      }
    } finally {
      setRetrying(false);
    }
  };

  useEffect(() => {
    if (status === 'authenticated') {
      navigate('/dashboard', { replace: true });
      return;
    }
    // Only auto-start anonymous signup when no interactive CAPTCHA challenge is required.
    if (status === 'unauthenticated' && isConfigured && !needsChallenge) {
      void runInit();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status, isConfigured, needsChallenge]);

  return (
    <AuthShell
      title="Initializing Guest Workspace"
      subtitle="Provisioning an isolated temporary forensic workspace"
    >
      {needsChallenge && status === 'unauthenticated' ? (
        <div className="space-y-4">
          <p className="text-xs" style={{ color: 'var(--text-secondary)' }}>
            Complete the verification check to start an isolated temporary guest workspace.
          </p>
          <Captcha key={challenge} onChange={setCaptchaToken} />
          {error && (
            <div
              className="rounded-xl p-3.5 text-xs flex items-start gap-2.5"
              style={{
                backgroundColor: 'var(--status-critical-bg)',
                border: '1px solid var(--status-critical-border)',
                color: 'var(--status-critical)',
              }}
            >
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}
          <div className="flex gap-2.5">
            <button
              type="button"
              onClick={() => void runInit(captchaToken)}
              disabled={retrying || !isConfigured}
              className="flex-1 inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl text-xs font-semibold tm-btn-champagne cursor-pointer disabled:opacity-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${retrying ? 'animate-spin' : ''}`} />
              Continue as Guest
            </button>
            <Link
              to="/"
              className="inline-flex items-center justify-center gap-1.5 px-4 py-2.5 rounded-xl text-xs font-medium tm-btn-glass"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              Back
            </Link>
          </div>
        </div>
      ) : error ? (
        <div className="space-y-4">
          <div
            className="rounded-xl p-3.5 text-xs flex items-start gap-2.5"
            style={{
              backgroundColor: 'var(--status-critical-bg)',
              border: '1px solid var(--status-critical-border)',
              color: 'var(--status-critical)',
            }}
          >
            <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
            <span>{error}</span>
          </div>
          <div className="flex gap-2.5">
            <button
              type="button"
              onClick={() => void runInit(captchaToken)}
              disabled={retrying || !isConfigured}
              className="flex-1 inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl text-xs font-semibold tm-btn-champagne cursor-pointer disabled:opacity-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${retrying ? 'animate-spin' : ''}`} />
              Retry Guest Access
            </button>
            <Link
              to="/"
              className="inline-flex items-center justify-center gap-1.5 px-4 py-2.5 rounded-xl text-xs font-medium tm-btn-glass"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              Back
            </Link>
          </div>
        </div>
      ) : (
        <div className="py-4 flex flex-col items-center text-center gap-3">
          <RefreshCw className="w-6 h-6 animate-spin" style={{ color: 'var(--accent-primary)' }} />
          <p className="text-xs" style={{ color: 'var(--text-secondary)' }}>
            Creating your private anonymous session and verifying backend quotas...
          </p>
        </div>
      )}
    </AuthShell>
  );
};

export const ForgotPasswordPage: React.FC = () => {
  const [captchaToken, setCaptchaToken] = useState<string>();
  const [challenge, setChallenge] = useState(0);
  const { sendPasswordReset, isConfigured } = useAuth();
  const [email, setEmail] = useState('');
  const [loading, setLoading] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!email.trim()) {
      setError('Enter your investigator email address.');
      return;
    }
    setError(null);
    setLoading(true);
    try {
      const res = await sendPasswordReset(email, captchaToken);
      if (!res.ok) {
        setCaptchaToken(undefined);
        setChallenge((n) => n + 1);
        setError(res.error || 'Failed to send password reset email.');
        return;
      }
      setSent(true);
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthShell
      title="Password Recovery"
      subtitle="Request a password reset link for an approved investigator account"
    >
      {sent ? (
        <div className="space-y-4">
          <div
            className="rounded-xl p-3.5 text-xs flex items-start gap-2.5"
            style={{
              backgroundColor: 'var(--status-verified-bg)',
              border: '1px solid var(--status-verified-border)',
              color: 'var(--status-verified)',
            }}
          >
            <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" />
            <span>
              If an account exists for <strong>{email}</strong>, a recovery email has been sent with a
              link to reset your password.
            </span>
          </div>
          <Link
            to="/login"
            className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl text-xs font-semibold tm-btn-glass"
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            Return to Sign In
          </Link>
        </div>
      ) : (
        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
          <Captcha key={challenge} onChange={setCaptchaToken} />
          {error && (
            <div
              className="rounded-xl p-3 text-xs flex items-start gap-2"
              style={{
                backgroundColor: 'var(--status-critical-bg)',
                border: '1px solid var(--status-critical-border)',
                color: 'var(--status-critical)',
              }}
            >
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}

          <div>
            <label htmlFor="reset-email" className="block text-xs font-medium mb-1.5">
              Investigator Email Address
            </label>
            <div className="relative">
              <Mail
                className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
                style={{ color: 'var(--text-muted)' }}
              />
              <input
                id="reset-email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="investigator@tracemind.example"
                className="w-full pl-9 pr-3 py-2.5 rounded-xl text-sm tm-input"
              />
            </div>
          </div>

          <button
            type="submit"
            disabled={loading || !isConfigured}
            className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl text-xs font-semibold tm-btn-champagne cursor-pointer disabled:opacity-50"
          >
            {loading ? 'Sending Reset Link...' : 'Send Password Reset Link'}
          </button>

          <Link
            to="/login"
            className="inline-flex items-center gap-1.5 text-xs hover:underline"
            style={{ color: 'var(--text-secondary)' }}
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            Back to Sign In
          </Link>
        </form>
      )}
    </AuthShell>
  );
};

export const ResetPasswordPage: React.FC = () => {
  const { updatePassword, isConfigured } = useAuth();
  const navigate = useNavigate();
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [loading, setLoading] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (password.length < 8) {
      setError('Password must be at least 8 characters long.');
      return;
    }
    if (password !== confirm) {
      setError('Passwords do not match.');
      return;
    }
    setError(null);
    setLoading(true);
    try {
      const res = await updatePassword(password);
      if (!res.ok) {
        setError(res.error || 'Could not update password. Open the recovery link from your email again.');
        return;
      }
      setDone(true);
      setTimeout(() => navigate('/dashboard', { replace: true }), 1500);
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthShell
      title="Set New Password"
      subtitle="Update your permanent TraceMind AI investigator password"
    >
      {done ? (
        <div
          className="rounded-xl p-3.5 text-xs flex items-start gap-2.5"
          style={{
            backgroundColor: 'var(--status-verified-bg)',
            border: '1px solid var(--status-verified-border)',
            color: 'var(--status-verified)',
          }}
        >
          <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" />
          <span>Password updated successfully. Redirecting to workspace...</span>
        </div>
      ) : (
        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
          {error && (
            <div
              className="rounded-xl p-3 text-xs flex items-start gap-2"
              style={{
                backgroundColor: 'var(--status-critical-bg)',
                border: '1px solid var(--status-critical-border)',
                color: 'var(--status-critical)',
              }}
            >
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}

          <div>
            <label htmlFor="new-password" className="block text-xs font-medium mb-1.5">
              New Password
            </label>
            <div className="relative">
              <KeyRound
                className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
                style={{ color: 'var(--text-muted)' }}
              />
              <input
                id="new-password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Minimum 8 characters"
                className="w-full pl-9 pr-3 py-2.5 rounded-xl text-sm tm-input"
              />
            </div>
          </div>

          <div>
            <label htmlFor="confirm-password" className="block text-xs font-medium mb-1.5">
              Confirm New Password
            </label>
            <div className="relative">
              <Lock
                className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
                style={{ color: 'var(--text-muted)' }}
              />
              <input
                id="confirm-password"
                type="password"
                value={confirm}
                onChange={(e) => setConfirm(e.target.value)}
                placeholder="Re-enter new password"
                className="w-full pl-9 pr-3 py-2.5 rounded-xl text-sm tm-input"
              />
            </div>
          </div>

          <button
            type="submit"
            disabled={loading || !isConfigured}
            className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl text-xs font-semibold tm-btn-champagne cursor-pointer disabled:opacity-50"
          >
            {loading ? 'Updating Password...' : 'Save New Password'}
          </button>
        </form>
      )}
    </AuthShell>
  );
};

export const AccessDeniedPage: React.FC = () => {
  const { authError, signOut, continueAsGuest, status } = useAuth();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);

  const isExpired = status === 'guest_expired' || authError?.code === 'GUEST_WORKSPACE_EXPIRED';

  const handleGuest = async () => {
    setBusy(true);
    try {
      await signOut();
      const res = await continueAsGuest();
      if (res.ok) navigate('/dashboard', { replace: true });
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthShell
      title={isExpired ? 'Guest Workspace Expired' : 'Access Not Authorized'}
      subtitle={
        isExpired
          ? 'Your 24-hour temporary guest workspace has ended'
          : 'This account is not on the approved investigator allowlist'
      }
    >
      <div
        className="rounded-xl p-3.5 text-xs flex items-start gap-2.5"
        style={{
          backgroundColor: 'var(--status-warning-bg)',
          border: '1px solid var(--status-warning-border)',
          color: 'var(--status-warning)',
        }}
      >
        <ShieldAlert className="w-4 h-4 shrink-0 mt-0.5" />
        <span className="leading-relaxed">
          {authError?.message ||
            'Permanent investigator workspaces are restricted to approved team accounts. Evaluators can continue with a temporary Guest Workspace.'}
        </span>
      </div>

      <div className="flex flex-col sm:flex-row gap-2.5">
        <button
          type="button"
          onClick={() => void handleGuest()}
          disabled={busy}
          className="flex-1 inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl text-xs font-semibold tm-btn-champagne cursor-pointer disabled:opacity-50"
        >
          {isExpired ? 'Start New Guest Session' : 'Continue as Guest'}
        </button>
        <button
          type="button"
          onClick={() => {
            void signOut().then(() => navigate('/login', { replace: true }));
          }}
          className="inline-flex items-center justify-center gap-1.5 px-4 py-2.5 rounded-xl text-xs font-medium tm-btn-glass cursor-pointer"
        >
          Sign Out
        </button>
      </div>
    </AuthShell>
  );
};
