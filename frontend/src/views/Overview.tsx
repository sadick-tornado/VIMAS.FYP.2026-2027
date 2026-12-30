
import {
  useCallback,
  useEffect,
  useState,
} from 'react';

import {
  Activity,
  ArrowRight,
  Camera,
  CircleAlert,
  Cpu,
  Database,
  LayoutDashboard,
  Radio,
  RefreshCw,
  ShieldCheck,
  Video,
  Zap,
} from 'lucide-react';

import {
  api,
  asList,
  type Camera as CameraType,
  type JsonRecord,
  type VimasEvent,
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

// --------------------------------------------------
// Helpers
// --------------------------------------------------

function describeError(error: unknown): string {
  return error instanceof Error
    ? error.message
    : 'Could not load data from the API.';
}

function valueText(value: unknown): string {
  if (
    typeof value === 'string' ||
    typeof value === 'number'
  ) {
    return String(value);
  }

  return '—';
}

function recordValue(value: unknown): JsonRecord | null {
  return value !== null &&
    typeof value === 'object' &&
    !Array.isArray(value)
    ? value as JsonRecord
    : null;
}

function formatBytes(value: unknown): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    return 'Unavailable';
  }

  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
  let size = value;
  let unitIndex = 0;

  while (size >= 1024 && unitIndex < units.length - 1) {
    size /= 1024;
    unitIndex += 1;
  }

  return `${size.toFixed(unitIndex === 0 ? 0 : 1)} ${units[unitIndex]}`;
}

function formatPercent(value: unknown): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? `${value.toFixed(1)}%`
    : 'Unavailable';
}

function statusTone(
  status: unknown
): 'neutral' | 'good' | 'warn' | 'bad' {
  if (typeof status !== 'string') {
    return 'neutral';
  }

  const value = status.toLowerCase();

  if (
    ['ok', 'healthy', 'online', 'running'].includes(value)
  ) {
    return 'good';
  }

  if (
    ['error', 'failed', 'unhealthy', 'offline'].includes(value)
  ) {
    return 'bad';
  }

  if (
    ['warning', 'degraded', 'partial'].includes(value)
  ) {
    return 'warn';
  }

  return 'neutral';
}

function eventTone(
  status: unknown
): 'neutral' | 'good' | 'warn' | 'bad' {
  if (typeof status !== 'string') {
    return 'neutral';
  }

  const value = status.toLowerCase();

  if (
    ['resolved', 'closed', 'archived'].includes(value)
  ) {
    return 'good';
  }

  if (
    ['new'].includes(value)
  ) {
    return 'warn';
  }

  if (
    ['failed', 'error'].includes(value)
  ) {
    return 'bad';
  }

  return 'neutral';
}

// --------------------------------------------------
// Overview dashboard
// --------------------------------------------------

