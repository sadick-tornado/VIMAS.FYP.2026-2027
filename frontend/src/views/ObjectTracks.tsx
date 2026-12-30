/**
 * F08 — Object & Track Intelligence Workspace.
 *
 * Strictly source-scoped track exploration, lifecycle & timestamp-quality
 * diagnostics, gap-aware image-relative SVG trajectory rendering, class-aware
 * counts (detections != session tracks != identity), bounded same-camera
 * image-space proximity, and strict installed-model capability reporting.
 *
 * Never starts live camera preview streams automatically, never fabricates
 * appearance attributes or thumbnails, and never merges IDs across sources.
 */

import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  ExternalLink,
  GitBranch,
  Info,
  Layers,
  RefreshCw,
  ShieldAlert,
} from 'lucide-react';
import {
  api,
  type TrackDetailResponse,
  type TrackListItem,
  type TrackProximityResponse,
  type TrackSearchPayload,
  type TracksMetaResponse,
  type TrackStatsResponse,
  type User,
} from '../services/api';
import {
  IMAGE_DIRECTION_LABELS,
  buildTrackToSearchHandoff,
  buildTrajectorySvgData,
  continuityMeta,
  formatTrackDuration,
} from '../services/trackHelpers';
import { detectLocalTimezone, type SearchFilterState } from '../services/searchHelpers';
import { SecondaryHeader, type PageKey, type SubTab } from '../components/ui';
import { TechnicalDetails } from '../components/Disclosure';

type ActiveTab = 'explorer' | 'proximity' | 'capabilities';

interface ObjectTracksProps {
  user: User | null;
  onNavigate: (page: PageKey) => void;
  onOpenSearchWithFilters?: (filters: SearchFilterState) => void;
}

const PAGE_SIZE = 25;

