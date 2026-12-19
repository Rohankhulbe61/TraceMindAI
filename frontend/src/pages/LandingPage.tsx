import { Captcha } from '../components/auth/Captcha';
import React, { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { motion, useReducedMotion } from 'framer-motion';
import {
  AlertTriangle,
  ArrowRight,
  Compass,
  Eye,
  EyeOff,
  Fingerprint,
  Lock,
  Mail,
  Moon,
  RefreshCw,
  ShieldCheck,
  Sun,
} from 'lucide-react';
import { useTheme } from '../contexts/ThemeContext';
import { useAuth } from '../context/AuthContext';
import { ForensicEntryVisual } from '../components/auth/ForensicEntryVisual';

export const LandingPage: React.FC<{ focusLogin?: boolean }> = ({ focusLogin = false }) => {
  const prefersReducedMotion = useReducedMotion();
  const { resolvedTheme, setThemePreference } = useTheme();
  const [captchaToken, setCaptchaToken] = useState<string>();
  const [challenge, setChallenge] = useState(0);
  const { signInWithPassword, continueAsGuest, isConfigured, authError, clearAuthError } = useAuth();
  const navigate = useNavigate();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState<'login' | 'guest' | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  const handleSignIn = async (e: React.FormEvent) => {
    e.preventDefault();
    clearAuthError();
    if (!email.trim() || !password) {
      setFormError('Enter both your investigator email address and password.');
      return;
    }
    setFormError(null);
    setSubmitting('login');
    try {
      const res = await signInWithPassword(email, password, captchaToken);
      if (!res.ok) {
        setCaptchaToken(undefined);
        setChallenge((n) => n + 1);
        setFormError(res.error || 'Authentication failed.');
        return;
      }
      navigate('/dashboard', { replace: true });
    } finally {
      setSubmitting(null);
    }
  };

  const handleContinueAsGuest = async () => {
    clearAuthError();
    setFormError(null);
    setSubmitting('guest');
    try {
      const res = await continueAsGuest(captchaToken);
      if (!res.ok) {
        setCaptchaToken(undefined);
        setChallenge((n) => n + 1);
        setFormError(res.error || 'Unable to start guest session.');
        return;
      }
      navigate('/dashboard', { replace: true });
    } finally {
      setSubmitting(null);
    }
  };

  const activeError = formError || authError?.message || null;

  return (
    <div
      className="min-h-screen flex flex-col relative overflow-x-clip"
      style={{ backgroundColor: 'var(--bg-primary)', color: 'var(--text-primary)' }}
    >
      {/* Restrained ambient spotlight behind graph & auth card */}
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-0 overflow-hidden"
      >
        <div
          className="absolute -top-28 -left-24 w-[420px] h-[420px] rounded-full blur-3xl opacity-20"
          style={{ backgroundColor: 'var(--accent-primary-soft)' }}
        />
        <div
          className="absolute -bottom-32 -right-24 w-[440px] h-[440px] rounded-full blur-3xl opacity-15"
          style={{ backgroundColor: 'var(--accent-primary-soft)' }}
        />
      </div>

      {/* Minimal Top Bar */}
      <header className="relative z-10 max-w-[1380px] w-full mx-auto px-4 sm:px-8 pt-5 pb-2 flex items-center justify-between gap-4">
        <Link to="/" className="flex items-center gap-3 min-w-0">
          <div className="w-10 h-10 rounded-xl flex items-center justify-center shrink-0 tm-icon-tile-warm">
            <Fingerprint className="w-5 h-5" style={{ color: 'var(--accent-primary)' }} />
          </div>
          <div className="min-w-0">
            <div className="text-[18px] font-semibold tracking-tight leading-tight">
              TraceMind <span style={{ color: 'var(--accent-primary)' }}>AI</span>
            </div>
            <div className="text-[11px] truncate" style={{ color: 'var(--text-muted)' }}>
              Explainable Digital Forensic Intelligence
            </div>
          </div>
        </Link>

        <div className="flex items-center gap-2.5">
          <button
            type="button"
            onClick={() => setThemePreference(resolvedTheme === 'dark' ? 'light' : 'dark')}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs glass-card hover:border-[var(--border-strong)] cursor-pointer tm-touch"
            aria-label="Toggle color theme"
          >
            {resolvedTheme === 'dark' ? <Sun className="w-3.5 h-3.5" /> : <Moon className="w-3.5 h-3.5" />}
            <span className="hidden sm:inline">{resolvedTheme === 'dark' ? 'Light' : 'Dark'}</span>
          </button>
        </div>
      </header>

      {/* Main Split Entry Layout */}
      <main className="relative z-10 flex-1 max-w-[1380px] w-full mx-auto px-4 sm:px-8 py-6 lg:py-10 grid grid-cols-1 lg:grid-cols-12 gap-8 lg:gap-10 items-center">
        {/* LEFT SECTION: Branding, Tagline, Interactive Forensic Graph & Timeline */}
        <motion.section
          initial={prefersReducedMotion ? false : { opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.35 }}
          className="lg:col-span-7 space-y-6 order-2 lg:order-1"
        >
          <div className="space-y-3 max-w-2xl">
            <div
              className="inline-flex items-center gap-2 px-3 py-1 rounded-full text-[11px] font-medium tm-pill-warm"
            >
              <ShieldCheck className="w-3.5 h-3.5" />
              <span>Integrated Explainable AI Forensic Framework</span>
            </div>

            <h1 className="text-3xl sm:text-4xl lg:text-[42px] font-semibold tracking-tight leading-[1.15]">
              Connect the Evidence.{' '}
              <span style={{ color: 'var(--accent-primary)' }}>Reconstruct the Incident.</span>{' '}
              Verify the Truth.
            </h1>

            <p className="text-sm sm:text-[15px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
              TraceMind AI correlates heterogeneous digital evidence—emails, chat logs, server telemetry,
              PDF reports, and financial ledgers—using semantic embeddings, entity resolution, ChronoTrace
              timeline alignment, EvidenceX consistency checking, and human-centered ECVE verification.
            </p>
          </div>

          <ForensicEntryVisual />
        </motion.section>

        {/* RIGHT SECTION: Glassmorphism Authentication & Guest Access Card */}
        <motion.section
          initial={prefersReducedMotion ? false : { opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.35, delay: 0.05 }}
          className="lg:col-span-5 order-1 lg:order-2"
        >
          <div className="rounded-2xl p-6 sm:p-7 glass-standard space-y-5 max-w-md mx-auto lg:ml-auto lg:mr-0">
            <div className="space-y-1">
              <h2 className="text-xl font-semibold tracking-tight">
                {focusLogin ? 'Investigator Sign In' : 'Access TraceMind AI'}
              </h2>
              <p className="text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                Sign in with an approved investigator account or launch a live isolated Guest Workspace.
              </p>
            </div>

            {!isConfigured && (
              <div
                className="rounded-xl p-3 text-xs flex items-start gap-2.5"
                style={{
                  backgroundColor: 'var(--status-warning-bg)',
                  border: '1px solid var(--status-warning-border)',
                  color: 'var(--status-warning)',
                }}
                role="alert"
              >
                <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                <div>
                  <div className="font-semibold">Supabase Auth Configuration Required</div>
                  <div className="mt-0.5 opacity-90">
                    Set <code>VITE_SUPABASE_URL</code> and <code>VITE_SUPABASE_PUBLISHABLE_KEY</code> in{' '}
                    <code>frontend/.env.local</code> to enable sign-in and guest sessions.
                  </div>
                </div>
              </div>
            )}

            {activeError && (
              <div
                className="rounded-xl p-3 text-xs flex items-start gap-2.5"
                style={{
                  backgroundColor: 'var(--status-critical-bg)',
                  border: '1px solid var(--status-critical-border)',
                  color: 'var(--status-critical)',
                }}
                role="alert"
              >
                <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                <span className="leading-snug">{activeError}</span>
              </div>
            )}

            {/* Primary Guest Access Action */}
            <div
              className="rounded-xl p-4 space-y-3"
              style={{
                backgroundColor: 'var(--accent-primary-soft)',
                border: '1px solid var(--accent-primary-border)',
              }}
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="text-xs font-semibold flex items-center gap-1.5">
                    <Compass className="w-3.5 h-3.5" style={{ color: 'var(--accent-primary)' }} />
                    <span>Live Evaluator Guest Mode</span>
                  </div>
                  <p className="text-[11.5px] mt-1 leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                    Explore the complete forensic intelligence platform using your own test evidence.
                    No registration required.
                  </p>
                </div>
              </div>

              <button
                type="button"
                onClick={() => void handleContinueAsGuest()}
                disabled={submitting !== null || !isConfigured}
                className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl text-sm font-semibold tm-btn-champagne cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed tm-touch"
              >
                {submitting === 'guest' ? (
                  <>
                    <RefreshCw className="w-4 h-4 animate-spin" />
                    <span>Initializing Guest Workspace...</span>
                  </>
                ) : (
                  <>
                    <span>Continue as Guest</span>
                    <ArrowRight className="w-4 h-4" />
                  </>
                )}
              </button>

              <div className="text-[10.5px]" style={{ color: 'var(--text-muted)' }}>
                Isolated 24-hour temporary workspace · Live ML pipeline · Synthetic/authorized test data only
              </div>
            </div>

            <div className="relative flex items-center py-1">
              <div className="flex-grow border-t" style={{ borderColor: 'var(--border-subtle)' }} />
              <span className="px-3 text-[11px] uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
                Or Investigator Login
              </span>
              <div className="flex-grow border-t" style={{ borderColor: 'var(--border-subtle)' }} />
            </div>

            {/* Investigator Email & Password Form */}
            <Captcha key={challenge} onChange={setCaptchaToken} />
            <form onSubmit={(e) => void handleSignIn(e)} className="space-y-3.5" noValidate>
              <div>
                <label htmlFor="login-email" className="block text-xs font-medium mb-1.5">
                  Investigator Email
                </label>
                <div className="relative">
                  <Mail
                    className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
                    style={{ color: 'var(--text-muted)' }}
                  />
                  <input
                    id="login-email"
                    type="email"
                    autoComplete="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="investigator@tracemind.example"
                    className="w-full pl-9 pr-3 py-2.5 rounded-xl text-sm tm-input"
                  />
                </div>
              </div>

              <div>
                <div className="flex items-center justify-between mb-1.5">
                  <label htmlFor="login-password" className="block text-xs font-medium">
                    Password
                  </label>
                  <Link
                    to="/forgot-password"
                    className="text-[11px] hover:underline"
                    style={{ color: 'var(--accent-primary)' }}
                  >
                    Forgot password?
                  </Link>
                </div>
                <div className="relative">
                  <Lock
                    className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
                    style={{ color: 'var(--text-muted)' }}
                  />
                  <input
                    id="login-password"
                    type={showPassword ? 'text' : 'password'}
                    autoComplete="current-password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="Enter your password"
                    className="w-full pl-9 pr-10 py-2.5 rounded-xl text-sm tm-input"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((s) => !s)}
                    className="absolute right-2.5 top-1/2 -translate-y-1/2 p-1 rounded-md cursor-pointer"
                    style={{ color: 'var(--text-muted)' }}
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                  >
                    {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                  </button>
                </div>
              </div>

              <button
                type="submit"
                disabled={submitting !== null || !isConfigured}
                className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl text-sm font-semibold tm-btn-glass cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed tm-touch"
                style={{ borderColor: 'var(--border-strong)' }}
              >
                {submitting === 'login' ? (
                  <>
                    <RefreshCw className="w-4 h-4 animate-spin" />
                    <span>Verifying Credentials...</span>
                  </>
                ) : (
                  <span>Sign In as Investigator</span>
                )}
              </button>
            </form>

            {/* Terms & Prototype Notice */}
            <div
              className="pt-2 border-t text-[11px] leading-relaxed"
              style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}
            >
              TraceMind AI is an investigative assistance prototype. Permanent registration is restricted to
              approved team investigators. Do not submit sensitive real-world evidence in Guest Mode.
            </div>
          </div>
        </motion.section>
      </main>
    </div>
  );
};
