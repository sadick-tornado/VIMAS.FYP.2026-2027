import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type FormEvent,
} from 'react';

import {
  AlertCircle,
  CheckCircle2,
  Database,
  RefreshCw,
  RotateCcw,
  Save,
  Settings as SettingsIcon,
  SlidersHorizontal,
} from 'lucide-react';

import {
  api,
  type SettingFieldDescriptor,
  type SystemSettingsPayload,
} from '../services/api';

import {
  EmptyState,
  LoadingIndicator,
  Notice,
  SecondaryHeader,
  StatusBadge,
  type SubTab,
} from '../components/ui';
import { useUiMode } from '../components/Disclosure';
import { useUnsavedGuard } from '../components/UnsavedChanges';
import { playAudioCue } from '../services/audioFeedback';
import { SHORTCUT_SAVE_EVENT } from '../services/shortcuts';

type EditableSectionKey =
  | 'site'
  | 'inference'
  | 'recording'
  | 'appearance'
  | 'vehicle_intelligence';

const EDITABLE_SECTIONS: readonly EditableSectionKey[] = [
  'site',
  'inference',
  'recording',
  'appearance',
  'vehicle_intelligence',
];

const SECTION_LABELS: Record<EditableSectionKey, string> = {
  site: 'Site & Timezone',
  inference: 'AI Inference',
  recording: 'Recording & Retention',
  appearance: 'Appearance & Defaults',
  vehicle_intelligence: 'Vehicle Intelligence & ANPR',
};

type SettingsDraft = Record<EditableSectionKey, Record<string, unknown>>;

function extractEditableDraft(payload: SystemSettingsPayload): SettingsDraft {
  const out = {} as SettingsDraft;
  for (const section of EDITABLE_SECTIONS) {
    const raw = payload[section];
    out[section] = raw && typeof raw === 'object' ? { ...(raw as Record<string, unknown>) } : {};
  }
  return out;
}

function formatLabel(key: string): string {
  return key
    .replaceAll('_', ' ')
    .replace(/\b\w/g, (character) => character.toUpperCase());
}

/**
 * Fallback field descriptors if a response ever omits `schema`.
 */
function buildFallbackDescriptors(draft: SettingsDraft): SettingFieldDescriptor[] {
  const descriptors: SettingFieldDescriptor[] = [];
  for (const section of EDITABLE_SECTIONS) {
    const group = draft[section] || {};
    for (const [key, value] of Object.entries(group)) {
      const type: SettingFieldDescriptor['type'] =
        typeof value === 'boolean'
          ? 'boolean'
          : typeof value === 'number'
            ? Number.isInteger(value)
              ? 'integer'
              : 'number'
            : 'string';
      descriptors.push({
        section,
        section_label: SECTION_LABELS[section],
        key,
        label: formatLabel(key),
        type,
        value,
      });
    }
  }
  return descriptors;
}

