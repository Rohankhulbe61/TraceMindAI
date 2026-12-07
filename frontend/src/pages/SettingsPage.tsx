import React, { useEffect, useState } from 'react';
import { Save, Shield, Sliders, User as UserIcon, Palette } from 'lucide-react';
import { api } from '../api/client';
import { useTheme, type ThemePreference } from '../contexts/ThemeContext';
import { useWorkspace } from '../context/WorkspaceContext';

export const SettingsPage: React.FC = () => {
  const { userProfile, updateWorkspaceProfile, notify } = useWorkspace();
  const { preference, setThemePreference } = useTheme();

  const [displayName, setDisplayName] = useState(userProfile?.display_name || 'Lead Investigator');
  const [workspaceName, setWorkspaceName] = useState(userProfile?.workspace_name || 'Digital Forensics Workspace');
  const [role, setRole] = useState(userProfile?.role || 'Cybercrime Investigator');
  const [storageMode, setStorageMode] = useState<'LOCAL' | 'CLOUD'>(userProfile?.storage_mode || 'LOCAL');
  const [weightSemantic, setWeightSemantic] = useState(userProfile?.weight_semantic ?? 0.45);
  const [weightEntity, setWeightEntity] = useState(userProfile?.weight_entity ?? 0.35);
  const [weightTemporal, setWeightTemporal] = useState(userProfile?.weight_temporal ?? 0.2);
  const [threshold, setThreshold] = useState(userProfile?.correlation_threshold ?? 0.38);
  const [timezone, setTimezone] = useState(userProfile?.default_timezone || 'Asia/Kolkata');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (userProfile) {
      setDisplayName(userProfile.display_name || 'Lead Investigator');
      setWorkspaceName(userProfile.workspace_name);
      setRole(userProfile.role);
      setStorageMode(userProfile.storage_mode);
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
  }, [userProfile]);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await updateWorkspaceProfile({
        workspace_name: workspaceName.trim() || 'Digital Forensics Workspace',
        role,
        storage_mode: storageMode,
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

  return (
    <div className="space-y-6 max-w-3xl">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Workspace & Engine Settings</h1>
        <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
          Manage your local investigator workspace, theme preference, evidence storage mode, and TraceMind Core weights.
        </p>
      </div>

      <form onSubmit={(e) => void handleSave(e)} className="rounded-lg p-6 space-y-6 tm-surface">
        {/* Workspace */}
        <div className="space-y-4">
          <div className="flex items-center gap-2 text-sm font-semibold border-b pb-2" style={{ borderColor: 'var(--border-subtle)' }}>
            <UserIcon className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
            Local Investigator Workspace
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
              <label className="block font-medium mb-1">Investigator Role</label>
              <select value={role} onChange={(e) => setRole(e.target.value)} className="w-full px-3 py-2 rounded-md tm-input">
                <option value="Cybercrime Investigator">Cybercrime Investigator</option>
                <option value="Digital Forensics Analyst">Digital Forensics Analyst</option>
                <option value="SOC Incident Responder">SOC Incident Responder</option>
                <option value="Financial Fraud Examiner">Financial Fraud Examiner</option>
              </select>
            </div>
          </div>

          <div className="text-xs">
            <label className="block font-medium mb-1.5">Default Evidence Storage Mode</label>
            <div className="flex flex-wrap gap-3">
              {(['LOCAL', 'CLOUD'] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setStorageMode(m)}
                  className="px-3 py-1.5 rounded-md font-medium tm-touch cursor-pointer"
                  style={{
                    backgroundColor: storageMode === m ? 'var(--accent-primary)' : 'var(--bg-elevated)',
                    color: storageMode === m ? 'var(--accent-primary-contrast)' : 'var(--text-primary)',
                    border: '1px solid var(--border-subtle)',
                  }}
                >
                  {m === 'LOCAL' ? 'Local Evidence Mode' : 'Cloud Evidence Mode'}
                </button>
              ))}
            </div>
          </div>
          <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
            Active operator: <strong>{displayName}</strong>
          </div>
        </div>

        {/* Theme */}
        <div className="space-y-3">
          <div className="flex items-center gap-2 text-sm font-semibold border-b pb-2" style={{ borderColor: 'var(--border-subtle)' }}>
            <Palette className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
            Appearance & Theme Persistence
          </div>
          <div className="flex flex-wrap gap-2 text-xs">
            {(['dark', 'light', 'system'] as ThemePreference[]).map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => setThemePreference(t)}
                className="px-4 py-2 rounded-md font-medium capitalize tm-touch cursor-pointer"
                style={{
                  backgroundColor: preference === t ? 'var(--accent-secondary)' : 'var(--bg-elevated)',
                  color: preference === t ? 'var(--accent-secondary-contrast)' : 'var(--text-primary)',
                  border: '1px solid var(--border-subtle)',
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
          className="inline-flex items-center gap-2 px-4 py-2 rounded-md text-sm font-semibold tm-touch cursor-pointer disabled:opacity-50"
          style={{ backgroundColor: 'var(--accent-secondary)', color: 'var(--accent-secondary-contrast)' }}
        >
          <Save className="w-4 h-4" />
          {saving ? 'Saving...' : 'Save Settings'}
        </button>
      </form>

      <div className="rounded-lg p-5 text-xs space-y-2 leading-relaxed tm-surface" style={{ color: 'var(--text-secondary)' }}>
        <h2 className="text-sm font-semibold flex items-center gap-2" style={{ color: 'var(--text-primary)' }}>
          <Shield className="w-4 h-4" style={{ color: 'var(--accent-secondary)' }} />
          Local Security Safeguards & Public Deployment Notice
        </h2>
        <p>
          TraceMind AI operates directly through a local investigator workspace backed by FastAPI and SQLite. Uploaded
          evidence files are validated by extension/MIME/size, hashed with SHA-256, kept in controlled storage without
          public URLs, protected against path traversal, and logged with full review audit history.
        </p>
        <p>
          <strong>Deployment Warning:</strong> This local workspace configuration has no login gate for local
          demonstration convenience. If deployed on a public or shared network, configure authentication and user-level
          access control before allowing access to sensitive investigations.
        </p>
      </div>
    </div>
  );
};
