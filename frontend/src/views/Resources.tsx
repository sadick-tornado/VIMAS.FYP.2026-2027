
import {
  useCallback,
  useEffect,
  useState,
  type FormEvent,
} from 'react';

import {
  AlertTriangle,
  Box,
  CheckCircle2,
  Cpu,
  Flame,
  Plus,
  Power,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Zap,
} from 'lucide-react';

import {
  api,
  asList,
  type Camera as CameraType,
  type JsonRecord,
  type Model,
  type ModelRole,
  type Rule,
  type Zone,
} from '../services/api';

import {
  EmptyState,
  LoadingIndicator,
  Modal,
  Notice,
  SecondaryHeader,
  StatusBadge,
  type SubTab,
} from '../components/ui';
import { useUiMode } from '../components/Disclosure';

// --------------------------------------------------
// Initial model registration payload
// --------------------------------------------------

const initialModelJson = `{
  "name": "My YOLO model",
  "weights_path": "models/weights/best.pt",
  "role": "general",
  "confidence": 0.35,
  "device": "cpu"
}`;

interface FireSmokeRulePreset {
  id: string;
  name: string;
  rule_type: 'object_presence' | 'restricted_zone';
  target_classes: string[];
  severity: 'critical' | 'high' | 'attention' | 'informational';
  cooldown_seconds: number;
  min_confidence: number;
  description: string;
}

const FIRE_SMOKE_PRESETS: FireSmokeRulePreset[] = [
  {
    id: 'fire_detection',
    name: 'Fire Detection',
    rule_type: 'object_presence',
    target_classes: ['fire'],
    severity: 'critical',
    cooldown_seconds: 60,
    min_confidence: 0.45,
    description: 'Alert when fire is observed anywhere in the camera view.',
  },
  {
    id: 'smoke_detection',
    name: 'Smoke Detection',
    rule_type: 'object_presence',
    target_classes: ['smoke'],
    severity: 'high',
    cooldown_seconds: 60,
    min_confidence: 0.4,
    description: 'Alert when smoke is observed anywhere in the camera view.',
  },
  {
    id: 'fire_restricted_zone',
    name: 'Fire in Restricted Zone',
    rule_type: 'restricted_zone',
    target_classes: ['fire'],
    severity: 'critical',
    cooldown_seconds: 45,
    min_confidence: 0.45,
    description: 'Alert when fire is observed inside a configured safety zone.',
  },
  {
    id: 'smoke_restricted_zone',
    name: 'Smoke in Restricted Zone',
    rule_type: 'restricted_zone',
    target_classes: ['smoke'],
    severity: 'high',
    cooldown_seconds: 45,
    min_confidence: 0.4,
    description: 'Alert when smoke is observed inside a configured safety zone.',
  },
];

// --------------------------------------------------
// Helpers
// --------------------------------------------------

function getItemStatus(item: unknown): string {
  const record = item as JsonRecord;

  if (typeof record.status === 'string') {
    return record.status;
  }

  if (record.is_active === true) {
    return 'ACTIVE';
  }

  return 'REGISTERED';
}

// --------------------------------------------------
// Component
// --------------------------------------------------

