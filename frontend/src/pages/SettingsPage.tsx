import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  KeyRound,
  LogIn,
  LogOut,
  Palette,
  Save,
  Shield,
  Sliders,
  Trash2,
  User as UserIcon,
} from 'lucide-react';
import { api } from '../api/client';
import { useTheme, type ThemePreference } from '../contexts/ThemeContext';
import { useOptionalAuth } from '../context/AuthContext';
import { useWorkspace } from '../context/WorkspaceContext';
import { GuestUsagePanel, formatRemainingLifetime } from '../components/guest/GuestUsagePanel';

function getInitials(name?: string, email?: string): string {
  const source = (name || email || 'TM').trim();
  const parts = source.split(/[\s@._-]+/).filter(Boolean);
  if (parts.length === 0) return 'TM';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
}

export const SettingsPage: React.FC = () => {
  const auth = useOptionalAuth();
  const navigate = useNavigate();
  const { userProfile, updateWorkspaceProfile, notify } = useWorkspace();
  const { preference, setThemePreference } = useTheme();

  const isGuest = auth?.authSession?.account_type === 'guest';
  const usage = auth?.usage || null;

  const [displayName, setDisplayName] = useState(userProfile?.display_name || 'Investigator');
  const [workspaceName, setWorkspaceName] = useState(
    userProfile?.workspace_name || (isGuest ? 'Temporary Guest Workspace' : 'Digital Forensics Workspace')
  );
  const [role, setRole] = useState(userProfile?.role || 'Cybercrime Investigator');
  const [weightSemantic, setWeightSemantic] = useState(userProfile?.weight_semantic ?? 0.45);
  const [weightEntity, setWeightEntity] = useState(userProfile?.weight_entity ?? 0.35);
  const [weightTemporal, setWeightTemporal] = useState(userProfile?.weight_temporal ?? 0.2);
  const [threshold, setThreshold] = useState(userProfile?.correlation_threshold ?? 0.38);
  const [timezone, setTimezone] = useState(userProfile?.default_timezone || 'Asia/Kolkata');
  const [saving, setSaving] = useState(false);

  // Investigator password change state
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [updatingPassword, setUpdatingPassword] = useState(false);

  // Guest destructive workspace delete confirmation
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);
  const [deletingWorkspace, setDeletingWorkspace] = useState(false);

  useEffect(() => {
    if (userProfile) {
      setDisplayName(userProfile.display_name || (isGuest ? 'Guest Investigator' : 'Investigator'));
      setWorkspaceName(userProfile.workspace_name);
      setRole(userProfile.role);
      setWeightSemantic(userProfile.weight_semantic);
      setWeightEntity(userProfile.weight_entity);
      setWeightTemporal(userProfile.weight_temporal);
      setThreshold(userProfile.correlation_threshold);
      setTimezone(userProfile.default_timezone);
    } else {
      api
        .getSettings()
        .then((cfg) => {
          setWeightSemantic(cfg.weight_semantic);
          setWeightEntity(cfg.weight_entity);
          setWeightTemporal(cfg.weight_temporal);
          setThreshold(cfg.correlation_threshold);
          setTimezone(cfg.default_timezone);
        })
        .catch(() => {});
    }
  }, [isGuest, userProfile]);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await updateWorkspaceProfile({
        workspace_name:
          workspaceName.trim() || (isGuest ? 'Temporary Guest Workspace' : 'Digital Forensics Workspace'),
        role,
        storage_mode: userProfile?.storage_mode || 'LOCAL',
        theme_preference: preference,
        weight_semantic: weightSemantic,
        weight_entity: weightEntity,
        weight_temporal: weightTemporal,
        correlation_threshold: threshold,
        default_timezone: timezone,
      });
      notify('success', 'Workspace settings, theme, and correlation weights saved.');
    } catch (err) {
      notify('error', `Save failed: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setSaving(false);
    }
  };

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!auth) return;
    if (newPassword.length < 8) {
      notify('warning', 'New password must be at least 8 characters.');
      return;
    }
    if (newPassword !== confirmPassword) {
      notify('warning', 'Passwords do not match.');
      return;
    }
    setUpdatingPassword(true);
    try {
      const res = await auth.updatePassword(newPassword);
      if (!res.ok) {
        notify('error', res.error || 'Failed to update password.');
        return;
      }
      setNewPassword('');
      setConfirmPassword('');
      notify('success', 'Investigator password updated successfully.');
    } finally {
      setUpdatingPassword(false);
    }
  };

  const handleSignOut = async () => {
    if (!auth) return;
    await auth.signOut();
    navigate('/login', { replace: true });
  };

  const handleDeleteGuestWorkspace = async () => {
    if (!auth) return;
    setDeletingWorkspace(true);
    try {
      await auth.deleteGuestWorkspace();
      notify('info', 'Temporary guest workspace and uploaded evidence deleted.');
      navigate('/', { replace: true });
    } catch (err) {
      notify('error', `Deletion failed: ${err instanceof Error ? err.message : 'Error'}`);
    } finally {
      setDeletingWorkspace(false);
      setConfirmDeleteOpen(false);
    }
  };

  return (
    <div className="space-y-6 max-w-3xl">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Workspace, Account &amp; Engine Settings</h1>
        <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
          Manage your {isGuest ? 'temporary guest workspace' : 'investigator account'}, theme preference, and TraceMind Core weights.
        </p>
      </div>

      {/* Account & Session Card */}
      {auth && (
        <div className="rounded-xl p-6 space-y-4 tm-surface">
          <div className="flex flex-wrap items-center justify-between gap-4 border-b pb-3" style={{ borderColor: 'var(--border-subtle)' }}>
            <div className="flex items-center gap-3 min-w-0">
              <div
                className="w-11 h-11 rounded-full flex items-center justify-center text-sm font-semibold shrink-0"
                style={{
                  backgroundColor: 'var(--accent-primary)',
                  color: 'var(--accent-primary-contrast)',
                }}
              >
                {getInitials(displayName, auth.authSession?.email)}
              </div>
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-semibold truncate">
                    {isGuest ? 'Guest Evaluator Session' : displayName}
                  </span>
                  <span className="px-2 py-0.5 rounded-full text-[10.5px] font-medium tm-pill-warm">
                    {isGuest ? 'Anonymous Guest' : 'Approved Investigator'}
                  </span>
                </div>
                <div className="text-xs truncate mt-0.5" style={{ color: 'var(--text-secondary)' }}>
                  {isGuest
                    ? `Workspace ID: ${auth.authSession?.uid.slice(0, 12)}… · ${
                        usage ? formatRemainingLifetime(usage.remaining_seconds) : '24h temporary access'
                      }`
                    : auth.authSession?.email || 'Authenticated Supabase Session'}
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {isGuest && (
                <button
                  type="button"
                  onClick={() => void handleSignOut()}
                  className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-medium tm-btn-glass cursor-pointer"
                >
                  <LogIn className="w-3.5 h-3.5" style={{ color: 'var(--accent-primary)' }} />
                  Sign In as Investigator
                </button>
              )}
              <button
                type="button"
                onClick={() => void handleSignOut()}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-medium tm-btn-glass cursor-pointer"
              >
                <LogOut className="w-3.5 h-3.5" />
                {isGuest ? 'End Guest Session' : 'Sign Out'}
              </button>
            </div>
          </div>

          {/* Real Backend Usage & Quota Statistics */}
          {usage && (
            <div className="space-y-2">
              <div className="text-xs font-semibold">
                {isGuest ? 'Guest Workspace Quota & Consumption' : 'Investigator Workspace Usage'}
              </div>
              <div
                className="rounded-xl p-4"
                style={{ backgroundColor: 'var(--glass-secondary)', border: '1px solid var(--border-subtle)' }}
              >
                <GuestUsagePanel usage={usage} />
              </div>
            </div>
          )}

          {/* Guest Destructive Delete Action */}
          {isGuest && (
            <div className="pt-1 flex flex-wrap items-center justify-between gap-3">
              <span className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                Need to wipe your temporary test evidence immediately before expiration?
              </span>
              <button
                type="button"
                onClick={() => setConfirmDeleteOpen(true)}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer"
                style={{
                  backgroundColor: 'var(--status-critical-bg)',
                  border: '1px solid var(--status-critical-border)',
                  color: 'var(--status-critical)',
                }}
              >
                <Trash2 className="w-3.5 h-3.5" />
                Delete My Guest Workspace
              </button>
            </div>
          )}

          {/* Investigator Password Update */}
          {!isGuest && (
            <form onSubmit={(e) => void handleChangePassword(e)} className="pt-2 border-t space-y-3" style={{ borderColor: 'var(--border-subtle)' }}>
              <div className="flex items-center gap-2 text-xs font-semibold">
                <KeyRound className="w-3.5 h-3.5" style={{ color: 'var(--accent-primary)' }} />
                Change Investigator Password
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                <input
                  type="password"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="New password (min 8 chars)"
                  className="px-3 py-2 rounded-md tm-input"
                />
                <input
                  type="password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  placeholder="Confirm new password"
                  className="px-3 py-2 rounded-md tm-input"
                />
              </div>
              <button
                type="submit"
                disabled={updatingPassword}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-medium tm-btn-glass cursor-pointer disabled:opacity-50"
              >
                {updatingPassword ? 'Updating...' : 'Update Password'}
              </button>
            </form>
          )}
        </div>
      )}

      {/* Workspace & Engine Preferences Form */}
      <form onSubmit={(e) => void handleSave(e)} className="rounded-xl p-6 space-y-6 tm-surface">
        <div className="space-y-4">
          <div className="flex items-center gap-2 text-sm font-semibold border-b pb-2" style={{ borderColor: 'var(--border-subtle)' }}>
            <UserIcon className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
            Workspace Preferences
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
            <div>
              <label className="block font-medium mb-1">Workspace Name</label>
              <input
                type="text"
                value={workspaceName}
                onChange={(e) => setWorkspaceName(e.target.value)}
                className="w-full px-3 py-2 rounded-md tm-input"
              />
            </div>
            <div>
              <label className="block font-medium mb-1">Display Role Label</label>
              <select value={role} onChange={(e) => setRole(e.target.value)} className="w-full px-3 py-2 rounded-md tm-input">
                <option value="Cybercrime Investigator">Cybercrime Investigator</option>
                <option value="Digital Forensics Analyst">Digital Forensics Analyst</option>
                <option value="SOC Incident Responder">SOC Incident Responder</option>
                <option value="Financial Fraud Examiner">Financial Fraud Examiner</option>
                <option value="Guest Evaluator">Guest Evaluator</option>
              </select>
            </div>
          </div>

          <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
            Active operator: <strong>{displayName}</strong> · Storage mode:{' '}
            <strong>{userProfile?.storage_mode === 'CLOUD' ? 'Private Supabase Storage' : 'Isolated Vault'}</strong>
          </div>
        </div>

        {/* Theme */}
        <div className="space-y-3">
          <div className="flex items-center gap-2 text-sm font-semibold border-b pb-2" style={{ borderColor: 'var(--border-subtle)' }}>
            <Palette className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
            Appearance &amp; Theme Persistence
          </div>
          <div className="flex flex-wrap gap-2 text-xs">
            {(['dark', 'light', 'system'] as ThemePreference[]).map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => setThemePreference(t)}
                className="px-4 py-2 rounded-md font-medium capitalize tm-touch cursor-pointer"
                style={{
                  backgroundColor: preference === t ? 'var(--accent-primary)' : 'var(--glass-secondary)',
                  color: preference === t ? 'var(--accent-primary-contrast)' : 'var(--text-primary)',
                  border: `1px solid ${preference === t ? 'var(--accent-primary-border)' : 'var(--border-subtle)'}`,
                }}
              >
                {t}
              </button>
            ))}
          </div>
        </div>

        {/* AI Weights */}
        <div className="space-y-4">
          <div className="flex items-center gap-2 text-sm font-semibold border-b pb-2" style={{ borderColor: 'var(--border-subtle)' }}>
            <Sliders className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
            Cross-Source Correlation Formula Weights (S = wE·E + wM·M + wT·T)
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
            <div>
              <label className="block font-medium mb-1">Semantic Similarity Weight (wE)</label>
              <input
                type="number"
                step="0.05"
                min="0"
                max="1"
                value={weightSemantic}
                onChange={(e) => setWeightSemantic(parseFloat(e.target.value) || 0)}
                className="w-full px-3 py-2 rounded-md font-mono tm-input"
              />
            </div>
            <div>
              <label className="block font-medium mb-1">Entity Matching Weight (wM)</label>
              <input
                type="number"
                step="0.05"
                min="0"
                max="1"
                value={weightEntity}
                onChange={(e) => setWeightEntity(parseFloat(e.target.value) || 0)}
                className="w-full px-3 py-2 rounded-md font-mono tm-input"
              />
            </div>
            <div>
              <label className="block font-medium mb-1">Temporal Proximity Weight (wT)</label>
              <input
                type="number"
                step="0.05"
                min="0"
                max="1"
                value={weightTemporal}
                onChange={(e) => setWeightTemporal(parseFloat(e.target.value) || 0)}
                className="w-full px-3 py-2 rounded-md font-mono tm-input"
              />
            </div>
            <div>
              <label className="block font-medium mb-1">Correlation Discovery Threshold</label>
              <input
                type="number"
                step="0.02"
                min="0"
                max="1"
                value={threshold}
                onChange={(e) => setThreshold(parseFloat(e.target.value) || 0)}
                className="w-full px-3 py-2 rounded-md font-mono tm-input"
              />
            </div>
          </div>

          <div className="text-xs">
            <label className="block font-medium mb-1">Default Chronological Display Timezone</label>
            <select
              value={timezone}
              onChange={(e) => setTimezone(e.target.value)}
              className="w-full sm:w-72 px-3 py-2 rounded-md tm-input"
            >
              <option value="Asia/Kolkata">Asia/Kolkata (IST, UTC+05:30)</option>
              <option value="UTC">UTC (Universal Coordinated Time)</option>
              <option value="America/New_York">America/New_York (EST/EDT)</option>
            </select>
          </div>
        </div>

        <button
          type="submit"
          disabled={saving}
          className="inline-flex items-center gap-2 px-4 py-2 rounded-md text-sm font-semibold tm-touch cursor-pointer disabled:opacity-50 tm-btn-champagne"
        >
          <Save className="w-4 h-4" />
          {saving ? 'Saving...' : 'Save Settings'}
        </button>
      </form>

      <div className="rounded-xl p-5 text-xs space-y-2 leading-relaxed tm-surface" style={{ color: 'var(--text-secondary)' }}>
        <h2 className="text-sm font-semibold flex items-center gap-2" style={{ color: 'var(--text-primary)' }}>
          <Shield className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
          Authentication, Workspace Isolation &amp; Prototype Safeguards
        </h2>
        <p>
          TraceMind AI enforces Supabase authentication and server-side ownership checks on every investigation,
          evidence item, analysis job, and report export. Uploaded files are validated by extension, MIME type,
          magic bytes, and size limits, hashed with SHA-256, and isolated per authenticated user UUID.
        </p>
        <p>
          Temporary Guest Workspaces expire automatically after 24 hours and are subject to server-enforced
          resource quotas. Use synthetic or authorized test evidence only.
        </p>
      </div>

      {/* Confirmation Modal for Guest Workspace Deletion */}
      {confirmDeleteOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4 backdrop-blur-xs"
          style={{ backgroundColor: 'var(--scrim-bg)' }}
          role="dialog"
          aria-modal="true"
        >
          <div className="w-full max-w-md rounded-2xl p-6 glass-readable space-y-4">
            <h2 className="text-base font-semibold">Delete Temporary Guest Workspace?</h2>
            <p className="text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
              This will permanently delete all investigations, uploaded evidence files, extracted entities,
              timelines, verification notes, and reports created during this guest session. This action cannot
              be undone.
            </p>
            <div className="flex justify-end gap-2.5">
              <button
                type="button"
                onClick={() => setConfirmDeleteOpen(false)}
                disabled={deletingWorkspace}
                className="px-4 py-2 rounded-xl text-xs font-medium tm-btn-glass cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => void handleDeleteGuestWorkspace()}
                disabled={deletingWorkspace}
                className="px-4 py-2 rounded-xl text-xs font-semibold cursor-pointer disabled:opacity-50"
                style={{
                  backgroundColor: 'var(--status-critical)',
                  color: '#FFFFFF',
                }}
              >
                {deletingWorkspace ? 'Deleting...' : 'Delete Workspace'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