export default function ObjectTracks({
  user,
  onNavigate,
  onOpenSearchWithFilters,
}: ObjectTracksProps) {
  const [tab, setTab] = useState<ActiveTab>('explorer');
  const [meta, setMeta] = useState<TracksMetaResponse | null>(null);
  const [metaError, setMetaError] = useState<string | null>(null);

  // Filters
  const [siteId, setSiteId] = useState('');
  const [areaId, setAreaId] = useState('');
  const [zoneId, setZoneId] = useState('');
  const [cameraId, setCameraId] = useState('');
  const [sourceId, setSourceId] = useState('');
  const [modelRole, setModelRole] = useState('');
  const [className, setClassName] = useState('');
  const [minObs, setMinObs] = useState('');
  const [hasEvents, setHasEvents] = useState<'' | 'true' | 'false'>('');
  const [sortBy, setSortBy] = useState<NonNullable<TrackSearchPayload['sort_by']>>('first_observed_desc');
  const [offset, setOffset] = useState(0);

  // Explorer data
  const [tracks, setTracks] = useState<TrackListItem[]>([]);
  const [total, setTotal] = useState(0);
  const [stats, setStats] = useState<TrackStatsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Detail inspector
  const [selectedTrackId, setSelectedTrackId] = useState<string | null>(null);
  const [detail, setDetail] = useState<TrackDetailResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [gapThresholdS, setGapThresholdS] = useState<number>(3.0);

  // Same-camera proximity state
  const [proxSourceId, setProxSourceId] = useState('');
  const [proxScope, setProxScope] = useState('');
  const [proxDist, setProxDist] = useState(0.15);
  const [proxTimeTol, setProxTimeTol] = useState(0.5);
  const [proxMinObs, setProxMinObs] = useState(2);
  const [proxResult, setProxResult] = useState<TrackProximityResponse | null>(null);
  const [proxLoading, setProxLoading] = useState(false);
  const [proxError, setProxError] = useState<string | null>(null);

  const loadMeta = useCallback(async () => {
    try {
      setMetaError(null);
      const m = await api.tracksMeta();
      setMeta(m);
      if (m.sources.length > 0 && !proxSourceId) {
        setProxSourceId(m.sources[0].id);
      }
    } catch (err) {
      setMetaError(err instanceof Error ? err.message : 'Failed to load track capabilities metadata.');
    }
  }, [proxSourceId]);

  useEffect(() => {
    void loadMeta();
  }, [loadMeta]);

  const buildPayload = useCallback(
    (nextOffset: number): TrackSearchPayload => ({
      site_id: siteId || null,
      area_id: areaId || null,
      zone_id: zoneId || null,
      camera_id: cameraId || null,
      source_id: sourceId || null,
      model_role: modelRole || null,
      class_names: className ? [className] : [],
      min_observations: minObs ? Math.max(1, Number(minObs)) : null,
      has_events: hasEvents === 'true' ? true : hasEvents === 'false' ? false : null,
      sort_by: sortBy,
      timezone_name: detectLocalTimezone(),
      limit: PAGE_SIZE,
      offset: nextOffset,
    }),
    [siteId, areaId, zoneId, cameraId, sourceId, modelRole, className, minObs, hasEvents, sortBy],
  );

  const fetchTracksAndStats = useCallback(
    async (nextOffset = offset) => {
      setLoading(true);
      setError(null);
      try {
        const searchPayload = buildPayload(nextOffset);
        const statsPayload = {
          site_id: searchPayload.site_id,
          area_id: searchPayload.area_id,
          zone_id: searchPayload.zone_id,
          camera_id: searchPayload.camera_id,
          source_id: searchPayload.source_id,
          model_role: searchPayload.model_role,
          class_names: searchPayload.class_names,
          timezone_name: searchPayload.timezone_name,
        };
        const [listRes, statsRes] = await Promise.all([
          api.tracksSearch(searchPayload),
          api.tracksStats(statsPayload),
        ]);
        setTracks(listRes.items);
        setTotal(listRes.total);
        setStats(statsRes);
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Could not load source-scoped tracks.');
      } finally {
        setLoading(false);
      }
    },
    [buildPayload, offset],
  );

  useEffect(() => {
    void fetchTracksAndStats(offset);
  }, [fetchTracksAndStats, offset]);

  const loadTrackDetail = useCallback(
    async (trackId: string, gapS = gapThresholdS) => {
      setSelectedTrackId(trackId);
      setDetailLoading(true);
      setDetailError(null);
      try {
        const res = await api.trackDetail(trackId, { gap_threshold_s: gapS, max_points: 150 });
        setDetail(res);
      } catch (err) {
        setDetailError(err instanceof Error ? err.message : 'Could not load track detail.');
        setDetail(null);
      } finally {
        setDetailLoading(false);
      }
    },
    [gapThresholdS],
  );

  const runProximity = async () => {
    if (!proxSourceId && !proxScope) {
      setProxError('Select a single source or track scope first; cross-camera proximity is not permitted.');
      return;
    }
    setProxLoading(true);
    setProxError(null);
    try {
      const res = await api.tracksProximity({
        source_id: proxSourceId || null,
        track_scope: proxScope || null,
        distance_threshold_norm: proxDist,
        time_tolerance_s: proxTimeTol,
        min_cooccurrence_observations: proxMinObs,
        gap_threshold_s: gapThresholdS,
      });
      setProxResult(res);
    } catch (err) {
      setProxError(err instanceof Error ? err.message : 'Could not compute image-space proximity.');
    } finally {
      setProxLoading(false);
    }
  };

  const clearFilters = () => {
    setSiteId('');
    setAreaId('');
    setZoneId('');
    setCameraId('');
    setSourceId('');
    setModelRole('');
    setClassName('');
    setMinObs('');
    setHasEvents('');
    setSortBy('first_observed_desc');
    setOffset(0);
  };

  const svgData = useMemo(
    () => (detail ? buildTrajectorySvgData(detail.trajectory.segments, 480, 270) : null),
    [detail],
  );

  const filteredAreas = useMemo(
    () => (meta?.areas || []).filter((a) => !siteId || a.site_id === siteId),
    [meta, siteId],
  );
  const filteredZones = useMemo(
    () => (meta?.zones || []).filter((z) => (!siteId || z.site_id === siteId) && (!areaId || z.area_id === areaId)),
    [meta, siteId, areaId],
  );
  const filteredCameras = useMemo(
    () => (meta?.cameras || []).filter((c) => !siteId || c.site_id === siteId),
    [meta, siteId],
  );

  const pageNum = Math.floor(offset / PAGE_SIZE) + 1;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  const trackTabs: SubTab<ActiveTab>[] = [
    { id: 'explorer', label: 'Track Explorer', icon: Layers, badge: total },
    { id: 'proximity', label: 'Image-Space Proximity', icon: GitBranch },
    { id: 'capabilities', label: 'Model Capabilities', icon: ShieldAlert },
  ];

  return (
    <div className="view f08-page">
      <SecondaryHeader<ActiveTab>
        tabs={trackTabs}
        activeTab={tab}
        onTabChange={setTab}
        actions={
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => void fetchTracksAndStats(offset)}>
            <RefreshCw size={14} /> Refresh
          </button>
        }
      />

      {metaError && (
        <div className="f08-banner warn" role="alert">
          <AlertTriangle size={15} aria-hidden="true" /> {metaError}
        </div>
      )}

      {tab === 'explorer' && (
        <>
          {/* Class-aware KPI strip keeping detections, tracks, and identity strictly separate */}
          <div className="f08-kpi-grid">
            <div className="f08-kpi-card">
              <div className="f08-kpi-label">Frame-Level Detections</div>
              <div className="f08-kpi-value">{stats ? stats.summary.frame_detections_total.toLocaleString() : '—'}</div>
              <div className="f08-kpi-note">Per-frame model outputs (not unique people/vehicles)</div>
            </div>
            <div className="f08-kpi-card">
              <div className="f08-kpi-label">Session-Scoped Tracks</div>
              <div className="f08-kpi-value">{stats ? stats.summary.distinct_session_tracks_total.toLocaleString() : '—'}</div>
              <div className="f08-kpi-note">Per-camera session tracks</div>
            </div>
            <div className="f08-kpi-card">
              <div className="f08-kpi-label">Track Observations</div>
              <div className="f08-kpi-value">{stats ? stats.summary.track_observations_total.toLocaleString() : '—'}</div>
              <div className="f08-kpi-note">Persisted track-to-detection links in scope</div>
            </div>
            <div className="f08-kpi-card muted">
              <div className="f08-kpi-label">Unique Real-World Objects</div>
              <div className="f08-kpi-value">Not measurable</div>
              <div className="f08-kpi-note">No biometric or cross-camera identity matching</div>
            </div>
          </div>

          {/* Filter bar */}
          <section className="f08-card f08-filters" aria-label="Track filters">
            <div className="f08-filter-grid">
              <label>
                <span>Site</span>
                <select
                  value={siteId}
                  onChange={(e) => {
                    setSiteId(e.target.value);
                    setAreaId('');
                    setZoneId('');
                    setCameraId('');
                    setOffset(0);
                  }}
                >
                  <option value="">All authorized sites</option>
                  {(meta?.sites || []).map((s) => (
                    <option key={s.id} value={s.id}>{s.name}</option>
                  ))}
                </select>
              </label>

              <label>
                <span>Camera</span>
                <select value={cameraId} onChange={(e) => { setCameraId(e.target.value); setOffset(0); }}>
                  <option value="">All cameras</option>
                  {filteredCameras.map((c) => (
                    <option key={c.id} value={c.id}>{c.name}</option>
                  ))}
                </select>
              </label>

              <label>
                <span>Detected Class</span>
                <select value={className} onChange={(e) => { setClassName(e.target.value); setOffset(0); }}>
                  <option value="">All classes</option>
                  {(meta?.observed_classes || []).map((c) => (
                    <option key={`${c.model_role}:${c.class_name}`} value={c.class_name}>
                      {c.class_name} ({c.track_count})
                    </option>
                  ))}
                </select>
              </label>

              <label>
                <span>Sort By</span>
                <select
                  value={sortBy}
                  onChange={(e) => {
                    setSortBy(e.target.value as NonNullable<TrackSearchPayload['sort_by']>);
                    setOffset(0);
                  }}
                >
                  <option value="first_observed_desc">Newest first</option>
                  <option value="first_observed_asc">Oldest first</option>
                  <option value="observations_desc">Most observations</option>
                  <option value="confidence_desc">Highest confidence</option>
                </select>
              </label>
            </div>

            <TechnicalDetails summary="More filters (Area, Zone, Source, Model, Linked Events)">
              <div className="f08-filter-grid">
                <label>
                  <span>Area</span>
                  <select value={areaId} onChange={(e) => { setAreaId(e.target.value); setZoneId(''); setOffset(0); }}>
                    <option value="">All areas</option>
                    {filteredAreas.map((a) => (
                      <option key={a.id} value={a.id}>{a.name}</option>
                    ))}
                  </select>
                </label>

                <label>
                  <span>Zone</span>
                  <select value={zoneId} onChange={(e) => { setZoneId(e.target.value); setOffset(0); }}>
                    <option value="">All zones</option>
                    {filteredZones.map((z) => (
                      <option key={z.id} value={z.id}>{z.name}</option>
                    ))}
                  </select>
                </label>

                <label>
                  <span>Media Source</span>
                  <select value={sourceId} onChange={(e) => { setSourceId(e.target.value); setOffset(0); }}>
                    <option value="">All sources</option>
                    {(meta?.sources || []).map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.display_name} ({s.track_count} tracks)
                      </option>
                    ))}
                  </select>
                </label>

                <label>
                  <span>Model Role</span>
                  <select value={modelRole} onChange={(e) => { setModelRole(e.target.value); setOffset(0); }}>
                    <option value="">All models</option>
                    <option value="general">General</option>
                    <option value="fire_smoke">Fire &amp; Smoke</option>
                  </select>
                </label>

                <label>
                  <span>Min Observations</span>
                  <input
                    type="number"
                    min={1}
                    placeholder="Any"
                    value={minObs}
                    onChange={(e) => { setMinObs(e.target.value); setOffset(0); }}
                  />
                </label>

                <label>
                  <span>Linked Events</span>
                  <select value={hasEvents} onChange={(e) => { setHasEvents(e.target.value as '' | 'true' | 'false'); setOffset(0); }}>
                    <option value="">Any</option>
                    <option value="true">Has linked events</option>
                    <option value="false">No linked events</option>
                  </select>
                </label>
              </div>
            </TechnicalDetails>

            <div className="f08-filter-actions">
              <button type="button" className="btn-secondary" onClick={clearFilters}>Clear filters</button>
              <button type="button" className="btn-primary" onClick={() => void fetchTracksAndStats(offset)}>
                <RefreshCw size={14} aria-hidden="true" /> Refresh
              </button>
              {user && (
                <span className="f08-scope-pill">
                  Scope: {user.role === 'admin' ? 'All sources (admin)' : 'Shared cameras + your analysis jobs'}
                </span>
              )}
            </div>
          </section>

          {error && (
            <div className="f08-banner warn" role="alert">
              <AlertTriangle size={15} aria-hidden="true" /> {error}
            </div>
          )}

          {/* Split explorer layout: Track List (left) + Detail & Trajectory Inspector (right) */}
          <div className="f08-split">
            <section className="f08-card f08-list-panel" aria-label="Source-scoped tracks">
              <div className="f08-panel-head">
                <h2>Source-Scoped Tracks ({total.toLocaleString()})</h2>
                <span className="f08-muted-xs">Page {pageNum} / {totalPages}</span>
              </div>

              {loading ? (
                <p className="f08-empty">Loading authorized tracks…</p>
              ) : tracks.length === 0 ? (
                <p className="f08-empty">
                  No persisted tracks match the current filters. Tracks are populated from completed video analysis jobs or live monitoring sessions.
                </p>
              ) : (
                <div className="f08-table-wrap">
                  <table className="f08-table">
                    <thead>
                      <tr>
                        <th>Source-Scoped Track</th>
                        <th>Class / Model</th>
                        <th>Obs</th>
                        <th>Duration</th>
                        <th>Conf</th>
                        <th>Events</th>
                      </tr>
                    </thead>
                    <tbody>
                      {tracks.map((tr) => {
                        const selected = tr.id === selectedTrackId;
                        return (
                          <tr
                            key={tr.id}
                            className={selected ? 'selected' : ''}
                            tabIndex={0}
                            onClick={() => void loadTrackDetail(tr.id)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter' || e.key === ' ') {
                                e.preventDefault();
                                void loadTrackDetail(tr.id);
                              }
                            }}
                          >
                            <td>
                              <div className="f08-track-id-cell">
                                <strong>{tr.tracker_track_id}</strong>
                                <span className="f08-scope-tag" title={tr.track_scope}>{tr.track_scope}</span>
                              </div>
                              <div className="f08-muted-xs">
                                {tr.source_display_name || tr.camera_name || tr.source_id.slice(0, 8)}
                              </div>
                            </td>
                            <td>
                              <span className="f08-class-badge">{tr.class_name}</span>
                              <div className="f08-muted-xs">{tr.model_role}</div>
                            </td>
                            <td>{tr.observation_count}</td>
                            <td>
                              {formatTrackDuration(
                                tr.duration_s,
                                tr.has_uncertain_timestamps
                                  ? 'uncertain_timestamps'
                                  : tr.observation_count < 2
                                    ? 'single_or_no_observation'
                                    : 'authoritative',
                              )}
                            </td>
                            <td>{tr.mean_confidence !== null ? `${Math.round(tr.mean_confidence * 100)}%` : '—'}</td>
                            <td>{tr.linked_event_count}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}

              <div className="f08-pagination">
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={offset === 0 || loading}
                  onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                >
                  Previous
                </button>
                <span className="f08-muted-xs">
                  Showing {tracks.length === 0 ? 0 : offset + 1}–{offset + tracks.length} of {total}
                </span>
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={offset + PAGE_SIZE >= total || loading}
                  onClick={() => setOffset(offset + PAGE_SIZE)}
                >
                  Next
                </button>
              </div>
            </section>

            {/* Track Detail Inspector */}
            <section className="f08-card f08-detail-panel" aria-label="Track detail inspector">
              {!selectedTrackId && (
                <div className="f08-empty">
                  Select a source-scoped track from the list to inspect its lifecycle, timestamp quality,
                  bounded image-relative trajectory, linked F05 events, and F02 evidence.
                </div>
              )}
              {detailLoading && <div className="f08-empty">Loading track trajectory and provenance…</div>}
              {detailError && (
                <div className="f08-banner warn" role="alert">
                  <AlertTriangle size={15} aria-hidden="true" /> {detailError}
                </div>
              )}

              {detail && !detailLoading && (
                <div className="f08-detail-body">
                  <div className="f08-panel-head">
                    <div>
                      <h2>
                        {detail.tracker_track_id} · <span className="f08-class-badge">{detail.class_name}</span>
                      </h2>
                      <div className="f08-muted-xs">
                        Scope: <code>{detail.track_scope}</code> · Tracker: <code>{detail.tracker_type}</code>
                      </div>
                    </div>
                    {onOpenSearchWithFilters && (
                      <button
                        type="button"
                        className="btn-secondary"
                        onClick={() => {
                          onOpenSearchWithFilters(
                            buildTrackToSearchHandoff(detail.id, {
                              siteId: detail.context.site_id,
                              cameraId: detail.context.camera_inventory_id || detail.context.camera_id,
                            }),
                          );
                          onNavigate('search');
                        }}
                      >
                        <ExternalLink size={14} aria-hidden="true" /> View in Event Search
                      </button>
                    )}
                  </div>

                  <div className="f08-banner info">
                    <Info size={14} aria-hidden="true" /> {detail.scope_notice}
                  </div>

                  {/* Lifecycle & Continuity Diagnostics */}
                  <div className="f08-detail-grid">
                    <div>
                      <span className="f08-muted-xs">First / Last Timestamp</span>
                      <div>
                        {detail.lifecycle.first_timestamp_s !== null ? `${detail.lifecycle.first_timestamp_s.toFixed(2)}s` : '—'}
                        {' → '}
                        {detail.lifecycle.last_timestamp_s !== null ? `${detail.lifecycle.last_timestamp_s.toFixed(2)}s` : '—'}
                      </div>
                      <div className="f08-muted-xs">Last observed ≠ confirmed exit</div>
                    </div>
                    <div>
                      <span className="f08-muted-xs">Authoritative Duration</span>
                      <div>{formatTrackDuration(detail.lifecycle.duration_s, detail.lifecycle.duration_status)}</div>
                      {detail.lifecycle.continuous_observed_duration_s !== null && detail.lifecycle.gap_count > 0 && (
                        <div className="f08-muted-xs">
                          Continuous only: {detail.lifecycle.continuous_observed_duration_s.toFixed(2)}s
                        </div>
                      )}
                    </div>
                    <div>
                      <span className="f08-muted-xs">Continuity Status</span>
                      <div>
                        <span className={`f08-badge ${continuityMeta(detail.lifecycle.continuity_status).tone}`}>
                          {continuityMeta(detail.lifecycle.continuity_status).label}
                        </span>
                      </div>
                      <div className="f08-muted-xs">
                        {detail.lifecycle.segment_count} segment(s), {detail.lifecycle.gap_count} gap(s)
                      </div>
                    </div>
                    <div>
                      <span className="f08-muted-xs">Detection Confidence (min / mean / max)</span>
                      <div>
                        {detail.lifecycle.confidence_stats.min !== null
                          ? `${Math.round(detail.lifecycle.confidence_stats.min * 100)}% / ${Math.round((detail.lifecycle.confidence_stats.mean || 0) * 100)}% / ${Math.round((detail.lifecycle.confidence_stats.max || 0) * 100)}%`
                          : '—'}
                      </div>
                      <div className="f08-muted-xs">Termination: {detail.lifecycle.termination_reason}</div>
                    </div>
                  </div>

                  {detail.lifecycle.has_uncertain_timestamps && (
                    <div className="f08-banner warn">
                      <AlertTriangle size={14} aria-hidden="true" /> Track contains uncertain or fallback timestamps; authoritative duration is withheld.
                    </div>
                  )}

                  {/* Bounded Image-Relative SVG Trajectory */}
                  <div className="f08-traj-box">
                    <div className="f08-panel-head">
                      <h3>Image-Relative Trajectory (<code>normalized_image_xy</code>)</h3>
                      <label className="f08-inline-ctrl">
                        Gap break:
                        <select
                          value={gapThresholdS}
                          onChange={(e) => {
                            const nextGap = Number(e.target.value);
                            setGapThresholdS(nextGap);
                            void loadTrackDetail(detail.id, nextGap);
                          }}
                        >
                          <option value={1}>1.0s</option>
                          <option value={3}>3.0s</option>
                          <option value={5}>5.0s</option>
                          <option value={10}>10.0s</option>
                        </select>
                      </label>
                    </div>

                    <p className="f08-muted-xs">
                      {IMAGE_DIRECTION_LABELS[detail.trajectory.overall_image_direction] || detail.trajectory.overall_image_direction}
                      {' · '}Net displacement: {detail.trajectory.net_displacement_norm.toFixed(3)} (norm)
                      {' · '}Continuous path: {detail.trajectory.total_continuous_path_length_norm.toFixed(3)} (norm)
                      {detail.trajectory.was_downsampled && (
                        <> · <strong>Downsampled ({detail.trajectory.returned_point_count}/{detail.trajectory.original_observation_count} obs)</strong></>
                      )}
                    </p>

                    {svgData && (
                      <svg
                        viewBox="0 0 480 270"
                        className="f08-traj-svg"
                        role="img"
                        aria-label={`Normalized image trajectory for ${detail.source_scoped_label} with ${detail.trajectory.segments.length} continuous segments and ${detail.trajectory.discontinuities.length} discontinuities`}
                      >
                        <rect x="0" y="0" width="480" height="270" className="f08-svg-bg" />
                        <line x1="160" y1="0" x2="160" y2="270" className="f08-svg-grid" />
                        <line x1="320" y1="0" x2="320" y2="270" className="f08-svg-grid" />
                        <line x1="0" y1="90" x2="480" y2="90" className="f08-svg-grid" />
                        <line x1="0" y1="180" x2="480" y2="180" className="f08-svg-grid" />

                        {/* Explicit dashed discontinuity connectors — never rendered as continuous motion */}
                        {svgData.gapConnectors.map((g, idx) => (
                          <line
                            key={`gap-${idx}`}
                            x1={g.x1}
                            y1={g.y1}
                            x2={g.x2}
                            y2={g.y2}
                            className="f08-svg-gap"
                            strokeDasharray="5 5"
                          />
                        ))}

                        {/* Discrete continuous segments */}
                        {svgData.segments.map((seg) => (
                          <g key={`seg-${seg.segmentIndex}`}>
                            {seg.coords.length >= 2 && (
                              <polyline
                                points={seg.polylinePoints}
                                fill="none"
                                className={seg.uncertain ? 'f08-svg-line uncertain' : 'f08-svg-line'}
                              />
                            )}
                            {seg.coords.length > 0 && (
                              <circle cx={seg.coords[0].x} cy={seg.coords[0].y} r="4.5" className="f08-svg-start">
                                <title>Segment {seg.segmentIndex + 1} start (t={seg.coords[0].ts ?? '—'}s)</title>
                              </circle>
                            )}
                            {seg.coords.length > 1 && (
                              <circle
                                cx={seg.coords[seg.coords.length - 1].x}
                                cy={seg.coords[seg.coords.length - 1].y}
                                r="4.5"
                                className="f08-svg-end"
                              >
                                <title>Segment {seg.segmentIndex + 1} end (t={seg.coords[seg.coords.length - 1].ts ?? '—'}s)</title>
                              </circle>
                            )}
                          </g>
                        ))}
                        <text x="6" y="14" className="f08-svg-label">(0.0, 0.0) top-left</text>
                        <text x="366" y="264" className="f08-svg-label">(1.0, 1.0) bottom-right</text>
                      </svg>
                    )}

                    <div className="f08-muted-xs">
                      {detail.trajectory.coordinate_notice} Solid = continuous segment; dashed = gap/discontinuity (not interpolated).
                    </div>
                  </div>

                  {/* Model Provenance & Strict Attribute Gate */}
                  <div className="f08-subbox">
                    <h3>Model Provenance &amp; Attributes</h3>
                    <div className="f08-muted-xs">
                      Model: <strong>{detail.model_provenance.model_name || 'Unknown'}</strong> ({detail.model_provenance.model_role})
                      {detail.model_provenance.model_format ? ` · ${detail.model_provenance.model_format}` : ''}
                      {detail.model_provenance.model_sha256 ? ` · SHA-256 ${detail.model_provenance.model_sha256.slice(0, 12)}…` : ''}
                      {!detail.model_provenance.snapshot_taxonomy_complete && (
                        <span className="f08-badge warn">Legacy snapshot: incomplete class map</span>
                      )}
                    </div>
                    <div className="f08-muted-xs">
                      <strong>Appearance attributes:</strong> {detail.appearance_attributes.notice}
                    </div>
                  </div>

                  {/* Linked F05/F02 Events & Evidence */}
                  <div className="f08-subbox">
                    <h3>Linked Events ({detail.linked_events.length}) &amp; Evidence ({detail.linked_evidence.length})</h3>
                    {detail.linked_events.length === 0 ? (
                      <p className="f08-muted-xs">No events linked to this track.</p>
                    ) : (
                      <ul className="f08-event-list">
                        {detail.linked_events.map((ev) => (
                          <li key={ev.id}>
                            <strong>{ev.title}</strong> ({ev.event_type} · {ev.severity} · {ev.provenance_status})
                            {ev.is_f05_spatial_event && ev.analytics_region_name && (
                              <span className="f08-scope-tag">
                                F05: {ev.analytics_region_name}
                                {ev.analytics_region_config_version !== null ? ` v${ev.analytics_region_config_version}` : ''}
                              </span>
                            )}
                          </li>
                        ))}
                      </ul>
                    )}
                    {detail.linked_evidence.length > 0 && (
                      <div className="f08-muted-xs">
                        Evidence assets: {detail.linked_evidence.map((a) => `${a.asset_type} (${a.display_name || a.logical_uri})`).join(', ')}
                      </div>
                    )}
                  </div>
                </div>
              )}
            </section>
          </div>

          {/* Class & Snapshot Breakdown Table */}
          {stats && stats.by_class_and_snapshot.length > 0 && (
            <section className="f08-card" aria-label="Class and snapshot breakdown">
              <h2>Class-Aware Counts by Model Snapshot Provenance</h2>
              <p className="f08-muted-xs">
                Preserves ModelSnapshot boundaries so incompatible model versions are never silently merged.
              </p>
              <div className="f08-table-wrap">
                <table className="f08-table">
                  <thead>
                    <tr>
                      <th>Role</th>
                      <th>Model Snapshot</th>
                      <th>Class</th>
                      <th>Frame Detections</th>
                      <th>Session-Scoped Tracks</th>
                      <th>Track Observations</th>
                    </tr>
                  </thead>
                  <tbody>
                    {stats.by_class_and_snapshot.map((row, idx) => (
                      <tr key={`${row.model_snapshot_id || 'none'}:${row.class_name}:${idx}`}>
                        <td>{row.model_role}</td>
                        <td>
                          {row.model_name || 'Legacy snapshot'}
                          {row.model_sha256 && <span className="f08-muted-xs"> ({row.model_sha256.slice(0, 8)}…)</span>}
                        </td>
                        <td><span className="f08-class-badge">{row.class_name}</span></td>
                        <td>{row.frame_detections.toLocaleString()}</td>
                        <td>{row.distinct_tracks.toLocaleString()}</td>
                        <td>{row.track_observations.toLocaleString()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </>
      )}

      {tab === 'proximity' && (
        <section className="f08-card" aria-label="Same-camera image-space proximity">
          <h2>Same-Camera / Same-Source Image-Space Proximity</h2>
          <div className="f08-banner warn">
            <AlertTriangle size={15} aria-hidden="true" />
            <span>
              Measures simultaneous 2D normalized bounding-box centroid closeness within ONE media source/camera only.
              Without camera calibration, 2D proximity does <strong>not</strong> imply physical distance (metres), contact, collision, or aggression.
            </span>
          </div>

          <div className="f08-filter-grid">
            <label>
              <span>Media Source (required single source)</span>
              <select value={proxSourceId} onChange={(e) => { setProxSourceId(e.target.value); setProxScope(''); }}>
                <option value="">Select source…</option>
                {(meta?.sources || []).map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.display_name} ({s.track_count} tracks · {s.timestamp_quality})
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span>Or Exact Track Scope</span>
              <select value={proxScope} onChange={(e) => setProxScope(e.target.value)}>
                <option value="">Any scope in selected source</option>
                {(meta?.track_scopes || [])
                  .filter((sc) => !proxSourceId || sc.source_id === proxSourceId)
                  .map((sc) => (
                    <option key={sc.track_scope} value={sc.track_scope}>
                      {sc.track_scope} ({sc.track_count} tracks)
                    </option>
                  ))}
              </select>
            </label>
            <label>
              <span>Max Norm Distance (0.01–0.50)</span>
              <input
                type="number"
                step={0.02}
                min={0.01}
                max={0.5}
                value={proxDist}
                onChange={(e) => setProxDist(Number(e.target.value))}
              />
            </label>
            <label>
              <span>Time Tolerance (s)</span>
              <input
                type="number"
                step={0.1}
                min={0.05}
                max={5}
                value={proxTimeTol}
                onChange={(e) => setProxTimeTol(Number(e.target.value))}
              />
            </label>
            <label>
              <span>Min Co-Occurrences</span>
              <input
                type="number"
                min={1}
                max={50}
                value={proxMinObs}
                onChange={(e) => setProxMinObs(Number(e.target.value))}
              />
            </label>
          </div>

          <div className="f08-filter-actions">
            <button type="button" className="btn-primary" disabled={proxLoading} onClick={() => void runProximity()}>
              {proxLoading ? 'Evaluating…' : 'Run bounded image-space proximity'}
            </button>
          </div>

          {proxError && (
            <div className="f08-banner warn" role="alert">
              <AlertTriangle size={15} aria-hidden="true" /> {proxError}
            </div>
          )}

          {proxResult && (
            <div className="f08-prox-results">
              <div className="f08-muted-xs">
                Evaluated {proxResult.pairs_evaluated} same-source pair(s) across {proxResult.tracks_eligible_authoritative_ts} eligible track(s)
                {' '}({proxResult.tracks_abstained_uncertain_ts} abstained due to uncertain timestamps;
                {' '}{proxResult.cross_source_pairs_skipped} cross-source pairs excluded).
                Matched: <strong>{proxResult.matched_pair_count}</strong>{proxResult.truncated ? ' (capped)' : ''}.
              </div>

              {proxResult.pairs.length === 0 ? (
                <p className="f08-empty">No track pairs met the image-space co-occurrence threshold in this source.</p>
              ) : (
                <div className="f08-table-wrap">
                  <table className="f08-table">
                    <thead>
                      <tr>
                        <th>Track A</th>
                        <th>Track B</th>
                        <th>Min / Mean Norm Dist</th>
                        <th>Co-Occurrence Window</th>
                        <th>Intervals</th>
                      </tr>
                    </thead>
                    <tbody>
                      {proxResult.pairs.map((p) => (
                        <tr key={`${p.track_a_id}:${p.track_b_id}`}>
                          <td>
                            <button
                              type="button"
                              className="f08-link-btn"
                              onClick={() => {
                                setTab('explorer');
                                void loadTrackDetail(p.track_a_id);
                              }}
                            >
                              {p.track_a_local_id} ({p.track_a_class})
                            </button>
                          </td>
                          <td>
                            <button
                              type="button"
                              className="f08-link-btn"
                              onClick={() => {
                                setTab('explorer');
                                void loadTrackDetail(p.track_b_id);
                              }}
                            >
                              {p.track_b_local_id} ({p.track_b_class})
                            </button>
                          </td>
                          <td>{p.min_distance_norm.toFixed(3)} / {p.mean_distance_norm.toFixed(3)}</td>
                          <td>{p.first_cooccurrence_s.toFixed(2)}s → {p.last_cooccurrence_s.toFixed(2)}s ({p.matched_observation_count} obs)</td>
                          <td>{p.interval_count}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </section>
      )}

      {tab === 'capabilities' && meta?.capabilities && (
        <div className="f08-caps-stack">
          <section className="f08-card" aria-label="Installed models">
            <h2>Installed Detection Models &amp; Exact Taxonomies</h2>
            <p className="f08-muted-xs">
              Camera calibration available: <strong>{meta.capabilities.camera_calibration_available ? 'Yes' : 'No (normalized image space only)'}</strong>
              {' · '}Installed attribute providers: <strong>{meta.capabilities.installed_attribute_providers.length}</strong>
              {meta.capabilities.incomplete_snapshot_count > 0 && (
                <> · Legacy snapshots with incomplete class map: <strong>{meta.capabilities.incomplete_snapshot_count}</strong></>
              )}
            </p>
            <div className="f08-table-wrap">
              <table className="f08-table">
                <thead>
                  <tr>
                    <th>Model</th>
                    <th>Role / Format</th>
                    <th>Precision / Input</th>
                    <th>Classes</th>
                    <th>SHA-256</th>
                  </tr>
                </thead>
                <tbody>
                  {meta.capabilities.installed_models.map((m) => (
                    <tr key={m.model_id}>
                      <td>
                        <strong>{m.name}</strong> {m.is_active && <span className="f08-badge ok">Active</span>}
                      </td>
                      <td>{m.role} · {m.model_format}</td>
                      <td>{m.precision} · {m.image_size}px</td>
                      <td>
                        {m.class_count} classes
                        <div className="f08-muted-xs">
                          {m.classes.slice(0, 10).join(', ')}{m.classes.length > 10 ? ` … (+${m.classes.length - 10})` : ''}
                        </div>
                      </td>
                      <td><code>{m.sha256 ? `${m.sha256.slice(0, 14)}…` : '—'}</code></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="f08-card" aria-label="Unsupported attributes gate">
            <h2>Strict Attribute Capability Gate (Not Supported / Not Fabricated)</h2>
            <div className="f08-table-wrap">
              <table className="f08-table">
                <thead>
                  <tr>
                    <th>Attribute / Claim</th>
                    <th>Status</th>
                    <th>Technical Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {meta.capabilities.unsupported_attributes.map((u) => (
                    <tr key={u.attribute}>
                      <td><strong>{u.label}</strong></td>
                      <td><span className="f08-badge muted">{u.status}</span></td>
                      <td>{u.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