export default function Resources() {
  const [rules, setRules] = useState<Rule[] | null>(null);

  const [zones, setZones] = useState<Zone[] | null>(null);

  const [models, setModels] = useState<Model[] | null>(null);

  const [cameras, setCameras] = useState<CameraType[]>([]);

  // Separate names for the two independent forms.
  const [ruleName, setRuleName] = useState('');

  const [zoneName, setZoneName] = useState('');

  const [zoneCamera, setZoneCamera] = useState('');

  const [polygon, setPolygon] = useState(
    '[[0.1,0.1],[0.9,0.1],[0.9,0.9],[0.1,0.9]]'
  );

  const [modelJson, setModelJson] = useState(
    initialModelJson
  );

  const [modelRole, setModelRole] = useState<ModelRole>('general');

  const [modelModalOpen, setModelModalOpen] = useState(false);

  const [presetModalOpen, setPresetModalOpen] = useState(false);
  const [selectedPresetId, setSelectedPresetId] = useState<string>('fire_detection');
  const [presetCameraIds, setPresetCameraIds] = useState<string[]>([]);
  const [presetZoneId, setPresetZoneId] = useState<string>('');
  const [presetMinConfidence, setPresetMinConfidence] = useState<number>(0.45);
  const [presetCooldown, setPresetCooldown] = useState<number>(60);
  const [presetSeverity, setPresetSeverity] = useState<string>('critical');

  const [loading, setLoading] = useState(true);

  const [busy, setBusy] = useState(false);

  const [activating, setActivating] = useState<
    string | number | null
  >(null);

  const [togglingRuleId, setTogglingRuleId] = useState<string | number | null>(null);

  const [modelErrors, setModelErrors] = useState<Record<string, string>>({});

  const [error, setError] = useState('');

  const [notice, setNotice] = useState('');

  // ------------------------------------------------
  // Retrieve actual configuration from backend
  // ------------------------------------------------

  const load = useCallback(async () => {
    setLoading(true);
    setError('');

    const results = await Promise.allSettled([
      api.rules(),
      api.zones(),
      api.models(),
      api.cameras(),
    ]);

    setRules(
      results[0].status === 'fulfilled'
        ? asList(results[0].value, 'rules')
        : null
    );

    setZones(
      results[1].status === 'fulfilled'
        ? asList(results[1].value, 'zones')
        : null
    );

    setModels(
      results[2].status === 'fulfilled'
        ? asList(results[2].value, 'models')
        : null
    );

    setCameras(
      results[3].status === 'fulfilled'
        ? asList(results[3].value, 'cameras')
        : []
    );

    const failed = results.find(
      (result) => result.status === 'rejected'
    );

    if (failed?.status === 'rejected') {
      setError(
        failed.reason instanceof Error
          ? failed.reason.message
          : 'One or more resource endpoints failed.'
      );
    }

    setLoading(false);
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // ------------------------------------------------
  // Create rule or zone
  // ------------------------------------------------

  const createNamed = async (
    kind: 'rule' | 'zone'
  ) => {
    const selectedName =
      kind === 'rule' ? ruleName : zoneName;

    if (!selectedName.trim() || busy) {
      return;
    }

    setBusy(true);
    setError('');
    setNotice('');

    try {
      if (kind === 'rule') {
        // Preserve existing backend rule payload.
        await api.createRule({
          name: ruleName.trim(),
          rule_type: 'object_presence',
          enabled: true,
        });

        setRuleName('');

        setNotice(
          'Rule successfully created in the backend.'
        );

      } else {
        if (!zoneCamera) {
          throw new Error(
            'Add or select an actual camera before creating a zone.'
          );
        }

        let points: unknown;

        try {
          points = JSON.parse(polygon);
        } catch {
          throw new Error(
            'Polygon must be valid JSON. Example: [[0.1,0.1],[0.9,0.1],[0.9,0.9]].'
          );
        }

        // Preserve existing zone backend payload.
        await api.createZone({
          name: zoneName.trim(),
          camera_id: zoneCamera,
          zone_type: 'restricted',
          polygon: points,
        });

        setZoneName('');

        setNotice(
          'Zone successfully created in the backend.'
        );
      }

      await load();

    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : `${kind} creation failed.`
      );
    } finally {
      setBusy(false);
    }
  };

  // ------------------------------------------------
  // Register inference model
  // ------------------------------------------------

  const handleRoleChange = (nextRole: ModelRole) => {
    setModelRole(nextRole);
    try {
      const parsed = JSON.parse(modelJson) as JsonRecord;
      parsed.role = nextRole;
      if (
        nextRole === 'fire_smoke' &&
        (parsed.weights_path === 'models/weights/best.pt' || !parsed.weights_path)
      ) {
        parsed.name = 'Fire & Smoke YOLO';
        parsed.weights_path = 'models/weights/fire_smoke.pt';
      } else if (
        nextRole === 'general' &&
        parsed.weights_path === 'models/weights/fire_smoke.pt'
      ) {
        parsed.name = 'My YOLO model';
        parsed.weights_path = 'models/weights/best.pt';
      }
      setModelJson(JSON.stringify(parsed, null, 2));
    } catch {
      // Keep user's unparsed JSON text intact; role is applied on submit.
    }
  };

  const registerModel = async (
    event: FormEvent<HTMLFormElement>
  ) => {
    event.preventDefault();

    if (busy) {
      return;
    }

    setBusy(true);
    setError('');
    setNotice('');

    try {
      // Parse the user's actual model configuration.
      const payload = JSON.parse(
        modelJson
      ) as JsonRecord;

      if (!payload.role) {
        payload.role = modelRole;
      }

      // Existing backend registration operation.
      await api.registerModel(payload);

      setModelModalOpen(false);
      setActiveTab('models');

      setNotice(
        'Model validated and registered. Activate it below before monitoring or analysis.'
      );

      await load();

    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : 'Model registration failed.'
      );
    } finally {
      setBusy(false);
    }
  };

  // ------------------------------------------------
  // Activate or unload model (role-scoped)
  // ------------------------------------------------

  const activate = async (model: Model) => {
    if (busy || activating !== null) {
      return;
    }

    const key = String(model.id);
    setActivating(model.id);
    setError('');
    setNotice('');
    setModelErrors((current) => {
      const next = { ...current };
      delete next[key];
      return next;
    });

    try {
      // Load actual weights through the backend.
      await api.loadModel(model.id);

      setNotice(
        `Successfully activated ${model.name || 'model'} (${model.role === 'fire_smoke' ? 'Fire & Smoke Detection' : 'General Detection'}).`
      );

      // Refresh actual model status.
      await load();

    } catch (cause) {
      const message =
        cause instanceof Error
          ? cause.message
          : 'Model could not be activated.';
      setModelErrors((current) => ({ ...current, [key]: message }));
      setError(message);
    } finally {
      setActivating(null);
    }
  };

  const unload = async (model: Model) => {
    if (busy || activating !== null) {
      return;
    }

    const key = String(model.id);
    setActivating(model.id);
    setError('');
    setNotice('');
    setModelErrors((current) => {
      const next = { ...current };
      delete next[key];
      return next;
    });

    try {
      await api.unloadModel(model.id);
      setNotice(`Unloaded ${model.name || 'model'}.`);
      await load();
    } catch (cause) {
      const message =
        cause instanceof Error
          ? cause.message
          : 'Model could not be unloaded.';
      setModelErrors((current) => ({ ...current, [key]: message }));
      setError(message);
    } finally {
      setActivating(null);
    }
  };

  // ------------------------------------------------
  // Fire & Smoke Rule Presets & Rule Toggle
  // ------------------------------------------------

  const selectPreset = (presetId: string) => {
    setSelectedPresetId(presetId);
    const preset = FIRE_SMOKE_PRESETS.find((p) => p.id === presetId);
    if (preset) {
      setPresetMinConfidence(preset.min_confidence);
      setPresetCooldown(preset.cooldown_seconds);
      setPresetSeverity(preset.severity);
    }
  };

  const createFireSmokePreset = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy) return;
    const preset = FIRE_SMOKE_PRESETS.find((p) => p.id === selectedPresetId);
    if (!preset) return;

    if (preset.rule_type === 'restricted_zone' && !presetZoneId) {
      setError('Select a spatial zone for a restricted-zone preset.');
      return;
    }

    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api.createRule({
        name: preset.name,
        rule_type: preset.rule_type,
        description: preset.description,
        camera_ids: presetCameraIds,
        zone_id: preset.rule_type === 'restricted_zone' ? presetZoneId : null,
        target_classes: preset.target_classes,
        conditions: { min_confidence: presetMinConfidence },
        schedule: {},
        severity: presetSeverity,
        cooldown_seconds: presetCooldown,
        enabled: false,
      });
      setPresetModalOpen(false);
      setActiveTab('rules');
      setNotice(
        `Created "${preset.name}" preset (disabled by default). Enable it in Monitoring rules after reviewing.`,
      );
      await load();
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : 'Could not create Fire & Smoke rule preset.',
      );
    } finally {
      setBusy(false);
    }
  };

  const toggleRuleEnabled = async (rule: Rule) => {
    if (busy || togglingRuleId !== null) return;
    setTogglingRuleId(rule.id);
    setError('');
    setNotice('');
    try {
      const nextEnabled = !rule.enabled;
      await api.updateRule(rule.id, {
        name: rule.name || 'Monitoring rule',
        rule_type: rule.rule_type || 'object_presence',
        description: rule.description ?? null,
        camera_ids: Array.isArray(rule.camera_ids) ? rule.camera_ids : [],
        zone_id: rule.zone_id ?? null,
        target_classes: Array.isArray(rule.target_classes) ? rule.target_classes : [],
        conditions: rule.conditions ?? {},
        schedule: rule.schedule ?? {},
        severity: rule.severity || 'attention',
        cooldown_seconds: typeof rule.cooldown_seconds === 'number' ? rule.cooldown_seconds : 60,
        enabled: nextEnabled,
      });
      setNotice(
        `Rule "${rule.name || rule.id}" ${nextEnabled ? 'enabled' : 'disabled'}.`,
      );
      await load();
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : 'Could not update rule status.',
      );
    } finally {
      setTogglingRuleId(null);
    }
  };

  // ------------------------------------------------
  // Reusable resource list
  // ------------------------------------------------

  const listContent = <
    T extends {
      id: string | number;
      name?: string;
    }
  >(
    items: T[] | null,
    kind: string
  ) => {

    if (items === null) {
      return (
        <EmptyState
          icon={Box}
          title={`${kind} unavailable`}
          description={`The ${kind.toLowerCase()} endpoint could not be loaded.`}
        />
      );
    }

    if (items.length === 0) {
      return (
        <EmptyState
          icon={Box}
          title={`No ${kind.toLowerCase()}s configured`}
          description={`The backend returned an empty ${kind.toLowerCase()} list.`}
        />
      );
    }

    return (
      <div className={`resource-list resource-list-${kind.toLowerCase()}`}>

        {items.map((item, index) => {

          const status = getItemStatus(item);

          const isActive = status === 'ACTIVE';

          if (kind === 'Rule') {
            const rule = item as unknown as Rule;
            const enabled = rule.enabled === true;
            const classes = Array.isArray(rule.target_classes) ? rule.target_classes : [];
            const isHazardRule = classes.some((c) => ['fire', 'smoke'].includes(String(c).toLowerCase()));
            const isToggling = togglingRuleId === rule.id;

            return (
              <div
                className="resource-row"
                key={String(rule.id ?? index)}
              >
                <div className="resource-avatar">
                  {isHazardRule ? <Flame size={17} /> : <ShieldCheck size={17} />}
                </div>

                <div className="resource-item-copy">
                  <b>{rule.name || `Rule ${rule.id}`}</b>
                  <small>
                    {rule.rule_type || 'object_presence'}
                    {classes.length > 0 ? ` · ${classes.join(', ')}` : ''}
                    {rule.severity ? ` · ${rule.severity}` : ''}
                  </small>
                </div>

                <StatusBadge tone={enabled ? 'good' : 'neutral'}>
                  {enabled ? 'Enabled' : 'Disabled'}
                </StatusBadge>

                <button
                  type="button"
                  className="button button-secondary"
                  onClick={() => void toggleRuleEnabled(rule)}
                  disabled={busy || togglingRuleId !== null}
                  aria-label={`${enabled ? 'Disable' : 'Enable'} rule ${rule.name || rule.id}`}
                >
                  {isToggling ? (
                    <RefreshCw size={13} className="spin" />
                  ) : (
                    <Power size={13} />
                  )}
                  {enabled ? 'Disable' : 'Enable'}
                </button>
              </div>
            );
          }

          return (
            <div
              className="resource-row"
              key={String(item.id ?? index)}
            >

              <div className="resource-avatar">
                {kind === 'Model' ? (
                  <Cpu size={17} />
                ) : (
                  <Box size={17} />
                )}
              </div>

              <div className="resource-item-copy">
                <b>
                  {item.name || `${kind} ${item.id}`}
                </b>

                <small>
                  ID {item.id}
                </small>
              </div>

              <StatusBadge
                tone={isActive ? 'good' : 'neutral'}
              >
                {status}
              </StatusBadge>

            </div>
          );
        })}

      </div>
    );
  };

  // ------------------------------------------------
  // Derived metrics
  // ------------------------------------------------

  const activeModels =
    models?.filter((model) => model.is_active === true).length ?? 0;

  const generalModels =
    models?.filter((model) => model.role !== 'fire_smoke') ?? [];

  const fireSmokeModels =
    models?.filter((model) => model.role === 'fire_smoke') ?? [];

  const activeFireSmokeModel = fireSmokeModels.find(
    (model) => model.is_active === true
  );

  const isActivatingFireSmoke = fireSmokeModels.some(
    (model) => activating === model.id
  );

  const hasFireSmokeError =
    fireSmokeModels.some((model) => Boolean(modelErrors[String(model.id)])) ||
    (activeFireSmokeModel !== undefined && activeFireSmokeModel.available === false);

  const fireSmokeStatus: {
    label: string;
    tone: 'neutral' | 'good' | 'warn' | 'bad';
    detail: string;
  } = isActivatingFireSmoke
    ? {
        label: 'Loading',
        tone: 'warn',
        detail: 'Validating and loading Fire & Smoke model weights…',
      }
    : hasFireSmokeError
      ? {
          label: 'Error',
          tone: 'bad',
          detail: 'Fire & Smoke model has a validation or missing-weights error.',
        }
      : activeFireSmokeModel
        ? {
            label: 'Ready',
            tone: 'good',
            detail: `${activeFireSmokeModel.name || 'Fire & Smoke model'} is active for live hazard detection.`,
          }
        : fireSmokeModels.length > 0
          ? {
              label: 'Registered (Video Analysis Ready)',
              tone: 'good',
              detail:
                'Fire & Smoke ONNX model is registered and selectable for Video Analysis. Live camera monitoring remains inactive until explicitly activated.',
            }
          : {
              label: 'Not configured',
              tone: 'neutral',
              detail: 'No Fire & Smoke model registered. General object detection operates independently.',
            };

  // ------------------------------------------------
  // Render
  // ------------------------------------------------

  const { advancedMode } = useUiMode();

  type ResourceTab = 'rules' | 'zones' | 'models' | 'overview';
  const [activeTab, setActiveTab] = useState<ResourceTab>('rules');

  const resourceTabs: SubTab<ResourceTab>[] = [
    { id: 'rules', label: 'Monitoring Rules', icon: Zap, badge: rules?.length || undefined },
    { id: 'models', label: 'AI Models', icon: Cpu, badge: models?.length || undefined },
    ...(advancedMode
      ? [
          { id: 'zones' as const, label: 'Legacy Zones', icon: Box, badge: zones?.length || undefined },
          { id: 'overview' as const, label: 'Resource Metrics', icon: ShieldCheck },
        ]
      : []),
  ];

  const effectiveResourceTab: ResourceTab =
    !advancedMode && (activeTab === 'zones' || activeTab === 'overview')
      ? 'rules'
      : activeTab;

  return (
    <div className="view">

      <SecondaryHeader<ResourceTab>
        tabs={resourceTabs}
        activeTab={effectiveResourceTab}
        onTabChange={setActiveTab}
        actions={
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
            <button
              type="button"
              className="button button-secondary button-sm"
              onClick={() => void load()}
              disabled={loading || busy}
            >
              <RefreshCw
                size={14}
                className={loading ? 'spin' : ''}
              />
              Refresh
            </button>

            <button
              type="button"
              className="button button-primary button-sm"
              onClick={() => setModelModalOpen(true)}
              disabled={busy}
            >
              <Plus size={14} />
              Register model
            </button>
          </div>
        }
      />

      {error && (
        <Notice kind="error">
          {error}
        </Notice>
      )}

      {notice && (
        <Notice kind="success">
          {notice}
        </Notice>
      )}

      {/* TAB 4: RESOURCE METRICS OVERVIEW */}
      {effectiveResourceTab === 'overview' && (
        <section className="metric-grid">

        <article className="metric-card">
          <div className="metric-label">
            Configured rules

            <span className="metric-icon purple">
              <ShieldCheck size={17} />
            </span>
          </div>

          <div className="metric-value">
            {rules === null ? '—' : rules.length}
          </div>

          <div className="metric-foot">
            Backend rule inventory
          </div>
        </article>

        <article className="metric-card">
          <div className="metric-label">
            Configured zones

            <span className="metric-icon blue">
              <Box size={17} />
            </span>
          </div>

          <div className="metric-value">
            {zones === null ? '—' : zones.length}
          </div>

          <div className="metric-foot">
            Spatial monitoring zones
          </div>
        </article>

        <article className="metric-card">
          <div className="metric-label">
            Registered models

            <span className="metric-icon amber">
              <Cpu size={17} />
            </span>
          </div>

          <div className="metric-value">
            {models === null ? '—' : models.length}
          </div>

          <div className="metric-foot">
            Local inference model inventory
          </div>
        </article>

        <article className="metric-card">
          <div className="metric-label">
            Active models

            <span className="metric-icon green">
              <Zap size={17} />
            </span>
          </div>

          <div className="metric-value">
            {models === null ? '—' : activeModels}
          </div>

          <div className="metric-foot">
            Backend-reported active state
          </div>
        </article>

      </section>
      )}

      {/* TAB 1: MONITORING RULES */}
      {effectiveResourceTab === 'rules' && (
        <section className="panel resource-panel">

          <div className="panel-heading">
            <div>
              <h2>Monitoring rules</h2>

              <p>
                Manage object-presence, zone, and Fire &amp; Smoke rules.
              </p>
            </div>

            <button
              type="button"
              className="button button-secondary"
              onClick={() => {
                selectPreset('fire_detection');
                setPresetModalOpen(true);
              }}
              disabled={busy}
            >
              <Flame size={15} />
              Fire &amp; Smoke presets
            </button>
          </div>

          {loading && rules === null ? (
            <LoadingIndicator
              label="Loading rules"
            />
          ) : (
            listContent(rules, 'Rule')
          )}

          <form
            className="inline-create resource-create-form rule-create-form"
            onSubmit={(event) => {
              event.preventDefault();
              void createNamed('rule');
            }}
          >

            <input
              value={ruleName}
              onChange={(event) =>
                setRuleName(event.target.value)
              }
              placeholder="New object-presence rule"
              aria-label="New rule name"
              disabled={busy}
            />

            <button
              type="submit"
              className="button button-secondary"
              disabled={busy || !ruleName.trim()}
            >
              {busy ? (
                <RefreshCw
                  size={14}
                  className="spin"
                />
              ) : (
                <Plus size={15} />
              )}

              Add
            </button>

          </form>

          <p className="form-hint">
            Rules are registered using the existing
            object-presence configuration.
          </p>

        </section>
      )}

      {/* TAB 2: SPATIAL ZONES */}
      {effectiveResourceTab === 'zones' && (
        <section className="panel resource-panel">

          <div className="panel-heading">
            <div>
              <h2>Spatial zones</h2>

              <p>
                Define restricted areas using polygon coordinates.
              </p>
            </div>

            <span className="panel-heading-icon">
              <Box size={18} />
            </span>
          </div>

          {loading && zones === null ? (
            <LoadingIndicator
              label="Loading zones"
            />
          ) : (
            listContent(zones, 'Zone')
          )}

          <form
            className="zone-create resource-create-form"
            onSubmit={(event) => {
              event.preventDefault();
              void createNamed('zone');
            }}
          >

            <label className="zone-field-name">
              Zone name

              <input
                value={zoneName}
                onChange={(event) =>
                  setZoneName(event.target.value)
                }
                placeholder="e.g. Restricted entrance"
                disabled={busy}
              />
            </label>

            <label className="zone-field-camera">
              Associated camera

              <select
                value={zoneCamera}
                onChange={(event) =>
                  setZoneCamera(event.target.value)
                }
                disabled={busy}
              >
                <option value="">
                  Select camera
                </option>

                {cameras.map((camera) => (
                  <option
                    value={String(camera.id)}
                    key={String(camera.id)}
                  >
                    {camera.name || camera.id}
                  </option>
                ))}
              </select>
            </label>

            <label className="zone-field-polygon">
              Polygon coordinates

              <textarea
                value={polygon}
                onChange={(event) =>
                  setPolygon(event.target.value)
                }
                rows={3}
                spellCheck={false}
                disabled={busy}
              />

              <span className="form-hint">
                Use normalized coordinates between 0 and 1.
              </span>
            </label>

            <button
              type="submit"
              className="button button-secondary"
              disabled={
                busy ||
                !zoneName.trim() ||
                !zoneCamera
              }
            >
              <Plus size={15} />
              Add zone
            </button>

          </form>

        </section>
      )}

      {/* TAB 3: INFERENCE MODELS */}
      {effectiveResourceTab === 'models' && (
        <section className="panel resource-panel models-panel">

          <div className="panel-heading">
            <div>
              <h2>Inference models</h2>

              <p>
                Manage General Detection and Fire &amp; Smoke Detection models independently.
              </p>
            </div>

            <span className="panel-heading-icon">
              <Cpu size={19} />
            </span>
          </div>

          <div className="fire-smoke-status-banner" role="status">
            <div className="fire-smoke-status-copy">
              <b>Fire &amp; Smoke capability</b>
              <small>{fireSmokeStatus.detail}</small>
            </div>
            <StatusBadge tone={fireSmokeStatus.tone}>
              {fireSmokeStatus.label}
            </StatusBadge>
          </div>

          {loading && models === null ? (
            <LoadingIndicator label="Loading models" />
          ) : models?.length ? (
            <div className="model-role-groups">
              {[
                {
                  key: 'general',
                  title: 'General Detection',
                  emptyText: 'No general-purpose YOLO model registered.',
                  items: generalModels,
                },
                {
                  key: 'fire_smoke',
                  title: 'Fire & Smoke Detection',
                  emptyText: 'No Fire & Smoke model registered yet.',
                  items: fireSmokeModels,
                },
              ].map((group) => (
                <div className="model-role-group" key={group.key}>
                  <div className="model-role-group-header">
                    <b>{group.title}</b>
                    <span>{group.items.length}</span>
                  </div>

                  {group.items.length === 0 ? (
                    <p className="form-hint">{group.emptyText}</p>
                  ) : (
                    <div className="model-activation-list">
                      {group.items.map((model) => {
                        const isActive = model.is_active === true;
                        const isActivating = activating === model.id;
                        const roleLabel =
                          model.role === 'fire_smoke'
                            ? 'Fire & Smoke Detection'
                            : 'General Detection';
                        const missingWeights = model.available === false;
                        const rowError = modelErrors[String(model.id)];
                        const fmtLabel = String(model.model_format || (String(model.weights_path || '').endsWith('.onnx') ? 'onnx' : 'pt')).toUpperCase();
                        const classList = Array.isArray(model.class_names)
                          ? model.class_names
                          : model.class_names && typeof model.class_names === 'object'
                            ? Object.values(model.class_names)
                            : [];
                        const classSummary =
                          classList.length <= 4 && classList.length > 0
                            ? classList.join(', ')
                            : classList.length > 4
                              ? `${classList.length} classes (${classList.slice(0, 3).join(', ')}…)`
                              : 'classes verified';
                        const shapeLabel = Array.isArray(model.input_shape) && model.input_shape.length === 4
                          ? `${model.input_shape[2]}×${model.input_shape[3]}`
                          : `${model.image_size || 640}×${model.image_size || 640}`;

                        return (
                          <div
                            className="model-activation-row"
                            key={`activate-${model.id}`}
                          >
                            <div className="model-activation-copy">
                              <b>
                                {model.name || `Model ${model.id}`}
                              </b>

                              <small>
                                {roleLabel} · {fmtLabel} {model.precision || 'FP32'} · {shapeLabel} · {model.task || 'object detection'}
                              </small>

                              <small>
                                Classes: {classSummary}
                                {model.sha256 ? ` · SHA-256: ${String(model.sha256).slice(0, 12)}…` : ''}
                              </small>

                              {model.weights_path && (
                                <small style={{ opacity: 0.78 }}>{model.weights_path}</small>
                              )}

                              {missingWeights && (
                                <small className="model-row-error">
                                  <AlertTriangle size={12} /> Weights file missing on disk
                                </small>
                              )}

                              {rowError && (
                                <small className="model-row-error">
                                  <AlertTriangle size={12} /> {rowError}
                                </small>
                              )}
                            </div>

                            <div className="model-activation-actions">
                              <StatusBadge
                                tone={
                                  missingWeights
                                    ? 'bad'
                                    : isActive
                                      ? 'good'
                                      : 'neutral'
                                }
                              >
                                {isActive && <CheckCircle2 size={12} />}
                                {missingWeights
                                  ? 'Unavailable'
                                  : isActive
                                    ? 'Active'
                                    : 'Inactive'}
                              </StatusBadge>

                              {isActive ? (
                                <button
                                  type="button"
                                  className="button button-secondary"
                                  onClick={() => void unload(model)}
                                  disabled={busy || activating !== null}
                                >
                                  {isActivating ? (
                                    <RefreshCw size={14} className="spin" />
                                  ) : (
                                    <Power size={14} />
                                  )}
                                  {isActivating ? 'Unloading' : 'Unload'}
                                </button>
                              ) : (
                                <button
                                  type="button"
                                  className="button button-secondary"
                                  onClick={() => void activate(model)}
                                  disabled={busy || activating !== null || missingWeights}
                                >
                                  {isActivating ? (
                                    <RefreshCw size={14} className="spin" />
                                  ) : (
                                    <Zap size={14} />
                                  )}
                                  {isActivating ? 'Loading' : 'Activate'}
                                </button>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              ))}
            </div>
          ) : (
            <EmptyState
              icon={Cpu}
              title="No models registered"
              description="Register a local inference model to make it available for monitoring and video analysis."
              action={(
                <button
                  type="button"
                  className="button button-secondary"
                  onClick={() => setModelModalOpen(true)}
                  disabled={busy}
                >
                  <Plus size={14} />
                  Register first model
                </button>
              )}
            />
          )}

          <div className="model-register-prompt">

            <div className="setup-mark">
              <Sparkles size={19} />
            </div>

            <div>
              <b>Configure another model</b>

              <p>
                Register a local model using its JSON configuration.
              </p>
            </div>

            <button
              type="button"
              className="button button-primary"
              onClick={() => setModelModalOpen(true)}
              disabled={busy}
            >
              <Plus size={14} />
              Register
            </button>

          </div>

          <p className="form-hint">
            Weights must be placed inside the configured
            models/weights directory. VIMAS does not include
            model weights.
          </p>

        </section>
      )}

      {/* ============================================
          FLOATING MODEL REGISTRATION MODAL
          ============================================ */}

      <Modal
        open={modelModalOpen}
        onClose={() => {
          if (!busy) {
            setModelModalOpen(false);
          }
        }}
        title="Register inference model"
        description="Provide the model configuration that VIMAS will submit to the local backend."
        size="large"
        footer={
          <>
            <button
              type="button"
              className="button button-secondary"
              onClick={() => setModelModalOpen(false)}
              disabled={busy}
            >
              Cancel
            </button>

            <button
              type="submit"
              form="vimas-model-registration"
              className="button button-primary"
              disabled={busy}
            >
              {busy ? (
                <LoadingIndicator
                  size="small"
                  label="Registering"
                />
              ) : (
                <>
                  <Cpu size={15} />
                  Register model
                </>
              )}
            </button>
          </>
        }
      >

        <form
          id="vimas-model-registration"
          className="model-registration-modal"
          onSubmit={(event) => void registerModel(event)}
        >

          <label className="model-role-label">
            Model role
            <select
              value={modelRole}
              onChange={(event) =>
                handleRoleChange(event.target.value as ModelRole)
              }
              disabled={busy}
              aria-label="Model role"
            >
              <option value="general">General Detection (general)</option>
              <option value="fire_smoke">Fire &amp; Smoke Detection (fire_smoke)</option>
            </select>
          </label>

          <label className="model-json-label">
            Model registration payload

            <span className="optional-label">
              JSON CONFIGURATION
            </span>

            <textarea
              value={modelJson}
              onChange={(event) =>
                setModelJson(event.target.value)
              }
              rows={12}
              spellCheck={false}
              disabled={busy}
            />
          </label>

          <div className="model-info-note">
            <Cpu size={16} />

            <p>
              Ensure the weights path points to an actual
              local model file inside models/weights. Fire &amp; Smoke
              models must expose both &quot;fire&quot; and &quot;smoke&quot; classes.
            </p>
          </div>

        </form>

      </Modal>

      {/* ============================================
          FIRE & SMOKE RULE PRESETS MODAL
          ============================================ */}

      <Modal
        open={presetModalOpen}
        onClose={() => {
          if (!busy) {
            setPresetModalOpen(false);
          }
        }}
        title="Fire & Smoke rule presets"
        description="Create configurable hazard rules using supported RuleEngine types. Presets are created disabled by default until reviewed."
        size="large"
        footer={
          <>
            <button
              type="button"
              className="button button-secondary"
              onClick={() => setPresetModalOpen(false)}
              disabled={busy}
            >
              Cancel
            </button>

            <button
              type="submit"
              form="vimas-fire-smoke-preset"
              className="button button-primary"
              disabled={busy}
            >
              <Flame size={15} />
              Create disabled preset
            </button>
          </>
        }
      >
        <form
          id="vimas-fire-smoke-preset"
          className="model-registration-modal"
          onSubmit={(event) => void createFireSmokePreset(event)}
        >
          <label>
            Rule preset
            <select
              value={selectedPresetId}
              onChange={(event) => selectPreset(event.target.value)}
              disabled={busy}
            >
              {FIRE_SMOKE_PRESETS.map((preset) => (
                <option key={preset.id} value={preset.id}>
                  {preset.name} ({preset.rule_type})
                </option>
              ))}
            </select>
          </label>

          {FIRE_SMOKE_PRESETS.find((p) => p.id === selectedPresetId)?.rule_type === 'restricted_zone' && (
            <label>
              Restricted zone
              <select
                value={presetZoneId}
                onChange={(event) => setPresetZoneId(event.target.value)}
                disabled={busy}
              >
                <option value="">Select a spatial zone</option>
                {(zones ?? []).map((zone) => (
                  <option key={String(zone.id)} value={String(zone.id)}>
                    {zone.name || `Zone ${zone.id}`}
                  </option>
                ))}
              </select>
            </label>
          )}

          <div className="preset-field-grid">
            <label>
              Minimum confidence (0–1)
              <input
                type="number"
                min={0.05}
                max={1}
                step={0.05}
                value={presetMinConfidence}
                onChange={(event) => setPresetMinConfidence(Number(event.target.value))}
                disabled={busy}
              />
            </label>

            <label>
              Cooldown (seconds)
              <input
                type="number"
                min={0}
                max={86400}
                step={5}
                value={presetCooldown}
                onChange={(event) => setPresetCooldown(Number(event.target.value))}
                disabled={busy}
              />
            </label>

            <label>
              Severity
              <select
                value={presetSeverity}
                onChange={(event) => setPresetSeverity(event.target.value)}
                disabled={busy}
              >
                <option value="critical">critical</option>
                <option value="high">high</option>
                <option value="attention">attention</option>
                <option value="informational">informational</option>
              </select>
            </label>
          </div>

          <div className="preset-camera-picker">
            <span>Cameras (leave all unchecked to apply to all cameras)</span>
            <div className="preset-camera-list">
              {cameras.map((cam) => {
                const camId = String(cam.id);
                const checked = presetCameraIds.includes(camId);
                return (
                  <label key={camId} className="preset-camera-option">
                    <input
                      type="checkbox"
                      checked={checked}
                      disabled={busy}
                      onChange={(event) => {
                        setPresetCameraIds((current) =>
                          event.target.checked
                            ? [...current, camId]
                            : current.filter((id) => id !== camId)
                        );
                      }}
                    />
                    <span>{cam.name || `Camera ${camId}`}</span>
                  </label>
                );
              })}
            </div>
          </div>
        </form>
      </Modal>

    </div>
  );
}