export default function Settings() {
  const [settings, setSettings] = useState<SystemSettingsPayload | null>(null);
  const [savedDraft, setSavedDraft] = useState<SettingsDraft | null>(null);
  const [draft, setDraft] = useState<SettingsDraft | null>(null);

  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    setSaved(false);

    try {
      const result = await api.settings();
      const extracted = extractEditableDraft(result);
      setSettings(result);
      setSavedDraft(extracted);
      setDraft(extracted);
    } catch (cause) {
      setSettings(null);
      setSavedDraft(null);
      setDraft(null);
      setError(
        cause instanceof Error ? cause.message : 'Settings could not be loaded.',
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const updateField = (
    section: EditableSectionKey,
    key: string,
    value: unknown,
  ) => {
    setDraft((current) => {
      if (!current) return current;
      return {
        ...current,
        [section]: {
          ...current[section],
          [key]: value,
        },
      };
    });
    setSaved(false);
  };

  const resetDraft = () => {
    if (!savedDraft) return;
    const cloned = {} as SettingsDraft;
    for (const section of EDITABLE_SECTIONS) {
      cloned[section] = { ...savedDraft[section] };
    }
    setDraft(cloned);
    setError('');
    setSaved(false);
  };

  const isDirty = useMemo(() => {
    if (!savedDraft || !draft) return false;
    try {
      return JSON.stringify(draft) !== JSON.stringify(savedDraft);
    } catch {
      return false;
    }
  }, [draft, savedDraft]);

  useUnsavedGuard(isDirty, 'System Settings');

  const persistDraft = useCallback(async () => {
    if (saving || !draft) return;

    // Validate finite numbers before submitting
    for (const section of EDITABLE_SECTIONS) {
      for (const [k, v] of Object.entries(draft[section] || {})) {
        if (typeof v === 'number' && !Number.isFinite(v)) {
          setError(`Invalid numeric value for ${SECTION_LABELS[section]} → ${formatLabel(k)}.`);
          return;
        }
      }
    }

    setSaving(true);
    setError('');
    setSaved(false);

    try {
      const result = await api.saveSettings(draft as Partial<SystemSettingsPayload>);
      const extracted = extractEditableDraft(result);
      setSettings(result);
      setSavedDraft(extracted);
      setDraft(extracted);
      setSaved(true);
      playAudioCue('taskComplete');
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : 'Settings could not be saved.',
      );
    } finally {
      setSaving(false);
    }
  }, [draft, saving]);

  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    await persistDraft();
  };

  useEffect(() => {
    const handleShortcutSave = () => {
      if (isDirty && !saving) {
        void persistDraft();
      }
    };
    window.addEventListener(SHORTCUT_SAVE_EVENT, handleShortcutSave);
    return () => window.removeEventListener(SHORTCUT_SAVE_EVENT, handleShortcutSave);
  }, [isDirty, persistDraft, saving]);

  const descriptors = useMemo(() => {
    if (!settings || !draft) return [];
    if (Array.isArray(settings.schema) && settings.schema.length > 0) {
      return settings.schema;
    }
    return buildFallbackDescriptors(draft);
  }, [draft, settings]);

  const groupedSections = useMemo(() => {
    const groups: Array<{
      section: EditableSectionKey;
      label: string;
      fields: SettingFieldDescriptor[];
    }> = [];
    for (const section of EDITABLE_SECTIONS) {
      const fields = descriptors.filter((d) => d.section === section);
      if (fields.length > 0) {
        groups.push({
          section,
          label: fields[0].section_label || SECTION_LABELS[section],
          fields,
        });
      }
    }
    return groups;
  }, [descriptors]);

  const extraPolicies = useMemo(() => {
    if (!settings?.extra_policies || typeof settings.extra_policies !== 'object') {
      return [];
    }
    return Object.entries(settings.extra_policies);
  }, [settings]);

  const { advancedMode } = useUiMode();

  type SettingsTab = 'config' | 'metrics';
  const [activeTab, setActiveTab] = useState<SettingsTab>('config');

  const settingsTabs: SubTab<SettingsTab>[] = [
    { id: 'config', label: 'System Configuration', icon: SlidersHorizontal },
    ...(advancedMode
      ? [{ id: 'metrics' as const, label: 'Backend Metrics', icon: Database }]
      : []),
  ];

  const effectiveSettingsTab: SettingsTab =
    !advancedMode && activeTab === 'metrics' ? 'config' : activeTab;

  return (
    <div className="view">
      <SecondaryHeader<SettingsTab>
        tabs={settingsTabs}
        activeTab={effectiveSettingsTab}
        onTabChange={setActiveTab}
        actions={
          <button
            type="button"
            className="button button-secondary button-sm"
            onClick={() => void load()}
            disabled={loading || saving}
          >
            <RefreshCw size={14} className={loading ? 'spin' : ''} />
            Refresh
          </button>
        }
      />

      {error && <Notice kind="error">{error}</Notice>}

      {saved && (
        <Notice kind="success">
          Settings were validated, persisted, and applied to runtime services.
        </Notice>
      )}

      {effectiveSettingsTab === 'metrics' && (
        <section className="metric-grid settings-metrics">
          <article className="metric-card">
            <div className="metric-label">
              Validated fields
              <span className="metric-icon purple">
                <SlidersHorizontal size={17} />
              </span>
            </div>
            <div className="metric-value">
              {settings === null ? '—' : descriptors.length}
            </div>
            <div className="metric-foot">
              Across {groupedSections.length} live-wired configuration sections
            </div>
          </article>

          <article className="metric-card">
            <div className="metric-label">
              Read-only domain policies
              <span className="metric-icon blue">
                <Database size={17} />
              </span>
            </div>
            <div className="metric-value">
              {settings === null ? '—' : extraPolicies.length}
            </div>
            <div className="metric-foot">
              Managed via dedicated feature views (e.g. F09 Health)
            </div>
          </article>

          <article className="metric-card">
            <div className="metric-label">
              Backend connection
              <span className="metric-icon green">
                <CheckCircle2 size={17} />
              </span>
            </div>
            <div className="metric-value metric-status">
              <StatusBadge tone={settings !== null ? 'good' : 'neutral'}>
                {settings !== null ? 'Available' : 'Unavailable'}
              </StatusBadge>
            </div>
            <div className="metric-foot">GET /api/settings (Admin)</div>
          </article>

          <article className="metric-card">
            <div className="metric-label">
              Save status
              <span className="metric-icon amber">
                <Save size={17} />
              </span>
            </div>
            <div className="metric-value metric-status">
              <StatusBadge tone={saved ? 'good' : isDirty ? 'warn' : 'neutral'}>
                {saved ? 'Saved' : isDirty ? 'Unsaved changes' : 'In sync'}
              </StatusBadge>
            </div>
            <div className="metric-foot">PUT /api/settings + audit log</div>
          </article>
        </section>
      )}

      {effectiveSettingsTab === 'config' && (
        <section className="panel settings-panel">
          <div className="panel-heading">
            <div>
              <h2>Backend configuration</h2>
              <p>
                Typed settings loaded from <code>GET /api/settings</code> and wired into live
                monitoring, video analysis, F06/F07 timezone defaults, and retention policies.
              </p>
            </div>
            <span className="panel-heading-icon">
              <SettingsIcon size={19} />
            </span>
          </div>

          {loading && settings === null ? (
            <div className="settings-loading">
              <LoadingIndicator size="large" label="Loading backend settings" />
            </div>
          ) : settings === null || draft === null ? (
            <EmptyState
              icon={AlertCircle}
              title="Settings unavailable"
              description="The backend did not return usable settings. Local placeholder values are not presented as persisted configuration."
              action={
                <button
                  type="button"
                  className="button button-secondary"
                  onClick={() => void load()}
                >
                  <RefreshCw size={15} />
                  Try again
                </button>
              }
            />
          ) : (
            <form
              className="settings-form"
              onSubmit={(event) => void save(event)}
              aria-busy={saving}
            >
              {groupedSections.map((group) => (
                <fieldset
                  key={group.section}
                  data-testid={`settings-section-${group.section}`}
                  style={{
                    border: '1px solid var(--border-subtle, rgba(148, 163, 184, 0.25))',
                    borderRadius: '10px',
                    padding: '16px',
                    marginBottom: '16px',
                  }}
                >
                  <legend
                    style={{
                      padding: '0 8px',
                      fontWeight: 600,
                      fontSize: '0.98rem',
                    }}
                  >
                    {group.label}
                  </legend>

                  <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
                    {group.fields.map((field) => {
                      const currentValue = draft[group.section]?.[field.key];
                      const fieldDisabled = saving || Boolean(field.disabled);
                      const inputId = `setting-${group.section}-${field.key}`;

                      return (
                        <label
                          className="settings-field"
                          htmlFor={inputId}
                          key={`${group.section}.${field.key}`}
                          title={field.disabled_reason || field.description || undefined}
                        >
                          <span className="settings-field-copy">
                            <b>{field.label}</b>
                            {field.description ? <small>{field.description}</small> : null}
                            {field.disabled && field.disabled_reason ? (
                              <small style={{ color: '#d97706' }}>{field.disabled_reason}</small>
                            ) : null}
                            {advancedMode && field.runtime_consumer ? (
                              <small style={{ opacity: 0.72 }}>
                                Consumer: {field.runtime_consumer}
                              </small>
                            ) : null}
                          </span>

                          {field.type === 'boolean' ? (
                            <span className="settings-toggle-control">
                              <input
                                id={inputId}
                                type="checkbox"
                                checked={Boolean(currentValue)}
                                disabled={fieldDisabled}
                                onChange={(event) =>
                                  updateField(group.section, field.key, event.target.checked)
                                }
                                aria-label={field.label}
                              />
                            </span>
                          ) : field.type === 'select' && Array.isArray(field.options) ? (
                            <select
                              id={inputId}
                              value={currentValue == null ? '' : String(currentValue)}
                              disabled={fieldDisabled}
                              onChange={(event) =>
                                updateField(group.section, field.key, event.target.value)
                              }
                              aria-label={field.label}
                            >
                              {field.options.map((opt) => (
                                <option key={opt} value={opt}>
                                  {field.option_labels?.[opt] || opt}
                                </option>
                              ))}
                            </select>
                          ) : field.type === 'integer' || field.type === 'number' ? (
                            <input
                              id={inputId}
                              type="number"
                              min={field.min}
                              max={field.max}
                              step={field.step ?? (field.type === 'integer' ? 1 : 'any')}
                              value={currentValue == null ? '' : String(currentValue)}
                              disabled={fieldDisabled}
                              required
                              onChange={(event) => {
                                const parsed =
                                  field.type === 'integer'
                                    ? Number.parseInt(event.target.value, 10)
                                    : Number.parseFloat(event.target.value);
                                updateField(group.section, field.key, parsed);
                              }}
                              aria-label={field.label}
                            />
                          ) : (
                            <input
                              id={inputId}
                              type="text"
                              value={currentValue == null ? '' : String(currentValue)}
                              disabled={fieldDisabled}
                              required
                              onChange={(event) =>
                                updateField(group.section, field.key, event.target.value)
                              }
                              aria-label={field.label}
                            />
                          )}
                        </label>
                      );
                    })}
                  </div>
                </fieldset>
              ))}

              <div className="form-actions">
                <span className="settings-footnote">
                  {isDirty
                    ? 'You have unsaved changes (Ctrl+S to save).'
                    : 'All configuration groups are synchronized with the backend.'}
                </span>

                <div style={{ display: 'flex', gap: '8px' }}>
                  <button
                    type="button"
                    className="button button-secondary"
                    onClick={resetDraft}
                    disabled={saving || !isDirty}
                  >
                    <RotateCcw size={14} />
                    Reset
                  </button>

                  <button
                    type="submit"
                    className="button button-primary"
                    disabled={saving || !isDirty}
                  >
                    {saving ? (
                      <LoadingIndicator size="small" label="Saving" />
                    ) : (
                      <>
                        <Save size={15} />
                        Save settings
                      </>
                    )}
                  </button>
                </div>
              </div>
            </form>
          )}

          {advancedMode && extraPolicies.length > 0 && (
            <details className="raw-settings settings-advanced">
              <summary>
                <span>
                  <Database size={15} />
                  Read-only domain policies
                </span>
                <span className="optional-label">{extraPolicies.length} policies</span>
              </summary>
              <div className="settings-advanced-content">
                {extraPolicies.map(([key, value]) => (
                  <div className="settings-advanced-item" key={key}>
                    <div className="settings-advanced-heading">
                      <b>{formatLabel(key)}</b>
                      <span className="optional-label">READ-ONLY</span>
                    </div>
                    <pre>{JSON.stringify(value, null, 2)}</pre>
                  </div>
                ))}
              </div>
            </details>
          )}
        </section>
      )}

      <div className="monitor-footnote">
        <Database size={14} />
        <span>
          Validated configuration sections are persisted in PostgreSQL (<code>app_settings</code>)
          and audited in <code>audit_logs</code> on every update.
        </span>
      </div>
    </div>
  );
}
