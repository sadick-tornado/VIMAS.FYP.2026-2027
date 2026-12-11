
import {
  useCallback,
  useEffect,
  useState,
} from 'react';

import {
  Activity,
  Camera,
  Check,
  Clock,
  Cloud,
  Flame,
  Image as ImageIcon,
  Move,
  RefreshCw,
  ShieldCheck,
  Video,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';

import {
  api,
  asList,
  socketUrl,
  type Camera as CameraType,
  type VimasEvent,
} from '../services/api';

import {
  EmptyState,
  LoadingIndicator,
  Modal,
  Notice,
  PageTitle,
  StatusBadge,
} from '../components/ui';

// --------------------------------------------------
// Status presentation
// --------------------------------------------------

function getStatusTone(
  status: string
): 'neutral' | 'good' | 'warn' | 'bad' | 'blue' {
  switch (status.toLowerCase()) {
    case 'resolved':
    case 'archived':
    case 'closed':
      return 'good';

    case 'acknowledged':
      return 'warn';

    case 'new':
      return 'blue';

    case 'failed':
    case 'error':
      return 'bad';

    default:
      return 'neutral';
  }
}

// --------------------------------------------------
// Component
// --------------------------------------------------

function getSeverityTone(
  severity?: string
): 'neutral' | 'good' | 'warn' | 'bad' | 'blue' {
  switch (String(severity || '').toLowerCase()) {
    case 'critical':
    case 'high':
      return 'bad';
    case 'attention':
      return 'warn';
    case 'informational':
      return 'blue';
    default:
      return 'neutral';
  }
}

export default function Events() {
  const [events, setEvents] = useState<VimasEvent[] | null>(null);
  const [camerasById, setCamerasById] = useState<Record<string, string>>({});

  const [busy, setBusy] = useState(false);

  const [updatingId, setUpdatingId] = useState<
    string | number | null
  >(null);

  const [evidenceModal, setEvidenceModal] = useState<{
    title: string;
    kind: 'snapshot' | 'clip';
    url: string;
  } | null>(null);

  const [evidenceLoading, setEvidenceLoading] = useState(false);
  const [evidenceDims, setEvidenceDims] = useState<{ width: number; height: number }>({
    width: 0,
    height: 0,
  });
  const [evidenceZoomMode, setEvidenceZoomMode] = useState<'fit' | 'native'>('fit');
  const [evidenceZoom, setEvidenceZoom] = useState<number>(1.0);

  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  // ------------------------------------------------
  // Retrieve actual event records & camera names
  // ------------------------------------------------

  const load = useCallback(async () => {
    setBusy(true);
    setError('');

    try {
      const [eventsRes, camerasRes] = await Promise.allSettled([
        api.events(),
        api.cameras(),
      ]);

      if (eventsRes.status === 'fulfilled') {
        setEvents(asList(eventsRes.value, 'events'));
      } else {
        throw eventsRes.reason;
      }

      if (camerasRes.status === 'fulfilled') {
        const map: Record<string, string> = {};
        for (const cam of asList<CameraType>(camerasRes.value, 'cameras')) {
          if (cam.id != null) {
            map[String(cam.id)] = cam.name || `Camera ${cam.id}`;
          }
        }
        setCamerasById(map);
      }
    } catch (cause) {
      setEvents(null);

      setError(
        cause instanceof Error
          ? cause.message
          : 'Event feed unavailable.'
      );
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // Listen for live event.created WebSocket notifications
  useEffect(() => {
    let active = true;
    let ws: WebSocket | null = null;
    try {
      ws = new WebSocket(socketUrl());
      ws.onmessage = (evt) => {
        if (!active) return;
        try {
          const msg = JSON.parse(String(evt.data)) as { type?: string };
          if (msg.type === 'event.created') {
            void load();
          }
        } catch {
          // ignore malformed messages
        }
      };
    } catch {
      // ignore websocket connection errors on non-live pages
    }
    return () => {
      active = false;
      ws?.close();
    };
  }, [load]);

  const openEvidence = async (
    event: VimasEvent,
    kind: 'snapshot' | 'clip',
  ) => {
    if (evidenceLoading) return;
    setEvidenceLoading(true);
    setError('');
    try {
      const blob = await api.fetchEventEvidenceBlob(event.id, kind);
      const url = URL.createObjectURL(blob);
      setEvidenceDims({ width: 0, height: 0 });
      setEvidenceZoomMode('fit');
      setEvidenceZoom(1.0);
      setEvidenceModal((prev) => {
        if (prev?.url) URL.revokeObjectURL(prev.url);
        return {
          title: `${event.title || 'Event'} · ${kind === 'snapshot' ? 'Snapshot' : 'Recording clip'}`,
          kind,
          url,
        };
      });
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : `Could not load ${kind}.`,
      );
    } finally {
      setEvidenceLoading(false);
    }
  };

  const closeEvidence = () => {
    setEvidenceModal((prev) => {
      if (prev?.url) URL.revokeObjectURL(prev.url);
      return null;
    });
  };

  // ------------------------------------------------
  // Update event status
  // ------------------------------------------------

  const update = async (
    event: VimasEvent,
    status: string
  ) => {
    if (updatingId !== null) {
      return;
    }

    setUpdatingId(event.id);

    setError('');
    setSuccess('');

    try {
      const updated = await api.updateEvent(
        event.id,
        status
      );

      setEvents((current) =>
        current?.map((row) =>
          row.id === event.id
            ? {
                ...row,
                ...updated,
                status: updated.status || status,
              }
            : row
        ) ?? null
      );

      setSuccess(
        `Event ${event.id} updated successfully.`
      );

    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : 'The event could not be updated.'
      );
    } finally {
      setUpdatingId(null);
    }
  };

  // ------------------------------------------------
  // Derived metrics from returned records
  // ------------------------------------------------

  const totalEvents = events?.length ?? 0;

  const unresolvedEvents =
    events?.filter((event) => {
      const status = String(
        event.status || ''
      ).toLowerCase();

      return ![
        'resolved',
        'archived',
        'closed',
      ].includes(status);
    }).length ?? 0;

  const resolvedEvents =
    totalEvents - unresolvedEvents;

  // ------------------------------------------------
  // Render
  // ------------------------------------------------

  return (
    <div className="view">

      <PageTitle
        eyebrow="ACTIVITY LOG"
        title="Events"
        subtitle="Review event records returned by VIMAS and manage their statuses."
        actions={
          <button
            type="button"
            className="button button-secondary"
            onClick={() => void load()}
            disabled={busy || updatingId !== null}
          >
            <RefreshCw
              size={15}
              className={busy ? 'spin' : ''}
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

      {success && (
        <Notice kind="success">
          {success}
        </Notice>
      )}

      {/* ============================================
          EVENT METRICS
          ============================================ */}

      <section className="metric-grid events-metrics">

        <article className="metric-card">
          <div className="metric-label">
            Total events

            <span className="metric-icon purple">
              <Activity size={17} />
            </span>
          </div>

          <div className="metric-value">
            {events === null ? '—' : totalEvents}
          </div>

          <div className="metric-foot">
            Records returned by the backend
          </div>
        </article>

        <article className="metric-card">
          <div className="metric-label">
            Unresolved

            <span className="metric-icon amber">
              <Clock size={17} />
            </span>
          </div>

          <div className="metric-value">
            {events === null ? '—' : unresolvedEvents}
          </div>

          <div className="metric-foot">
            Events not marked resolved, archived or closed
          </div>
        </article>

        <article className="metric-card">
          <div className="metric-label">
            Resolved

            <span className="metric-icon green">
              <ShieldCheck size={17} />
            </span>
          </div>

          <div className="metric-value">
            {events === null ? '—' : resolvedEvents}
          </div>

          <div className="metric-foot">
            Resolved, archived or closed records
          </div>
        </article>

        <article className="metric-card">
          <div className="metric-label">
            Data source

            <span className="metric-icon blue">
              <RefreshCw size={17} />
            </span>
          </div>

          <div className="metric-value metric-status">
            <StatusBadge
              tone={events !== null ? 'good' : 'neutral'}
            >
              {events !== null ? 'Connected' : 'Unavailable'}
            </StatusBadge>
          </div>

          <div className="metric-foot">
            GET /api/events
          </div>
        </article>

      </section>

      {/* ============================================
          EVENT RECORDS
          ============================================ */}

      <section className="panel events-table-panel">

        <div className="panel-heading">

          <div>
            <h2>Event records</h2>

            <p>
              {events === null
                ? 'Waiting for event data'
                : `${totalEvents} record${totalEvents === 1 ? '' : 's'} returned`}
            </p>
          </div>

          <div className="events-header-actions">

            {busy && (
              <LoadingIndicator
                size="small"
                label="Refreshing"
              />
            )}

            <span className="table-filter-label">
              All statuses
            </span>

          </div>

        </div>

        {/* Loading state */}
        {events === null && busy ? (

          <div className="events-loading">
            <LoadingIndicator
              size="large"
              label="Loading event records"
            />
          </div>

        ) : events === null ? (

          <EmptyState
            icon={Activity}
            title="Event feed unavailable"
            description="VIMAS could not retrieve the event records from the backend."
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

        ) : events.length === 0 ? (

          <EmptyState
            icon={Check}
            title="No event records"
            description="The backend returned an empty event list. Events will appear here when records are available."
          />

        ) : (

          /* Actual event table */
          <div className="table-wrap">

            <table className="events-data-table">

              <thead>
                <tr>
                  <th>Event</th>
                  <th>Camera</th>
                  <th>Details</th>
                  <th>Timestamp</th>
                  <th>Evidence</th>
                  <th>Status</th>
                  <th>Update</th>
                </tr>
              </thead>

              <tbody>

                {events.map((event, index) => {

                  const status = String(
                    event.status || ''
                  ).toLowerCase();

                  const isUpdating =
                    updatingId === event.id;

                  const timestamp =
                    event.occurred_at || event.timestamp || event.created_at;

                  const objectClass = String(event.object_class || '').toLowerCase();
                  const sourceModel = event.metadata?.source_model;
                  const isFire = objectClass === 'fire';
                  const isSmoke = objectClass === 'smoke';
                  const isFireSmoke = sourceModel === 'fire_smoke' || isFire || isSmoke;
                  const cameraLabel =
                    event.camera_name ||
                    (event.camera_id != null
                      ? camerasById[String(event.camera_id)] || `Camera ${event.camera_id}`
                      : '—');
                  const confidenceText =
                    typeof event.confidence === 'number'
                      ? `${(event.confidence * 100).toFixed(1)}%`
                      : null;

                  return (
                    <tr
                      key={String(event.id ?? index)}
                      className={`event-table-row ${isFire ? 'is-hazard-fire' : isSmoke ? 'is-hazard-smoke' : ''}`}
                    >

                      {/* Event information */}
                      <td>
                        <div className="event-name-cell">

                          <span className={`event-row-icon ${isFire ? 'is-hazard-fire' : isSmoke ? 'is-hazard-smoke' : ''}`}>
                            {isFire ? (
                              <Flame size={15} />
                            ) : isSmoke ? (
                              <Cloud size={15} />
                            ) : (
                              <Activity size={15} />
                            )}
                          </span>

                          <div>
                            <b>
                              {event.title ||
                                event.type ||
                                'Untitled event'}
                            </b>

                            {isFireSmoke && (
                              <small className="event-ai-observation-note">
                                AI {isFire ? 'fire' : isSmoke ? 'smoke' : 'hazard'} observation · Requires operator assessment
                              </small>
                            )}

                            <small className="cell-sub">
                              {event.description ||
                                event.explanation ||
                                `ID ${event.id}`}
                            </small>
                          </div>

                        </div>
                      </td>

                      {/* Camera */}
                      <td>
                        <span className="event-camera-cell">
                          <Camera size={12} />
                          {cameraLabel}
                        </span>
                      </td>

                      {/* Severity, Confidence & Source Model */}
                      <td>
                        <div className="event-details-cell">
                          <StatusBadge tone={getSeverityTone(event.severity)}>
                            {event.severity || 'informational'}
                          </StatusBadge>
                          <small className="cell-sub">
                            {confidenceText ? `${confidenceText} conf` : 'No score'}
                            {sourceModel ? ` · ${sourceModel}` : ''}
                          </small>
                        </div>
                      </td>

                      {/* Timestamp */}
                      <td>
                        <span className="event-time-cell">
                          <Clock size={12} />

                          {timestamp
                            ? new Date(
                                String(timestamp)
                              ).toLocaleString()
                            : '—'}
                        </span>
                      </td>

                      {/* Evidence */}
                      <td>
                        <div className="event-evidence-actions">
                          {event.snapshot_path && (
                            <button
                              type="button"
                              className="button button-secondary"
                              onClick={() => void openEvidence(event, 'snapshot')}
                              disabled={evidenceLoading}
                            >
                              <ImageIcon size={13} />
                              Snapshot
                            </button>
                          )}
                          {event.clip_path && (
                            <button
                              type="button"
                              className="button button-secondary"
                              onClick={() => void openEvidence(event, 'clip')}
                              disabled={evidenceLoading}
                            >
                              <Video size={13} />
                              Clip
                            </button>
                          )}
                          {!event.snapshot_path && !event.clip_path && (
                            <small className="cell-sub">—</small>
                          )}
                        </div>
                      </td>

                      {/* Current backend status */}
                      <td>
                        <StatusBadge
                          tone={getStatusTone(status)}
                        >
                          {event.status || 'Unknown'}
                        </StatusBadge>
                      </td>

                      {/* Backend status update */}
                      <td>
                        <div className="event-update-cell">

                          <select
                            className="compact-select"
                            aria-label={`Update event ${event.id} status`}
                            value={event.status || ''}
                            disabled={
                              updatingId !== null
                            }
                            onChange={(eventChange) => {
                              const nextStatus =
                                eventChange.target.value;

                              if (nextStatus) {
                                void update(
                                  event,
                                  nextStatus
                                );
                              }
                            }}
                          >
                            <option
                              value=""
                              disabled
                            >
                              Set status…
                            </option>

                            {[
                              'new',
                              'acknowledged',
                              'reviewed',
                              'resolved',
                              'archived',
                            ].map((option) => (
                              <option
                                value={option}
                                key={option}
                              >
                                {option}
                              </option>
                            ))}

                          </select>

                          {isUpdating && (
                            <RefreshCw
                              size={14}
                              className="spin event-update-spinner"
                            />
                          )}

                        </div>
                      </td>

                    </tr>
                  );
                })}

              </tbody>

            </table>

          </div>

        )}

      </section>

      <div className="monitor-footnote">
        <ShieldCheck size={14} />

        <span>
          Event records are AI-generated observations from the VIMAS backend and require operator assessment. Status changes are persisted by the backend.
        </span>
      </div>

      <Modal
        open={evidenceModal !== null}
        onClose={closeEvidence}
        title={evidenceModal?.title || 'Event evidence'}
        size="large"
      >
        {evidenceModal && (
          <div className="event-evidence-viewer">
            <div className="va-zoom-toolbar">
              <div className="va-dims-badge">
                <Move size={13} />
                <span>
                  Original dimensions:{' '}
                  <b>
                    {evidenceDims.width > 0 && evidenceDims.height > 0
                      ? `${evidenceDims.width}×${evidenceDims.height}`
                      : 'Assessing…'}
                  </b>
                </span>
                <small>Uncropped view</small>
              </div>
              <div className="va-zoom-controls">
                <button
                  type="button"
                  className={`button va-btn-xs ${
                    evidenceZoomMode === 'fit' && Math.abs(evidenceZoom - 1.0) < 0.01
                      ? 'button-primary'
                      : 'button-secondary'
                  }`}
                  onClick={() => {
                    setEvidenceZoomMode('fit');
                    setEvidenceZoom(1.0);
                  }}
                >
                  Fit (Uncropped)
                </button>
                <button
                  type="button"
                  className={`button va-btn-xs ${
                    evidenceZoomMode === 'native' && Math.abs(evidenceZoom - 1.0) < 0.01
                      ? 'button-primary'
                      : 'button-secondary'
                  }`}
                  onClick={() => {
                    setEvidenceZoomMode('native');
                    setEvidenceZoom(1.0);
                  }}
                >
                  1:1 Actual
                </button>
                <button
                  type="button"
                  className="button button-secondary va-btn-xs"
                  disabled={evidenceZoom <= 0.25}
                  onClick={() =>
                    setEvidenceZoom((z) => Math.max(0.25, Number((z - 0.25).toFixed(2))))
                  }
                >
                  <ZoomOut size={13} />
                </button>
                <input
                  type="range"
                  className="va-zoom-slider"
                  min={0.25}
                  max={3.0}
                  step={0.05}
                  value={evidenceZoom}
                  onChange={(ev) => setEvidenceZoom(Number(ev.target.value))}
                  aria-label="Evidence zoom"
                />
                <span className="va-zoom-readout">{Math.round(evidenceZoom * 100)}%</span>
                <button
                  type="button"
                  className="button button-secondary va-btn-xs"
                  disabled={evidenceZoom >= 3.0}
                  onClick={() =>
                    setEvidenceZoom((z) => Math.min(3.0, Number((z + 0.25).toFixed(2))))
                  }
                >
                  <ZoomIn size={13} />
                </button>
              </div>
            </div>

            <div className="event-evidence-scroll-stage">
              <div className="va-video-scroll-canvas">
                {evidenceModal.kind === 'snapshot' ? (
                  <img
                    src={evidenceModal.url}
                    alt={evidenceModal.title}
                    className={evidenceZoomMode === 'fit' && evidenceZoom === 1 ? 'event-evidence-media' : 'va-sized-media'}
                    style={
                      evidenceDims.width > 0 && (evidenceZoomMode === 'native' || evidenceZoom !== 1)
                        ? {
                            width: `${Math.round(
                              (evidenceZoomMode === 'native'
                                ? evidenceDims.width
                                : Math.min(820 / evidenceDims.width, 520 / evidenceDims.height) *
                                  evidenceDims.width) * evidenceZoom,
                            )}px`,
                            height: `${Math.round(
                              (evidenceZoomMode === 'native'
                                ? evidenceDims.height
                                : Math.min(820 / evidenceDims.width, 520 / evidenceDims.height) *
                                  evidenceDims.height) * evidenceZoom,
                            )}px`,
                          }
                        : undefined
                    }
                    onLoad={(ev) => {
                      const nw = ev.currentTarget.naturalWidth;
                      const nh = ev.currentTarget.naturalHeight;
                      if (nw > 0 && nh > 0) setEvidenceDims({ width: nw, height: nh });
                    }}
                  />
                ) : (
                  <video
                    src={evidenceModal.url}
                    controls
                    autoPlay
                    playsInline
                    className={evidenceZoomMode === 'fit' && evidenceZoom === 1 ? 'event-evidence-media' : 'va-sized-media'}
                    style={
                      evidenceDims.width > 0 && (evidenceZoomMode === 'native' || evidenceZoom !== 1)
                        ? {
                            width: `${Math.round(
                              (evidenceZoomMode === 'native'
                                ? evidenceDims.width
                                : Math.min(820 / evidenceDims.width, 520 / evidenceDims.height) *
                                  evidenceDims.width) * evidenceZoom,
                            )}px`,
                            height: `${Math.round(
                              (evidenceZoomMode === 'native'
                                ? evidenceDims.height
                                : Math.min(820 / evidenceDims.width, 520 / evidenceDims.height) *
                                  evidenceDims.height) * evidenceZoom,
                            )}px`,
                          }
                        : undefined
                    }
                    onLoadedMetadata={(ev) => {
                      const vw = ev.currentTarget.videoWidth;
                      const vh = ev.currentTarget.videoHeight;
                      if (vw > 0 && vh > 0) setEvidenceDims({ width: vw, height: vh });
                    }}
                  />
                )}
              </div>
            </div>
          </div>
        )}
      </Modal>

    </div>
  );
}
