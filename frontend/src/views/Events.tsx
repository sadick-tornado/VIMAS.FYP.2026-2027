import {
  useCallback,
  useEffect,
  useState,
} from 'react';

import {
  Activity,
  Building2,
  Camera,
  Check,
  ChevronLeft,
  ChevronRight,
  Clock,
  Cloud,
  Download,
  Eye,
  FileJson,
  Flame,
  Image as ImageIcon,
  Layers,
  Lock,
  Move,
  RefreshCw,
  Search,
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
  type EventDetailResponse,
  type SiteRecord,
  type VimasEvent,
} from '../services/api';

import {
  EmptyState,
  LoadingIndicator,
  Modal,
  Notice,
  SecondaryHeader,
  StatusBadge,
  type PageKey,
  type SubTab,
} from '../components/ui';
import { TechnicalDetails } from '../components/Disclosure';
import {
  formatProvenanceLabel,
  formatReviewStatusLabel,
  formatTimestampQuality,
} from '../services/displayLabels';

const PAGE_LIMIT = 25;
const DETECTIONS_PAGE_LIMIT = 25;

function getStatusTone(
  status: string,
): 'neutral' | 'good' | 'warn' | 'bad' | 'blue' {
  switch (status.toLowerCase()) {
    case 'confirmed':
    case 'resolved':
    case 'closed':
      return 'good';
    case 'archived':
      return 'neutral';
    case 'acknowledged':
    case 'reviewed':
      return 'warn';
    case 'new':
    case 'proposed':
      return 'blue';
    case 'rejected':
    case 'failed':
    case 'error':
      return 'bad';
    default:
      return 'neutral';
  }
}

function getProvenanceTone(
  prov?: string,
): 'neutral' | 'good' | 'warn' | 'bad' | 'blue' {
  switch (String(prov || '').toUpperCase()) {
    case 'HUMAN_VERIFIED':
      return 'good';
    case 'HUMAN_REJECTED':
      return 'bad';
    case 'UNCERTAIN':
      return 'warn';
    case 'MODEL_PROPOSED':
    default:
      return 'warn';
  }
}

