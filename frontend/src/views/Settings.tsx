
import {
  useCallback,
  useEffect,
  useState,
  type FormEvent,
} from 'react';

import {
  AlertCircle,
  CheckCircle2,
  Database,
  RefreshCw,
  Save,
  Settings as SettingsIcon,
  SlidersHorizontal,
} from 'lucide-react';

import {
  api,
  type JsonRecord,
} from '../services/api';

import {
  EmptyState,
  LoadingIndicator,
  Notice,
  PageTitle,
  StatusBadge,
} from '../components/ui';

// --------------------------------------------------
// Settings component
// --------------------------------------------------

export default function Settings() {
  const [settings, setSettings] = useState<JsonRecord | null>(null);

  const [draft, setDraft] = useState<JsonRecord>({});

  const [loading, setLoading] = useState(true);

  const [saving, setSaving] = useState(false);

  const [error, setError] = useState('');

  const [saved, setSaved] = useState(false);

  // ------------------------------------------------
  // Load settings from actual backend
  // ------------------------------------------------

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    setSaved(false);

    try {
      const result = await api.settings();

      setSettings(result);

      // Keep a complete copy so non-editable fields
      // remain present when the settings are saved.
      setDraft(result);

    } catch (cause) {
      setSettings(null);

      setError(
        cause instanceof Error
          ? cause.message
          : 'Settings could not be loaded.'
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // ------------------------------------------------
  // Update individual setting
  // ------------------------------------------------

  const updateSetting = (
    key: string,
    value: unknown
  ) => {
    setDraft((current) => ({
      ...current,
      [key]: value,
    }));

    setSaved(false);
  };

  // ------------------------------------------------
  // Persist settings through backend
  // ------------------------------------------------

  const save = async (
    event: FormEvent<HTMLFormElement>
  ) => {
    event.preventDefault();

    if (saving) {
      return;
    }

    setSaving(true);

    setError('');
    setSaved(false);

    try {
      // Send the complete draft, preserving additional fields.
      const result = await api.saveSettings(draft);

      setSettings(result);
      setDraft(result);

      setSaved(true);

    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : 'Settings could not be saved.'
      );
    } finally {
      setSaving(false);
    }
  };

  // ------------------------------------------------
  // Separate editable and complex values
  // ------------------------------------------------

  const editable = settings
    ? Object.entries(settings).filter(([, value]) =>
        value === null ||
        ['string', 'number', 'boolean'].includes(typeof value)
      )
    : [];

  const otherFields = settings
    ? Object.entries(settings).filter(([, value]) =>
        value !== null && typeof value === 'object'
      )
    : [];

  // ------------------------------------------------
  // Format setting labels
  // ------------------------------------------------

  const formatLabel = (key: string) => {
    return key
      .replaceAll('_', ' ')
      .replace(/\b\w/g, (character) =>
        character.toUpperCase()
      );
  };

  // ------------------------------------------------
  // Render
  // ------------------------------------------------

  return (
    <div className="view">

      <PageTitle
        eyebrow="SYSTEM PREFERENCES"
        title="Settings"
        subtitle="Manage configuration returned by the local VIMAS backend."
        actions={
          <button
            type="button"
            className="button button-secondary"
            onClick={() => void load()}
            disabled={loading || saving}
          >
            <RefreshCw
              size={15}
              className={loading ? 'spin' : ''}
            />

            Refresh
          </button>
        }
      />

      {/* Notifications */}
      {error && (
        <Notice kind="error">
          {error}
        </Notice>
      )}

      {saved && (
        <Notice kind="success">
          Settings were successfully saved by the backend.
        </Notice>
      )}

      {/* ============================================
          SETTINGS OVERVIEW
          ============================================ */}

      <section className="metric-grid settings-metrics">

        <article className="metric-card">
          <div className="metric-label">
            Configuration fields

            <span className="metric-icon purple">
              <SlidersHorizontal size={17} />
            </span>
          </div>

          <div className="metric-value">
            {settings === null ? '—' : editable.length}
          </div>

          <div className="metric-foot">
            Editable scalar values returned by the API
          </div>
        </article>

        <article className="metric-card">
          <div className="metric-label">
            Additional fields

            <span className="metric-icon blue">
              <Database size={17} />
            </span>
          </div>

          <div className="metric-value">
            {settings === null ? '—' : otherFields.length}
          </div>

          <div className="metric-foot">
            Structured backend configuration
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
            <StatusBadge
              tone={settings !== null ? 'good' : 'neutral'}
            >
              {settings !== null ? 'Available' : 'Unavailable'}
            </StatusBadge>
          </div>

          <div className="metric-foot">
            GET /api/settings
          </div>
        </article>

        <article className="metric-card">
          <div className="metric-label">
            Save status

            <span className="metric-icon amber">
              <Save size={17} />
            </span>
          </div>

          <div className="metric-value metric-status">
            <StatusBadge
              tone={saved ? 'good' : 'neutral'}
            >
              {saved ? 'Saved' : 'Not saved'}
            </StatusBadge>
          </div>

          <div className="metric-foot">
            Backend persistence confirmation
          </div>
        </article>

      </section>

      {/* ============================================
          BACKEND SETTINGS
          ============================================ */}

      <section className="panel settings-panel">

        <div className="panel-heading">

          <div>
            <h2>Backend configuration</h2>

            <p>
              Configuration is loaded from GET /api/settings.
            </p>
          </div>

          <span className="panel-heading-icon">
            <SettingsIcon size={19} />
          </span>

        </div>

        {loading && settings === null ? (

          <div className="settings-loading">
            <LoadingIndicator
              size="large"
              label="Loading backend settings"
            />
          </div>

        ) : settings === null ? (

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

        ) : editable.length === 0 ? (

          <EmptyState
            icon={SettingsIcon}
            title="No editable settings returned"
            description="The backend responded, but returned no scalar configuration fields to edit."
          />

        ) : (

          <form
            className="settings-form"
            onSubmit={(event) => void save(event)}
            aria-busy={saving}
          >

            {editable.map(([key, value]) => {

              const currentValue = draft[key];

              return (
                <label
                  className="settings-field"
                  key={key}
                >

                  <span className="settings-field-copy">
                    <b>
                      {formatLabel(key)}
                    </b>

                    <small>
                      {typeof value === 'boolean'
                        ? 'Boolean configuration'
                        : typeof value === 'number'
                          ? 'Numeric configuration'
                          : 'Text configuration'}
                    </small>
                  </span>

                  {typeof value === 'boolean' ? (

                    <span className="settings-toggle-control">

                      <input
                        type="checkbox"
                        checked={Boolean(currentValue)}
                        disabled={saving}
                        onChange={(event) =>
                          updateSetting(
                            key,
                            event.target.checked
                          )
                        }
                        aria-label={formatLabel(key)}
                      />

                    </span>

                  ) : (

                    <input
                      type={
                        typeof value === 'number'
                          ? 'number'
                          : 'text'
                      }
                      step={
                        typeof value === 'number'
                          ? 'any'
                          : undefined
                      }
                      value={
                        currentValue == null
                          ? ''
                          : String(currentValue)
                      }
                      disabled={saving}
                      onChange={(event) =>
                        updateSetting(
                          key,
                          typeof value === 'number'
                            ? Number(event.target.value)
                            : event.target.value
                        )
                      }
                      aria-label={formatLabel(key)}
                    />

                  )}

                </label>
              );
            })}

            {/* Save action */}
            <div className="form-actions">

              <span className="settings-footnote">
                Changes are submitted to the VIMAS backend.
              </span>

              <button
                type="submit"
                className="button button-primary"
                disabled={saving}
              >

                {saving ? (
                  <LoadingIndicator
                    size="small"
                    label="Saving"
                  />
                ) : (
                  <>
                    <Save size={15} />
                    Save settings
                  </>
                )}

              </button>

            </div>

          </form>

        )}

        {/* ========================================
            ADDITIONAL STRUCTURED CONFIGURATION
            ======================================== */}

        {otherFields.length > 0 && (

          <details className="raw-settings settings-advanced">

            <summary>
              <span>
                <Database size={15} />
                Additional backend configuration
              </span>

              <span className="optional-label">
                {otherFields.length} fields
              </span>
            </summary>

            <div className="settings-advanced-content">

              {otherFields.map(([key, value]) => (

                <div
                  className="settings-advanced-item"
                  key={key}
                >

                  <div className="settings-advanced-heading">
                    <b>
                      {formatLabel(key)}
                    </b>

                    <span className="optional-label">
                      STRUCTURED DATA
                    </span>
                  </div>

                  <pre>
                    {JSON.stringify(value, null, 2)}
                  </pre>

                </div>

              ))}

            </div>

          </details>

        )}

      </section>

      <div className="monitor-footnote">
        <Database size={14} />

        <span>
          Configuration values are obtained from the backend.
          Saving sends the updated draft through the existing settings API.
        </span>
      </div>

    </div>
  );
}