export default function Overview({
  onNavigate,
  userName,
  userRole,
  isLanding = false,
}: {
  onNavigate: (
    page: 'live' | 'cameras' | 'events' | 'analysis'
  ) => void;
  userName?: string;
  userRole?: string;
  isLanding?: boolean;
}) {

  const [health, setHealth] = useState<JsonRecord | null>(null);

  const [cameras, setCameras] = useState<CameraType[] | null>(null);

  const [events, setEvents] = useState<VimasEvent[] | null>(null);

  const [busy, setBusy] = useState(true);

  const [error, setError] = useState('');

  // ------------------------------------------------
  // Retrieve real dashboard data
  // ------------------------------------------------

  const load = useCallback(async () => {
    setBusy(true);
    setError('');

    const isAdminUser = userRole === 'admin';
    const results = await Promise.allSettled([
      isAdminUser ? api.systemHealth() : Promise.resolve(null),
      api.cameras(),
      api.events(),
    ]);

    // System health
    if (results[0].status === 'fulfilled') {
      setHealth(results[0].value);
    } else {
      setHealth(null);
    }

    // Camera inventory
    if (results[1].status === 'fulfilled') {
      setCameras(
        asList(results[1].value, 'cameras')
      );
    } else {
      setCameras(null);
    }

    // Event records
    if (results[2].status === 'fulfilled') {
      setEvents(
        asList(results[2].value, 'events')
      );
    } else {
      setEvents(null);
    }

    const failures = results.filter(
      (result) => result.status === 'rejected'
    );

    if (failures.length > 0) {
      setError(
        describeError(
          (failures[0] as PromiseRejectedResult).reason
        )
      );
    }

    setBusy(false);
  }, [userRole]);

  useEffect(() => {
    void load();
  }, [load]);

  // ------------------------------------------------
  // Derived values
  // ------------------------------------------------

  const systemStatus =
    health?.status ?? health?.state;

  const systemLabel = valueText(systemStatus);

  const systemTone = statusTone(systemStatus);

  const host = recordValue(health?.host);
  const memory = recordValue(health?.memory);
  const storage = recordValue(health?.storage);
  const gpu = recordValue(health?.gpu);
  const gpuDevices = Array.isArray(gpu?.devices)
    ? gpu.devices
      .map(recordValue)
      .filter((device): device is JsonRecord => device !== null)
    : [];
  const systemDetails = health
    ? [
      {
        label: 'Operating system',
        value: host
          ? `${valueText(host.os)} · ${valueText(host.architecture)}`
          : 'Unavailable',
      },
      {
        label: 'Kernel',
        value: host ? valueText(host.kernel) : 'Unavailable',
      },
      {
        label: 'Processor',
        value: host
          ? `${valueText(host.processor)} · ${valueText(host.logical_processors)} logical cores`
          : 'Unavailable',
      },
      {
        label: 'Processor load',
        value: formatPercent(health.cpu_percent),
      },
      {
        label: 'Memory',
        value: memory
          ? `${formatBytes(memory.used_bytes)} / ${formatBytes(memory.total_bytes)} · ${formatPercent(memory.percent)}`
          : 'Unavailable',
      },
      {
        label: 'VIMAS storage',
        value: storage
          ? `${formatBytes(storage.free_bytes)} free / ${formatBytes(storage.total_bytes)}`
          : 'Unavailable',
      },
      {
        label: 'Database',
        value: valueText(health.database),
      },
      {
        label: 'Monitoring',
        value: health.monitoring === true ? 'Running' : 'Stopped',
      },
      {
        label: 'Cameras online',
        value: `${valueText(health.cameras_online)} / ${valueText(health.cameras_total)}`,
      },
      {
        label: 'Detection model',
        value: health.model_ready === true ? 'Ready' : 'Not loaded',
      },
    ]
    : [];

  const cameraCount = cameras?.length;

  const eventCount = events?.length;

  const recentEvents = events?.slice(0, 5) ?? [];

  const { advancedMode } = useUiMode();

  type OverviewTab = 'dashboard' | 'events' | 'system';
  const [activeTab, setActiveTab] = useState<OverviewTab>('dashboard');

  const overviewTabs: SubTab<OverviewTab>[] = [
    { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
    { id: 'events', label: 'Recent Events', icon: CircleAlert, badge: recentEvents.length || undefined },
    ...(advancedMode ? [{ id: 'system' as const, label: 'System & Hardware', icon: Cpu }] : []),
  ];

  const effectiveTab: OverviewTab =
    activeTab === 'system' && !advancedMode ? 'dashboard' : activeTab;

  // ------------------------------------------------
  // Dashboard
  // ------------------------------------------------

  return (
    <div className="view">

      {/* Secondary TopBar with Sub-Tabs & Actions */}
      <SecondaryHeader<OverviewTab>
        tabs={overviewTabs}
        activeTab={effectiveTab}
        onTabChange={setActiveTab}
        actions={
          <button
            type="button"
            className="button button-secondary button-sm"
            onClick={() => void load()}
            disabled={busy}
          >
            <RefreshCw
              size={14}
              className={busy ? 'spin' : ''}
            />
            Refresh
          </button>
        }
      />

      {/* Backend errors */}
      {error && (
        <Notice kind="error">
          One or more live data sources could not be loaded.
          Values marked unavailable are not inferred.

          {' '}

          {error}
        </Notice>
      )}

      {/* TAB 1: DASHBOARD INTRO & METRICS */}
      {effectiveTab === 'dashboard' && (
        <div className={`overview-landing-stack ${isLanding ? 'is-landing' : ''}`}>
          <section className="panel dashboard-intro overview-hero-animate">
            <div className="dashboard-intro-content">
              <div className="dashboard-intro-copy">
                <div className="overview-greeting-row">
                  <div className="eyebrow">
                    LOCAL VIDEO INTELLIGENCE
                  </div>
                  {userName && (
                    <span className="overview-welcome-pill">
                      <span className="overview-welcome-dot" aria-hidden="true" />
                      Welcome, {userName}
                    </span>
                  )}
                </div>

                <h2>
                  Monitor your environment.
                  <span> Understand what is happening.</span>
                </h2>

                <p>
                  Manage video sources, inspect monitoring activity,
                  configure detection resources, and analyze video
                  through your local VIMAS system.
                </p>

                <div className="dashboard-intro-actions">
                  <button
                    type="button"
                    className="button button-primary"
                    onClick={() => onNavigate('live')}
                  >
                    <Radio size={16} />
                    Open live monitor
                    <ArrowRight size={14} />
                  </button>

                  <button
                    type="button"
                    className="button button-secondary"
                    onClick={() => onNavigate('cameras')}
                  >
                    <Camera size={15} />
                    Manage cameras
                  </button>
                </div>
              </div>

              <div className="dashboard-intro-visual">
                <div className="dashboard-orbit dashboard-orbit-one" />
                <div className="dashboard-orbit dashboard-orbit-two" />

                <div className="dashboard-center-icon">
                  <ShieldCheck size={37} />
                </div>

                <span className="dashboard-orbit-dot dot-one" />
                <span className="dashboard-orbit-dot dot-two" />
                <span className="dashboard-orbit-dot dot-three" />
              </div>
            </div>

            <div className="dashboard-intro-footer">
              <span>
                <Database size={13} />
                Local-first architecture
              </span>

              <span>
                <Activity size={13} />
                Backend-driven data
              </span>

              <span>
                <Cpu size={13} />
                Video intelligence workspace
              </span>
            </div>
          </section>

          <section className="metric-grid overview-metrics-stagger">
            {/* Health */}
            <article className="metric-card">
              <div className="metric-label">
                System health
                <span className="metric-icon purple">
                  <Activity size={18} />
                </span>
              </div>

              <div className="metric-value metric-status">
                {health === null ? (
                  busy ? (
                    <LoadingIndicator
                      size="small"
                      label="Checking"
                    />
                  ) : (
                    'Unavailable'
                  )
                ) : (
                  <>
                    <span
                      className={`health-led ${
                        systemTone === 'good'
                          ? 'led-good'
                          : 'led-neutral'
                      }`}
                    />
                    {systemLabel}
                  </>
                )}
              </div>

              <div className="metric-foot">
                {health === null
                  ? 'No health response received'
                  : 'Reported by system health endpoint'}
              </div>
            </article>

            {/* Cameras */}
            <article className="metric-card">
              <div className="metric-label">
                Configured cameras
                <span className="metric-icon blue">
                  <Camera size={18} />
                </span>
              </div>

              <div className="metric-value">
                {cameraCount === undefined
                  ? busy
                    ? '…'
                    : '—'
                  : cameraCount}
              </div>

              <div className="metric-foot">
                {cameraCount === undefined
                  ? 'Camera inventory unavailable'
                  : 'Configured video sources'}
              </div>
            </article>

            {/* Events */}
            <article className="metric-card">
              <div className="metric-label">
                Events returned
                <span className="metric-icon amber">
                  <CircleAlert size={18} />
                </span>
              </div>

              <div className="metric-value">
                {eventCount === undefined
                  ? busy
                    ? '…'
                    : '—'
                  : eventCount}
              </div>

              <div className="metric-foot">
                {eventCount === undefined
                  ? 'Event feed unavailable'
                  : 'Records returned by events endpoint'}
              </div>
            </article>

            {/* Monitoring */}
            <article className="metric-card">
              <div className="metric-label">
                Monitoring
                <span className="metric-icon green">
                  <Radio size={18} />
                </span>
              </div>

              <div className="metric-value metric-status">
                <StatusBadge tone="neutral">
                  Not queried
                </StatusBadge>
              </div>

              <div className="metric-foot">
                Use Live Monitor to start or stop
              </div>
            </article>
          </section>
        </div>
      )}

      {/* TAB 2: SYSTEM STATUS & GPU DETAILS */}
      {effectiveTab === 'system' && (
        <article className="panel system-panel">
          <div className="panel-heading">
            <div>
              <h2>System status</h2>
              <p>Live host, resource, and service details</p>
            </div>
            <span className="panel-heading-icon">
              <Cpu size={18} />
            </span>
          </div>

          {health ? (
            <>
              <div className="health-details">
                {systemDetails.map(({ label, value }) => (
                  <div className="health-detail" key={label}>
                    <span>{label}</span>
                    <b>{value}</b>
                  </div>
                ))}
              </div>

              <section className="gpu-details" aria-label="GPU information">
                <div className="gpu-details-heading">
                  <span className="metric-icon purple">
                    <Cpu size={16} />
                  </span>
                  <div>
                    <b>Graphics processor</b>
                    <span>
                      {gpu?.detected === true
                        ? `${gpuDevices.length} device${gpuDevices.length === 1 ? '' : 's'} detected`
                        : 'No GPU detected'}
                    </span>
                  </div>
                </div>

                {gpuDevices.length > 0 ? (
                  <div className="gpu-device-list">
                    {gpuDevices.map((device, index) => (
                      <div className="gpu-device" key={`${valueText(device.name)}-${index}`}>
                        <b>{valueText(device.name)}</b>
                        <span>
                          {device.telemetry_available === true
                            ? `Load ${formatPercent(device.utilization_percent)} · VRAM ${formatBytes(device.memory_used_bytes)} / ${formatBytes(device.memory_total_bytes)}`
                            : 'Live load and memory telemetry is not available on this system.'}
                        </span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="gpu-details-message">
                    {valueText(gpu?.message)}
                  </p>
                )}
              </section>
            </>
          ) : (
            <EmptyState
              icon={Cpu}
              title={
                busy
                  ? 'Checking system health'
                  : error.toLowerCase().includes('authentication required')
                    ? 'Sign in to view system details'
                    : 'Health data unavailable'
              }
              description={
                busy
                  ? 'Waiting for a response from /api/system/health.'
                  : error.toLowerCase().includes('authentication required')
                    ? 'System and GPU details are available after signing in.'
                    : error || 'The system health endpoint did not return usable data.'
              }
            />
          )}
        </article>
      )}

      {/* TAB 3: QUICK ACTIONS (removed — sidebar already provides direct navigation) */}
      {false && (
        <article className="panel quick-panel">
          <div className="panel-heading">
            <div>
              <h2>Quick actions</h2>
              <p>Navigate directly to your workspace</p>
            </div>
            <span className="panel-heading-icon">
              <Zap size={18} />
            </span>
          </div>

          <div className="quick-list">
            <button
              type="button"
              className="quick-action"
              onClick={() => onNavigate('live')}
            >
              <span className="quick-icon q-purple">
                <Radio size={18} />
              </span>
              <span>
                <b>Open live monitor</b>
                <small>Connect to the monitoring service</small>
              </span>
              <ArrowRight size={17} />
            </button>

            <button
              type="button"
              className="quick-action"
              onClick={() => onNavigate('cameras')}
            >
              <span className="quick-icon q-blue">
                <Camera size={18} />
              </span>
              <span>
                <b>Manage cameras</b>
                <small>Configure video sources</small>
              </span>
              <ArrowRight size={17} />
            </button>

            <button
              type="button"
              className="quick-action"
              onClick={() => onNavigate('analysis')}
            >
              <span className="quick-icon q-amber">
                <Video size={18} />
              </span>
              <span>
                <b>Analyze a video</b>
                <small>Submit a file for analysis</small>
              </span>
              <ArrowRight size={17} />
            </button>
          </div>
        </article>
      )}

      {/* TAB 4: RECENT EVENTS */}
      {effectiveTab === 'events' && (
        <section className="panel events-panel">
          <div className="panel-heading">
            <div>
              <h2>Recent events</h2>
              <p>Latest records returned by the backend</p>
            </div>

            <button
              type="button"
              className="text-button"
              onClick={() => onNavigate('events')}
            >
              View all
              <ArrowRight size={15} />
            </button>
          </div>

          {recentEvents.length > 0 ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Event</th>
                    <th>Camera</th>
                    <th>Time</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {recentEvents.map((event, index) => {
                    const timestamp = event.timestamp || event.created_at;
                    return (
                      <tr key={String(event.id ?? index)}>
                        <td>
                          <b>{event.title || event.type || 'Untitled event'}</b>
                          <small className="cell-sub">{event.description || `ID ${event.id}`}</small>
                        </td>
                        <td>
                          {event.camera_name || (event.camera_id != null ? `Camera ${event.camera_id}` : '—')}
                        </td>
                        <td>
                          {timestamp ? new Date(String(timestamp)).toLocaleString() : '—'}
                        </td>
                        <td>
                          <StatusBadge tone={eventTone(event.status)}>
                            {event.status || 'Unknown'}
                          </StatusBadge>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <EmptyState
              icon={Activity}
              title={
                events === null
                  ? 'Event feed unavailable'
                  : busy
                    ? 'Loading events'
                    : 'No events returned'
              }
              description={
                events === null
                  ? 'Could not read the event feed from the backend.'
                  : busy
                    ? 'Waiting for event records.'
                    : 'The backend returned no event records.'
              }
              action={
                events === null ? (
                  <button
                    type="button"
                    className="button button-secondary"
                    onClick={() => void load()}
                  >
                    Try again
                  </button>
                ) : undefined
              }
            />
          )}
        </section>
      )}

      {/* Dashboard footer information */}
      <div className="monitor-footnote">

        <ShieldCheck size={14} />

        <span>
          VIMAS displays actual backend information.
          Unavailable data is not replaced with simulated values.
        </span>

      </div>

    </div>
  );
}