function getSeverityTone(
  severity?: string,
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

function formatSec(val?: number | null): string {
  if (typeof val !== 'number' || Number.isNaN(val)) return '—';
  const mins = Math.floor(val / 60);
  const rem = val - mins * 60;
  return `${String(mins).padStart(2, '0')}:${rem.toFixed(2).padStart(5, '0')}`;
}

function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export interface EventsProps {
  canReview?: boolean;
  onNavigate?: (page: PageKey) => void;
}

export default function Events({ canReview = true, onNavigate }: EventsProps) {
  const [events, setEvents] = useState<VimasEvent[] | null>(null);
  const [totalCount, setTotalCount] = useState<number>(0);
  const [offset, setOffset] = useState<number>(0);

  // Filters
  const [searchInput, setSearchInput] = useState<string>('');
  const [appliedSearch, setAppliedSearch] = useState<string>('');
  const [statusFilter, setStatusFilter] = useState<string>('');
  const [provenanceFilter, setProvenanceFilter] = useState<string>('');
  const [siteFilter, setSiteFilter] = useState<string>('');

  const [camerasById, setCamerasById] = useState<Record<string, string>>({});
  const [sites, setSites] = useState<SiteRecord[]>([]);

  const [busy, setBusy] = useState(false);
  const [updatingId, setUpdatingId] = useState<string | number | null>(null);

  // Snapshot / Clip viewer modal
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

  // F02 Event Detail, Provenance, Linked Detections/Tracks/Evidence & Human Review Inspector
  const [detailOpen, setDetailOpen] = useState<boolean>(false);
  const [detailLoading, setDetailLoading] = useState<boolean>(false);
  const [selectedDetail, setSelectedDetail] = useState<EventDetailResponse | null>(null);
  const [detOffset, setDetOffset] = useState<number>(0);

  // Append-only human review form
  const [reviewAction, setReviewAction] = useState<string>('CONFIRM');
  const [correctedClass, setCorrectedClass] = useState<string>('');
  const [adjStartSec, setAdjStartSec] = useState<string>('');
  const [adjEndSec, setAdjEndSec] = useState<string>('');
  const [reviewNotes, setReviewNotes] = useState<string>('');
  const [submittingReview, setSubmittingReview] = useState<boolean>(false);
  const [exportingFormat, setExportingFormat] = useState<'json' | 'jsonl' | null>(null);

  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  const load = useCallback(async () => {
    setBusy(true);
    setError('');
    try {
      const [eventsRes, camerasRes, sitesRes] = await Promise.allSettled([
        api.eventsPaginated({
          search: appliedSearch || undefined,
          status: statusFilter || undefined,
          provenance_status: provenanceFilter || undefined,
          site_id: siteFilter || undefined,
          limit: PAGE_LIMIT,
          offset,
        }),
        api.cameras(),
        api.sites({ status: 'ALL', limit: 100 }),
      ]);

      if (eventsRes.status === 'fulfilled') {
        setEvents(eventsRes.value.items || []);
        setTotalCount(eventsRes.value.total ?? (eventsRes.value.items?.length || 0));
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

      if (sitesRes.status === 'fulfilled') {
        setSites(sitesRes.value.items || []);
      }
    } catch (cause) {
      setEvents(null);
      setError(cause instanceof Error ? cause.message : 'Event feed unavailable.');
    } finally {
      setBusy(false);
    }
  }, [appliedSearch, offset, provenanceFilter, siteFilter, statusFilter]);

  useEffect(() => {
    void load();
  }, [load]);

  // Live WebSocket auto-refresh on event.created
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

  const openInspector = async (eventId: string | number, nextDetOffset = 0) => {
    setDetailOpen(true);
    setDetailLoading(true);
    setError('');
    try {
      const detail = await api.eventDetail(eventId, {
        detections_limit: DETECTIONS_PAGE_LIMIT,
        detections_offset: nextDetOffset,
      });
      setSelectedDetail(detail);
      setDetOffset(nextDetOffset);
      if (nextDetOffset === 0) {
        setCorrectedClass(detail.object_class || '');
        setAdjStartSec(
          typeof detail.start_timestamp_s === 'number' ? String(detail.start_timestamp_s) : '',
        );
        setAdjEndSec(
          typeof detail.end_timestamp_s === 'number' ? String(detail.end_timestamp_s) : '',
        );
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not load event provenance details.');
    } finally {
      setDetailLoading(false);
    }
  };

  const handleSubmitReview = async () => {
    if (!selectedDetail || !canReview || submittingReview) return;
    setSubmittingReview(true);
    setError('');
    setSuccess('');
    try {
      const newState: Record<string, unknown> = {};
      if (reviewAction === 'CORRECT_CLASS') {
        if (!correctedClass.trim()) {
          throw new Error('Provide the corrected class label before submitting CORRECT_CLASS.');
        }
        newState.corrected_class_name = correctedClass.trim();
      } else if (reviewAction === 'ADJUST_TIME_RANGE') {
        const s = Number(adjStartSec);
        const e = Number(adjEndSec);
        if (Number.isNaN(s) || Number.isNaN(e) || s < 0 || e < s) {
          throw new Error('Provide valid start and end seconds (0 <= start <= end).');
        }
        newState.start_timestamp_s = s;
        newState.end_timestamp_s = e;
      }

      const res = await api.addEventReview(selectedDetail.id, {
        action: reviewAction,
        new_state: newState,
        notes: reviewNotes.trim() || undefined,
      });
      setSelectedDetail(res.event);
      setReviewNotes('');
      setSuccess(`Recorded human review (${reviewAction}) without modifying original AI proposal.`);
      void load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not submit review decision.');
    } finally {
      setSubmittingReview(false);
    }
  };

  const handleExportEvent = async (format: 'json' | 'jsonl') => {
    if (!selectedDetail || exportingFormat) return;
    setExportingFormat(format);
    setError('');
    try {
      const { blob, filename } = await api.downloadF02Export({
        format,
        event_id: String(selectedDetail.id),
      });
      triggerBlobDownload(blob, filename);
      setSuccess(`Exported versioned ${format.toUpperCase()} evidence package (${filename}).`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not export event package.');
    } finally {
      setExportingFormat(null);
    }
  };

  const openEvidence = async (event: VimasEvent, kind: 'snapshot' | 'clip') => {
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
      setError(cause instanceof Error ? cause.message : `Could not load ${kind}.`);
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

  const update = async (event: VimasEvent, status: string) => {
    if (!canReview || updatingId !== null) return;
    setUpdatingId(event.id);
    setError('');
    setSuccess('');
    try {
      const updated = await api.updateEvent(event.id, status);
      setEvents(
        (current) =>
          current?.map((row) =>
            row.id === event.id
              ? {
                  ...row,
                  ...updated,
                  status: updated.status || status,
                }
              : row,
          ) ?? null,
      );
      if (selectedDetail && String(selectedDetail.id) === String(event.id)) {
        setSelectedDetail(updated);
      }
      setSuccess(`Event ${String(event.id).slice(0, 8)} lifecycle updated to ${status}.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'The event could not be updated.');
    } finally {
      setUpdatingId(null);
    }
  };

  const pageEvents = events?.length ?? 0;
  const unresolvedEvents =
    events?.filter((event) => {
      const st = String(event.lifecycle_state || event.status || '').toLowerCase();
      return !['resolved', 'archived', 'closed', 'rejected'].includes(st);
    }).length ?? 0;
  const humanVerifiedCount =
    events?.filter((event) => event.provenance_status === 'HUMAN_VERIFIED').length ?? 0;

  type EventTab = 'records' | 'search';
  const [activeTab, setActiveTab] = useState<EventTab>('records');

  const eventTabs: SubTab<EventTab>[] = [
    { id: 'records', label: 'Event Feed', icon: Clock, badge: totalCount || undefined },
    ...(onNavigate ? [{ id: 'search' as const, label: 'Smart Search', icon: Search }] : []),
  ];

  return (
    <div className="view">
      <SecondaryHeader<EventTab>
        tabs={eventTabs}
        activeTab={activeTab}
        onTabChange={(next) => {
          if (next === 'search' && onNavigate) {
            onNavigate('search');
            return;
          }
          setActiveTab(next);
        }}
        actions={
          <button
            type="button"
            className="button button-secondary button-sm"
            onClick={() => void load()}
            disabled={busy || updatingId !== null}
          >
            <RefreshCw size={14} className={busy ? 'spin' : ''} />
            Refresh
          </button>
        }
      />

      {error && <Notice kind="error">{error}</Notice>}
      {success && <Notice kind="success">{success}</Notice>}

      {false && (
        <section className="metric-grid events-metrics">
          <article className="metric-card">
            <div className="metric-label">
              Matching events
              <span className="metric-icon purple">
                <Activity size={17} />
              </span>
            </div>
            <div className="metric-value">{events === null ? '—' : totalCount}</div>
            <div className="metric-foot">Total canonical event records matching active filters</div>
          </article>

          <article className="metric-card">
            <div className="metric-label">
              Open on page
              <span className="metric-icon amber">
                <Clock size={17} />
              </span>
            </div>
            <div className="metric-value">{events === null ? '—' : unresolvedEvents}</div>
            <div className="metric-foot">Proposed, acknowledged, reviewed or confirmed on this page</div>
          </article>

          <article className="metric-card">
            <div className="metric-label">
              Human verified
              <span className="metric-icon green">
                <ShieldCheck size={17} />
              </span>
            </div>
            <div className="metric-value">{events === null ? '—' : humanVerifiedCount}</div>
            <div className="metric-foot">Explicitly confirmed by an operator (separate from AI proposals)</div>
          </article>

          <article className="metric-card">
            <div className="metric-label">
              Unified foundation
              <span className="metric-icon blue">
                <Layers size={17} />
              </span>
            </div>
            <div className="metric-value metric-status">
              <StatusBadge tone={events !== null ? 'good' : 'neutral'}>
                {events !== null ? 'Verified Ledger' : 'Unavailable'}
              </StatusBadge>
            </div>
            <div className="metric-foot">GET /api/observations/events</div>
          </article>
        </section>
      )}

      {activeTab === 'records' && (
        <section className="panel events-table-panel">
          <div className="panel-heading">
            <div>
              <h2>Candidate &amp; monitoring event records</h2>
              <p>
                {events === null
                  ? 'Waiting for event data'
                  : `Showing ${pageEvents} of ${totalCount} record${totalCount === 1 ? '' : 's'} · Model proposals remain separate from human verification`}
              </p>
            </div>

            <div className="events-header-actions">
              {busy && <LoadingIndicator size="small" label="Refreshing" />}
            </div>
          </div>

          {/* F02 Filter & Pagination Toolbar */}
          <div className="f02-filter-bar">
            <form
              className="sc-search"
              onSubmit={(ev) => {
                ev.preventDefault();
                setOffset(0);
                setAppliedSearch(searchInput.trim());
              }}
            >
              <Search size={14} />
              <input
                type="text"
                value={searchInput}
                onChange={(ev) => setSearchInput(ev.target.value)}
                placeholder="Search title or explanation…"
                aria-label="Search events"
              />
            </form>

            <select
              value={provenanceFilter}
              onChange={(ev) => {
                setOffset(0);
                setProvenanceFilter(ev.target.value);
              }}
              aria-label="Filter by provenance"
            >
              <option value="">All verification states</option>
              <option value="MODEL_PROPOSED">AI Detected</option>
              <option value="HUMAN_VERIFIED">Confirmed</option>
              <option value="HUMAN_REJECTED">Dismissed</option>
              <option value="UNCERTAIN">Needs Review</option>
            </select>

            <select
              value={statusFilter}
              onChange={(ev) => {
                setOffset(0);
                setStatusFilter(ev.target.value);
              }}
              aria-label="Filter by lifecycle state"
            >
              <option value="">All lifecycle states</option>
              <option value="proposed">proposed / new</option>
              <option value="acknowledged">acknowledged</option>
              <option value="reviewed">reviewed</option>
              <option value="confirmed">confirmed</option>
              <option value="rejected">rejected</option>
              <option value="closed">closed / resolved</option>
              <option value="archived">archived</option>
            </select>

            <select
              value={siteFilter}
              onChange={(ev) => {
                setOffset(0);
                setSiteFilter(ev.target.value);
              }}
              aria-label="Filter by site"
            >
              <option value="">All sites (including standalone)</option>
              {sites.map((s) => (
                <option key={String(s.id)} value={String(s.id)}>
                  {s.name} ({s.code})
                </option>
              ))}
            </select>

            {(appliedSearch || statusFilter || provenanceFilter || siteFilter) && (
              <button
                type="button"
                className="button button-secondary button-sm"
                onClick={() => {
                  setSearchInput('');
                  setAppliedSearch('');
                  setStatusFilter('');
                  setProvenanceFilter('');
                  setSiteFilter('');
                  setOffset(0);
                }}
              >
                Reset
              </button>
            )}
          </div>

          {events === null && busy ? (
            <div className="events-loading">
              <LoadingIndicator size="large" label="Loading event records" />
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
              title="No matching event records"
              description="No candidate or live-monitoring events matched the current filters."
            />
          ) : (
            <>
              <div className="table-wrap">
                <table className="events-data-table">
                  <thead>
                    <tr>
                      <th>Event</th>
                      <th>Camera &amp; Location</th>
                      <th>Verification</th>
                      <th>Time</th>
                      <th>Evidence</th>
                      <th>Status</th>
                      <th>Actions</th>
                    </tr>
                  </thead>

                  <tbody>
                    {events.map((event, index) => {
                      const status = String(event.status || 'proposed').toLowerCase();
                      const lifecycle = String(event.lifecycle_state || status).toLowerCase();
                      const isUpdating = updatingId === event.id;
                      const timestamp = event.occurred_at || event.timestamp || event.created_at;
                      const objectClass = String(event.object_class || '').toLowerCase();
                      const isFire = objectClass === 'fire';
                      const isSmoke = objectClass === 'smoke';

                      const cameraLabel =
                        event.camera_name ||
                        (event.camera_id != null
                          ? camerasById[String(event.camera_id)] || `Camera ${String(event.camera_id).slice(0, 8)}`
                          : null);

                      const siteZoneParts = [event.site_name, event.zone_name].filter(Boolean);
                      const confidenceText =
                        typeof event.confidence === 'number'
                          ? `${(event.confidence * 100).toFixed(1)}%`
                          : null;
                      const prov = event.provenance_status || 'MODEL_PROPOSED';
                      const revStatus = event.effective_review_status || 'UNREVIEWED';

                      return (
                        <tr
                          key={String(event.id ?? index)}
                          className={`event-table-row ${isFire ? 'is-hazard-fire' : isSmoke ? 'is-hazard-smoke' : ''}`}
                        >
                          <td>
                            <div className="event-name-cell">
                              <span
                                className={`event-row-icon ${isFire ? 'is-hazard-fire' : isSmoke ? 'is-hazard-smoke' : ''}`}
                              >
                                {isFire ? (
                                  <Flame size={15} />
                                ) : isSmoke ? (
                                  <Cloud size={15} />
                                ) : (
                                  <Activity size={15} />
                                )}
                              </span>

                              <div>
                                <b>{event.title || event.type || 'Untitled event'}</b>
                                <small className="cell-sub">
                                  {confidenceText ? `Confidence ${confidenceText}` : ''}
                                  {event.description || event.explanation
                                    ? `${confidenceText ? ' · ' : ''}${event.description || event.explanation}`
                                    : ''}
                                </small>
                              </div>
                            </div>
                          </td>

                          <td>
                            <div className="f02-context-cell">
                              {cameraLabel ? (
                                <span className="event-camera-cell">
                                  <Camera size={12} />
                                  {cameraLabel}
                                </span>
                              ) : (
                                <span className="cell-sub">
                                  {event.source_display_name || 'Standalone source (no camera)'}
                                </span>
                              )}
                              {siteZoneParts.length > 0 ? (
                                <small className="cell-sub">
                                  <Building2 size={11} style={{ verticalAlign: 'middle', marginRight: 4 }} />
                                  {siteZoneParts.join(' · ')}
                                </small>
                              ) : (
                                <small className="cell-sub">Site/zone: Not assigned</small>
                              )}
                            </div>
                          </td>

                          <td>
                            <div className="f02-badge-stack">
                              <StatusBadge tone={getProvenanceTone(prov)}>
                                {formatProvenanceLabel(prov)}
                              </StatusBadge>
                              <small className="cell-sub">
                                {formatReviewStatusLabel(revStatus)} ·{' '}
                                <StatusBadge tone={getSeverityTone(event.severity)}>
                                  {event.severity || 'informational'}
                                </StatusBadge>
                              </small>
                            </div>
                          </td>

                          <td>
                            <div className="f02-context-cell">
                              {typeof event.start_timestamp_s === 'number' ? (
                                <code>
                                  PTS {formatSec(event.start_timestamp_s)} →{' '}
                                  {formatSec(event.end_timestamp_s ?? event.start_timestamp_s)}
                                </code>
                              ) : (
                                <span className="cell-sub">Live wallclock</span>
                              )}
                              <small className="cell-sub">
                                {timestamp ? new Date(String(timestamp)).toLocaleString() : 'Unknown time'}
                                {event.source_timezone ? ` (${event.source_timezone})` : ''}
                              </small>
                              {event.timestamp_uncertain && (
                                <small className="f02-uncertain-note">
                                  Timestamp quality: {event.timestamp_quality || 'UNCERTAIN'}
                                </small>
                              )}
                            </div>
                          </td>

                          <td>
                            <div className="f02-linked-counts">
                              <span>{event.detections_count ?? 0} det</span>
                              <span>{event.tracks_count ?? 0} trk</span>
                              <span>{event.evidence_count ?? 0} evd</span>
                              <span>{event.reviews_count ?? 0} rev</span>
                              <div className="event-evidence-actions">
                                {event.snapshot_path && (
                                  <button
                                    type="button"
                                    className="button button-secondary va-btn-xs"
                                    onClick={() => void openEvidence(event, 'snapshot')}
                                    disabled={evidenceLoading}
                                  >
                                    <ImageIcon size={12} />
                                    Snap
                                  </button>
                                )}
                                {event.clip_path && (
                                  <button
                                    type="button"
                                    className="button button-secondary va-btn-xs"
                                    onClick={() => void openEvidence(event, 'clip')}
                                    disabled={evidenceLoading}
                                  >
                                    <Video size={12} />
                                    Clip
                                  </button>
                                )}
                              </div>
                            </div>
                          </td>

                          <td>
                            <StatusBadge tone={getStatusTone(status)}>{lifecycle}</StatusBadge>
                          </td>

                          <td>
                            <div className="f02-row-actions">
                              <button
                                type="button"
                                className="button button-secondary va-btn-xs"
                                onClick={() => void openInspector(event.id, 0)}
                              >
                                <Eye size={13} />
                                Inspect &amp; Review
                              </button>

                              {canReview && lifecycle !== 'archived' && (
                                <select
                                  className="compact-select"
                                  aria-label={`Update event ${event.id} status`}
                                  value={event.status || ''}
                                  disabled={updatingId !== null}
                                  onChange={(evChange) => {
                                    const nextStatus = evChange.target.value;
                                    if (nextStatus) {
                                      void update(event, nextStatus);
                                    }
                                  }}
                                >
                                  <option value="" disabled>
                                    Set state…
                                  </option>
                                  {[
                                    'proposed',
                                    'acknowledged',
                                    'reviewed',
                                    'confirmed',
                                    'rejected',
                                    'closed',
                                    'archived',
                                  ].map((opt) => (
                                    <option value={opt} key={opt}>
                                      {opt}
                                    </option>
                                  ))}
                                </select>
                              )}

                              {isUpdating && (
                                <RefreshCw size={13} className="spin event-update-spinner" />
                              )}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {totalCount > PAGE_LIMIT && (
                <div className="sc-pager" style={{ marginTop: 12 }}>
                  <span>
                    {offset + 1}–{Math.min(offset + PAGE_LIMIT, totalCount)} of {totalCount}
                  </span>
                  <button
                    type="button"
                    className="button button-secondary button-sm"
                    disabled={offset === 0 || busy}
                    onClick={() => setOffset((o) => Math.max(0, o - PAGE_LIMIT))}
                  >
                    <ChevronLeft size={14} /> Prev
                  </button>
                  <button
                    type="button"
                    className="button button-secondary button-sm"
                    disabled={offset + PAGE_LIMIT >= totalCount || busy}
                    onClick={() => setOffset((o) => o + PAGE_LIMIT)}
                  >
                    Next <ChevronRight size={14} />
                  </button>
                </div>
              )}
            </>
          )}
        </section>
      )}

      <div className="monitor-footnote">
        <ShieldCheck size={14} />
        <span>
          MODEL_PROPOSED observations remain immutable. Human review actions are recorded in append-only review history and audit logs.
        </span>
      </div>

      {/* =====================================================================
          MODAL 1: F02 UNIFIED PROVENANCE, EVIDENCE & HUMAN REVIEW INSPECTOR
          ===================================================================== */}
      <Modal
        open={detailOpen}
        onClose={() => {
          setDetailOpen(false);
          setSelectedDetail(null);
        }}
        title={
          selectedDetail
            ? `${selectedDetail.title || 'Candidate Event'} · Event Provenance`
            : 'Loading event provenance…'
        }
        size="large"
      >
        {detailLoading && !selectedDetail ? (
          <LoadingIndicator label="Loading linked detections, tracks, evidence, and review history" />
        ) : selectedDetail ? (
          <div className="f02-inspector">
            <div className="f02-inspector-banner">
              <div className="f02-badge-inline">
                <StatusBadge tone={getProvenanceTone(selectedDetail.provenance_status)}>
                  {formatProvenanceLabel(selectedDetail.provenance_status)}
                </StatusBadge>
                <StatusBadge tone={getStatusTone(String(selectedDetail.status || 'proposed'))}>
                  {selectedDetail.lifecycle_state || selectedDetail.status}
                </StatusBadge>
                <StatusBadge tone="neutral">
                  {formatReviewStatusLabel(selectedDetail.effective_review_status)}
                </StatusBadge>
              </div>
            </div>

            <div className="f02-card">
              <h4>Context</h4>
              <dl className="sc-details">
                <div>
                  <dt>Location</dt>
                  <dd>
                    {[
                      selectedDetail.site_name,
                      selectedDetail.area_name,
                      selectedDetail.zone_name,
                    ]
                      .filter(Boolean)
                      .join(' → ') || 'Not assigned'}
                  </dd>
                </div>
                <div>
                  <dt>Camera</dt>
                  <dd>{selectedDetail.camera_name || selectedDetail.source?.display_name || 'Not assigned'}</dd>
                </div>
                <div>
                  <dt>Timestamp</dt>
                  <dd>
                    {typeof selectedDetail.start_timestamp_s === 'number'
                      ? `${formatSec(selectedDetail.start_timestamp_s)} → ${formatSec(
                          selectedDetail.end_timestamp_s ?? selectedDetail.start_timestamp_s,
                        )}`
                      : 'Live clock observation'}
                    {formatTimestampQuality(selectedDetail.timestamp_quality).isApproximate ? (
                      <small className="cell-sub"> ({formatTimestampQuality(selectedDetail.timestamp_quality).label})</small>
                    ) : null}
                  </dd>
                </div>
              </dl>
            </div>

            {/* Evidence Assets */}
            <div className="f02-card">
              <h4>Evidence Files ({selectedDetail.evidence_assets.length})</h4>
              {selectedDetail.evidence_assets.length === 0 &&
              !selectedDetail.has_snapshot &&
              !selectedDetail.has_clip ? (
                <p className="form-hint">No evidence files are attached to this event.</p>
              ) : (
                <div className="f02-evidence-list">
                  {selectedDetail.evidence_assets.map((asset) => (
                    <div key={asset.id} className="f02-evidence-item">
                      <div>
                        <b>{asset.display_name}</b>{' '}
                        <StatusBadge tone={asset.is_original ? 'blue' : 'neutral'}>
                          {asset.is_original ? 'Original' : asset.asset_type}
                        </StatusBadge>
                        {asset.file_size_bytes ? (
                          <small className="cell-sub"> · {(asset.file_size_bytes / 1024).toFixed(1)} KB</small>
                        ) : null}
                      </div>
                      <a
                        className="button button-secondary va-btn-xs"
                        href={api.evidenceContentUrl(asset.id, true)}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        <Download size={12} /> Download
                      </a>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Technical Provenance, Raw Detections & JSON Export tucked behind progressive disclosure */}
            <TechnicalDetails
              summary="Technical details, model provenance & frame detections"
              badge={selectedDetail.detections.total}
            >
              <div className="f02-export-actions" style={{ marginBottom: 10 }}>
                <button
                  type="button"
                  className="button button-secondary va-btn-xs"
                  disabled={exportingFormat !== null}
                  onClick={() => void handleExportEvent('json')}
                >
                  <FileJson size={13} />
                  Export JSON
                </button>
                <button
                  type="button"
                  className="button button-secondary va-btn-xs"
                  disabled={exportingFormat !== null}
                  onClick={() => void handleExportEvent('jsonl')}
                >
                  <Download size={13} />
                  Export JSONL
                </button>
              </div>

              <div className="f02-grid-2" style={{ marginBottom: 10 }}>
                <div className="f02-card">
                  <h4>Source &amp; Timing Metadata</h4>
                  <dl className="sc-details">
                    <div>
                      <dt>Event ID</dt>
                      <dd><code>{selectedDetail.id}</code></dd>
                    </div>
                    <div>
                      <dt>Source URI</dt>
                      <dd><small>{selectedDetail.source?.original_uri || '—'}</small></dd>
                    </div>
                    <div>
                      <dt>Timing Quality</dt>
                      <dd>
                        <code>{selectedDetail.timestamp_quality || 'UNKNOWN'}</code>
                        {selectedDetail.time_base
                          ? ` (${selectedDetail.time_base.num}/${selectedDetail.time_base.den})`
                          : ''}
                      </dd>
                    </div>
                  </dl>
                </div>

                <div className="f02-card">
                  <h4>AI Model Snapshot</h4>
                  {selectedDetail.model_snapshot ? (
                    <dl className="sc-details">
                      <div>
                        <dt>Model</dt>
                        <dd>
                          <b>{selectedDetail.model_snapshot.model_name}</b> (
                          <code>{selectedDetail.model_snapshot.model_role}</code> ·{' '}
                          <code>{selectedDetail.model_snapshot.model_format.toUpperCase()}</code>)
                        </dd>
                      </div>
                      <div>
                        <dt>Weights SHA-256</dt>
                        <dd>
                          <code>
                            {selectedDetail.model_snapshot.model_sha256
                              ? `${selectedDetail.model_snapshot.model_sha256.slice(0, 16)}…`
                              : 'Not recorded'}
                          </code>
                        </dd>
                      </div>
                      <div>
                        <dt>Thresholds</dt>
                        <dd>
                          conf={selectedDetail.model_snapshot.confidence_threshold} · iou=
                          {selectedDetail.model_snapshot.iou_threshold} · imgsz=
                          {selectedDetail.model_snapshot.input_size}
                        </dd>
                      </div>
                    </dl>
                  ) : (
                    <p className="form-hint">No model snapshot attached.</p>
                  )}
                </div>
              </div>

              {selectedDetail.tracks.length > 0 && (
                <div className="f02-tracks-strip" style={{ marginBottom: 8 }}>
                  {selectedDetail.tracks.map((tr) => (
                    <span key={tr.id} className="sc-chip" title={tr.scope_notice}>
                      Track #{tr.tracker_track_id} ({tr.class_name} · {tr.observation_count} obs)
                    </span>
                  ))}
                </div>
              )}

              {selectedDetail.detections.items.length === 0 ? (
                <p className="form-hint">No individual frame-level detection rows linked.</p>
              ) : (
                <>
                  <div className="table-wrap" style={{ maxHeight: 210, overflowY: 'auto' }}>
                    <table className="sc-table">
                      <thead>
                        <tr>
                          <th>Frame</th>
                          <th>Source Time</th>
                          <th>Quality</th>
                          <th>Model</th>
                          <th>Class</th>
                          <th>Conf</th>
                          <th>Bounding Box</th>
                        </tr>
                      </thead>
                      <tbody>
                        {selectedDetail.detections.items.map((d) => (
                          <tr key={d.id}>
                            <td>{d.source_frame_index != null ? `#${d.source_frame_index}` : '—'}</td>
                            <td>
                              <code>
                                {d.source_timestamp_s != null ? formatSec(d.source_timestamp_s) : '—'}
                                {d.source_pts != null ? ` (pts=${d.source_pts})` : ''}
                              </code>
                            </td>
                            <td><code>{d.timestamp_quality}</code></td>
                            <td>{d.model_name || d.model_role}</td>
                            <td><b>{d.class_name}</b></td>
                            <td>{(d.confidence * 100).toFixed(1)}%</td>
                            <td>
                              <code>
                                ({d.bbox.x1.toFixed(2)}, {d.bbox.y1.toFixed(2)})→(
                                {d.bbox.x2.toFixed(2)}, {d.bbox.y2.toFixed(2)})
                              </code>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {selectedDetail.detections.total > DETECTIONS_PAGE_LIMIT && (
                    <div className="sc-pager" style={{ marginTop: 8 }}>
                      <span>
                        Detections {detOffset + 1}–
                        {Math.min(detOffset + DETECTIONS_PAGE_LIMIT, selectedDetail.detections.total)}{' '}
                        of {selectedDetail.detections.total}
                      </span>
                      <button
                        type="button"
                        className="button button-secondary va-btn-xs"
                        disabled={detOffset === 0 || detailLoading}
                        onClick={() =>
                          void openInspector(
                            selectedDetail.id,
                            Math.max(0, detOffset - DETECTIONS_PAGE_LIMIT),
                          )
                        }
                      >
                        Prev
                      </button>
                      <button
                        type="button"
                        className="button button-secondary va-btn-xs"
                        disabled={
                          detOffset + DETECTIONS_PAGE_LIMIT >= selectedDetail.detections.total ||
                          detailLoading
                        }
                        onClick={() =>
                          void openInspector(selectedDetail.id, detOffset + DETECTIONS_PAGE_LIMIT)
                        }
                      >
                        Next
                      </button>
                    </div>
                  )}
                </>
              )}
            </TechnicalDetails>

            {/* Append-Only Human Review History & Action Form */}
            <div className="f02-grid-2">
              <div className="f02-card">
                <h4>Append-Only Review History ({selectedDetail.reviews.length})</h4>
                {selectedDetail.reviews.length === 0 ? (
                  <p className="form-hint">
                    No human review decisions recorded yet. This event remains unverified.
                  </p>
                ) : (
                  <div className="f02-review-list">
                    {selectedDetail.reviews.map((rev) => (
                      <div key={rev.id} className="f02-review-entry">
                        <div className="f02-review-entry-head">
                          <StatusBadge tone="blue">{rev.action}</StatusBadge>
                          <small>
                            {rev.reviewer_name || rev.reviewer_email || 'Operator'} ·{' '}
                            {rev.created_at ? new Date(rev.created_at).toLocaleString() : ''}
                          </small>
                        </div>
                        {rev.notes && <p>{rev.notes}</p>}
                        {Object.keys(rev.new_state || {}).length > 0 && (
                          <code>{JSON.stringify(rev.new_state)}</code>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="f02-card">
                <h4>Record Human Review Decision</h4>
                {!canReview ? (
                  <div className="sc-advisory">
                    <Lock size={15} />
                    <span>
                      Your account has read-only Viewer permissions. Only Operator and Administrator
                      accounts can record event review decisions.
                    </span>
                  </div>
                ) : (
                  <div className="sc-form">
                    <label className="sc-field">
                      <span className="sc-field-label">Decision / Action</span>
                      <select
                        value={reviewAction}
                        onChange={(ev) => setReviewAction(ev.target.value)}
                      >
                        <option value="CONFIRM">CONFIRM (Mark HUMAN_VERIFIED)</option>
                        <option value="REJECT">REJECT (Mark False Alarm)</option>
                        <option value="MARK_UNCERTAIN">MARK_UNCERTAIN</option>
                        <option value="CORRECT_CLASS">CORRECT_CLASS (Keep AI prediction intact)</option>
                        <option value="ADJUST_TIME_RANGE">ADJUST_TIME_RANGE</option>
                        <option value="ACKNOWLEDGE">ACKNOWLEDGE</option>
                        <option value="CLOSE">CLOSE</option>
                        <option value="ADD_NOTE">ADD_NOTE</option>
                      </select>
                    </label>

                    {reviewAction === 'CORRECT_CLASS' && (
                      <label className="sc-field">
                        <span className="sc-field-label">Corrected Class Label</span>
                        <input
                          type="text"
                          value={correctedClass}
                          onChange={(ev) => setCorrectedClass(ev.target.value)}
                          placeholder="e.g. smoke, fire, steam_false_positive"
                        />
                      </label>
                    )}

                    {reviewAction === 'ADJUST_TIME_RANGE' && (
                      <div className="f02-grid-2">
                        <label className="sc-field">
                          <span className="sc-field-label">Start (seconds)</span>
                          <input
                            type="number"
                            min={0}
                            step={0.05}
                            value={adjStartSec}
                            onChange={(ev) => setAdjStartSec(ev.target.value)}
                          />
                        </label>
                        <label className="sc-field">
                          <span className="sc-field-label">End (seconds)</span>
                          <input
                            type="number"
                            min={0}
                            step={0.05}
                            value={adjEndSec}
                            onChange={(ev) => setAdjEndSec(ev.target.value)}
                          />
                        </label>
                      </div>
                    )}

                    <label className="sc-field">
                      <span className="sc-field-label">Reviewer Notes / Reason</span>
                      <textarea
                        rows={2}
                        value={reviewNotes}
                        onChange={(ev) => setReviewNotes(ev.target.value)}
                        placeholder="Document assessment reason (stored separately from AI prediction)…"
                      />
                    </label>

                    <button
                      type="button"
                      className="button button-primary"
                      disabled={submittingReview}
                      onClick={() => void handleSubmitReview()}
                    >
                      <ShieldCheck size={15} />
                      {submittingReview ? 'Saving review…' : 'Append Human Review'}
                    </button>
                  </div>
                )}
              </div>
            </div>
          </div>
        ) : null}
      </Modal>

      {/* =====================================================================
          MODAL 2: SNAPSHOT / CLIP ZOOM VIEWER
          ===================================================================== */}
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
                    className={
                      evidenceZoomMode === 'fit' && evidenceZoom === 1
                        ? 'event-evidence-media'
                        : 'va-sized-media'
                    }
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
                    className={
                      evidenceZoomMode === 'fit' && evidenceZoom === 1
                        ? 'event-evidence-media'
                        : 'va-sized-media'
                    }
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
