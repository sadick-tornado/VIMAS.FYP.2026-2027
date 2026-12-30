import {
  useCallback,
  useEffect,
  useMemo,
  useState,
} from 'react';

import {
  Activity,
  AlertTriangle,
  BarChart3,
  Camera,
  CheckCircle2,
  Clock,
  Download,
  ExternalLink,
  FileText,
  Info,
  Layers,
  Pentagon,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';

import {
  api,
  type OperationalDashboardResponse,
  type OperationalReportResponse,
  type ReportScopePayload,
  type ReportsMetaResponse,
  type User,
} from '../services/api';
import {
  EmptyState,
  LoadingIndicator,
  Notice,
  SecondaryHeader,
  StatusBadge,
  type PageKey,
  type SubTab,
} from '../components/ui';
import { TechnicalDetails } from '../components/Disclosure';
import { formatProvenanceLabel } from '../services/displayLabels';
import { detectLocalTimezone, type SearchFilterState } from '../services/searchHelpers';
import {
  PRESET_LABELS,
  barPercent,
  buildSearchHandoffFilters,
  formatDurationSeconds,
  type ReportPresetValue,
} from '../services/reportHelpers';

interface ReportsAnalyticsProps {
  user: User | null;
  onNavigate: (page: PageKey) => void;
  onOpenSearchWithFilters: (filters: SearchFilterState) => void;
}

const DASHBOARD_PRESETS: ReportPresetValue[] = [
  'today',
  'yesterday',
  'last_7_days',
  'last_30_days',
  'this_week',
  'previous_week',
  'this_month',
  'previous_month',
  'custom',
];

const REPORT_PRESETS: ReportPresetValue[] = ['daily', 'weekly', 'monthly', 'custom'];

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

export default function ReportsAnalytics({
  user: _user,
  onNavigate: _onNavigate,
  onOpenSearchWithFilters,
}: ReportsAnalyticsProps) {
  const [tab, setTab] = useState<'dashboard' | 'reports'>('dashboard');
  const [meta, setMeta] = useState<ReportsMetaResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Global filter controls
  const [preset, setPreset] = useState<ReportPresetValue>('last_7_days');
  const [timezoneName, setTimezoneName] = useState<string>(() => detectLocalTimezone());
  const [fromTime, setFromTime] = useState('');
  const [toTime, setToTime] = useState('');
  const [anchorDate, setAnchorDate] = useState('');
  const [siteId, setSiteId] = useState('');
  const [areaId, setAreaId] = useState('');
  const [zoneId, setZoneId] = useState('');
  const [cameraId, setCameraId] = useState('');
  const [analyticsRegionId, setAnalyticsRegionId] = useState('');
  const [provenanceFilter, setProvenanceFilter] = useState('');
  const [eventTypeFilter, setEventTypeFilter] = useState('');

  // Dashboard & Report payloads
  const [dashboard, setDashboard] = useState<OperationalDashboardResponse | null>(null);
  const [reportPreset, setReportPreset] = useState<ReportPresetValue>('daily');
  const [reportTitle, setReportTitle] = useState('');
  const [report, setReport] = useState<OperationalReportResponse | null>(null);
  const [reportLoading, setReportLoading] = useState(false);
  const [exporting, setExporting] = useState(false);

  const buildPayload = useCallback(
    (activePreset: ReportPresetValue): ReportScopePayload => {
      const payload: ReportScopePayload = {
        preset: activePreset,
        timezone_name: timezoneName || 'UTC',
      };
      if (activePreset === 'custom') {
        if (fromTime) payload.from_time = fromTime;
        if (toTime) payload.to_time = toTime;
      } else if (anchorDate) {
        payload.anchor_date = anchorDate;
      }
      if (siteId) payload.site_id = siteId;
      if (areaId) payload.area_id = areaId;
      if (zoneId) payload.zone_id = zoneId;
      if (cameraId) payload.camera_id = cameraId;
      if (analyticsRegionId) payload.analytics_region_id = analyticsRegionId;
      if (provenanceFilter) payload.provenance_statuses = [provenanceFilter];
      if (eventTypeFilter) payload.event_types = [eventTypeFilter];
      return payload;
    },
    [
      timezoneName,
      fromTime,
      toTime,
      anchorDate,
      siteId,
      areaId,
      zoneId,
      cameraId,
      analyticsRegionId,
      provenanceFilter,
      eventTypeFilter,
    ],
  );

  const loadDashboard = useCallback(async () => {
    if (preset === 'custom' && (!fromTime || !toTime)) {
      setError('Select both start and end date/time for a custom range.');
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await api.reportsDashboard(buildPayload(preset));
      setDashboard(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load operational analytics.');
    } finally {
      setLoading(false);
    }
  }, [preset, fromTime, toTime, buildPayload]);

  useEffect(() => {
    let cancelled = false;
    api
      .reportsMeta()
      .then((m) => {
        if (!cancelled) setMeta(m);
      })
      .catch(() => {
        // Dashboard load surfaces connectivity errors
      });
    void loadDashboard();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleClearFilters = () => {
    setPreset('last_7_days');
    setFromTime('');
    setToTime('');
    setAnchorDate('');
    setSiteId('');
    setAreaId('');
    setZoneId('');
    setCameraId('');
    setAnalyticsRegionId('');
    setProvenanceFilter('');
    setEventTypeFilter('');
    setNotice(null);
    setError(null);
  };

  const handleGenerateReport = async (overridePreset?: ReportPresetValue) => {
    const p = overridePreset ?? reportPreset;
    if (overridePreset) setReportPreset(overridePreset);
    if (p === 'custom' && (!fromTime || !toTime)) {
      setError('Select both start and end date/time for a custom report.');
      return;
    }
    setReportLoading(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.generateReport({
        ...buildPayload(p),
        title: reportTitle.trim() || undefined,
      });
      setReport(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not generate operational report.');
    } finally {
      setReportLoading(false);
    }
  };

  const handleExportCsv = async (activePreset: ReportPresetValue) => {
    if (activePreset === 'custom' && (!fromTime || !toTime)) {
      setError('Select both start and end date/time before exporting.');
      return;
    }
    setExporting(true);
    setError(null);
    setNotice(null);
    try {
      const { blob, filename, rowCount } = await api.exportReportCsv({
        ...buildPayload(activePreset),
        title: reportTitle.trim() || undefined,
      });
      triggerBlobDownload(blob, filename);
      setNotice(`Exported ${rowCount} authorized summary row(s) to ${filename}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'CSV report export failed.');
    } finally {
      setExporting(false);
    }
  };

  // Click-through helper to F06 Event Search with exact equivalent filters
  const drillToSearch = (extra: {
    event_type?: string;
    provenance_status?: string;
    severity?: string;
    camera_id?: string;
    analytics_region_id?: string;
    f05_rule_type?: string;
  }) => {
    if (!dashboard) return;
    const handoff = buildSearchHandoffFilters({
      timezone_name: dashboard.period.timezone_name,
      from_utc: dashboard.period.from_utc,
      to_utc: dashboard.period.to_utc,
      site_id: siteId || undefined,
      area_id: areaId || undefined,
      zone_id: zoneId || undefined,
      camera_id: extra.camera_id ?? (cameraId || undefined),
      analytics_region_id: extra.analytics_region_id ?? (analyticsRegionId || undefined),
      event_type: extra.event_type ?? (eventTypeFilter || undefined),
      provenance_status: extra.provenance_status ?? (provenanceFilter || undefined),
      severity: extra.severity,
      f05_rule_type: extra.f05_rule_type,
    });
    onOpenSearchWithFilters(handoff);
  };

  const filteredAreas = useMemo(
    () => (meta?.areas || []).filter((a) => !siteId || a.site_id === siteId),
    [meta, siteId],
  );
  const filteredZones = useMemo(
    () => (meta?.zones || []).filter((z) => !siteId || z.site_id === siteId),
    [meta, siteId],
  );
  const filteredCameras = useMemo(
    () => (meta?.cameras || []).filter((c) => !siteId || c.site_id === siteId),
    [meta, siteId],
  );
  const filteredRegions = useMemo(
    () =>
      (meta?.analytics_regions || []).filter(
        (r) => (!siteId || r.site_id === siteId) && (!cameraId || r.camera_inventory_id === cameraId),
      ),
    [meta, siteId, cameraId],
  );

  const maxBucketVal = useMemo(() => {
    if (!dashboard?.events_timeseries.length) return 0;
    return Math.max(...dashboard.events_timeseries.map((b) => b.total));
  }, [dashboard]);

  type ReportsTab = 'dashboard' | 'reports';
  const reportTabs: SubTab<ReportsTab>[] = [
    { id: 'dashboard', label: 'Operational Dashboard', icon: BarChart3 },
    { id: 'reports', label: 'Reports & Export', icon: FileText },
  ];

  return (
    <div className="view f07-page">
      <SecondaryHeader<ReportsTab>
        tabs={reportTabs}
        activeTab={tab}
        onTabChange={(next) => {
          setTab(next);
          if (next === 'reports' && !report) {
            void handleGenerateReport(reportPreset);
          }
        }}
        actions={
          <>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              disabled={exporting}
              onClick={() => void handleExportCsv(tab === 'reports' ? reportPreset : preset)}
            >
              <Download size={14} /> {exporting ? 'Exporting...' : 'Export CSV'}
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() =>
                tab === 'reports' ? void handleGenerateReport(reportPreset) : void loadDashboard()
              }
            >
              <RefreshCw size={14} /> Refresh
            </button>
          </>
        }
      />

      {notice ? <Notice kind="success">{notice}</Notice> : null}
      {error ? <Notice kind="error">{error}</Notice> : null}

      {/* Global Scope, Period & Timezone Controls */}
      <section className="panel f07-controls" aria-label="Analytics scope and period filters">
        <div className="f07-controls-grid">
          <label className="f07-field">
            <span>Period preset</span>
            <select
              value={preset}
              onChange={(e) => setPreset(e.target.value as ReportPresetValue)}
            >
              {DASHBOARD_PRESETS.map((p) => (
                <option key={p} value={p}>
                  {PRESET_LABELS[p]}
                </option>
              ))}
            </select>
          </label>

          <label className="f07-field">
            <span>Timezone</span>
            <input
              type="text"
              value={timezoneName}
              onChange={(e) => setTimezoneName(e.target.value)}
            />
          </label>

          {preset === 'custom' ? (
            <>
              <label className="f07-field">
                <span>From (local)</span>
                <input
                  type="datetime-local"
                  value={fromTime}
                  onChange={(e) => setFromTime(e.target.value)}
                />
              </label>
              <label className="f07-field">
                <span>To (local)</span>
                <input
                  type="datetime-local"
                  value={toTime}
                  onChange={(e) => setToTime(e.target.value)}
                />
              </label>
            </>
          ) : (
            <label className="f07-field">
              <span>Anchor date (optional)</span>
              <input
                type="date"
                value={anchorDate}
                onChange={(e) => setAnchorDate(e.target.value)}
              />
            </label>
          )}

          <label className="f07-field">
            <span>Site</span>
            <select
              value={siteId}
              onChange={(e) => {
                setSiteId(e.target.value);
                setAreaId('');
                setZoneId('');
                setCameraId('');
                setAnalyticsRegionId('');
              }}
            >
              <option value="">All sites</option>
              {(meta?.sites || []).map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name} ({s.code})
                </option>
              ))}
            </select>
          </label>

          <label className="f07-field">
            <span>Area</span>
            <select value={areaId} onChange={(e) => setAreaId(e.target.value)}>
              <option value="">All areas</option>
              {filteredAreas.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
          </label>

          <label className="f07-field">
            <span>Site Zone</span>
            <select value={zoneId} onChange={(e) => setZoneId(e.target.value)}>
              <option value="">All zones</option>
              {filteredZones.map((z) => (
                <option key={z.id} value={z.id}>
                  {z.name}
                </option>
              ))}
            </select>
          </label>

          <label className="f07-field">
            <span>Camera</span>
            <select value={cameraId} onChange={(e) => setCameraId(e.target.value)}>
              <option value="">All cameras</option>
              {filteredCameras.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name} ({c.code})
                </option>
              ))}
            </select>
          </label>

          <label className="f07-field">
            <span>Analytics Zone</span>
            <select
              value={analyticsRegionId}
              onChange={(e) => setAnalyticsRegionId(e.target.value)}
            >
              <option value="">All analytics regions</option>
              {filteredRegions.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name}
                </option>
              ))}
            </select>
          </label>

          <label className="f07-field">
            <span>Provenance</span>
            <select
              value={provenanceFilter}
              onChange={(e) => setProvenanceFilter(e.target.value)}
            >
              <option value="">All provenance states</option>
              {(meta?.provenance_statuses || ['MODEL_PROPOSED', 'HUMAN_VERIFIED', 'HUMAN_REJECTED', 'UNCERTAIN']).map(
                (p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ),
              )}
            </select>
          </label>

          <label className="f07-field">
            <span>Event type</span>
            <select
              value={eventTypeFilter}
              onChange={(e) => setEventTypeFilter(e.target.value)}
            >
              <option value="">All event types</option>
              {(meta?.event_types || []).map((et) => (
                <option key={et} value={et}>
                  {et}
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="f07-controls-footer">
          <div className="f07-muted">
            {dashboard ? (
              <>
                Resolved period: <strong>{dashboard.period.from_local}</strong> →{' '}
                <strong>{dashboard.period.to_local}</strong> ({dashboard.period.timezone_name},{' '}
                {dashboard.period.granularity} buckets)
              </>
            ) : (
              'Select period and apply to compute bounded database-side aggregates.'
            )}
          </div>
          <div className="f07-header-actions">
            <button type="button" className="btn btn-secondary btn-sm" onClick={handleClearFilters}>
              Reset filters
            </button>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={() =>
                tab === 'reports' ? void handleGenerateReport(reportPreset) : void loadDashboard()
              }
            >
              Apply scope
            </button>
          </div>
        </div>
      </section>

      {/* =================================================================== */}
      {/* TAB 1: OPERATIONAL ANALYTICS DASHBOARD                              */}
      {/* =================================================================== */}
      {tab === 'dashboard' ? (
        loading && !dashboard ? (
          <LoadingIndicator label="Computing bounded database-side operational aggregates..." />
        ) : !dashboard ? (
          <EmptyState
            icon={BarChart3}
            title="No analytics loaded yet"
            description="Apply a period and scope above to compute metrics from persisted VIMAS records."
          />
        ) : (
          <>
            {/* Overview KPI Cards with Explicit Metric Definitions */}
            <div className="f07-kpi-grid">
              <div className="panel f07-kpi-card">
                <span className="f07-kpi-label">Persisted Events</span>
                <strong className="f07-kpi-value">{dashboard.overview.events_total}</strong>
                <small className="f07-muted">
                  All persisted events in range (not confirmed incidents).
                </small>
              </div>
              <div className="panel f07-kpi-card">
                <span className="f07-kpi-label">Model-Proposed vs Verified</span>
                <strong className="f07-kpi-value">
                  {dashboard.overview.model_proposed_events} / {dashboard.overview.human_verified_events}
                </strong>
                <small className="f07-muted">
                  Rejected: {dashboard.overview.human_rejected_events} · Uncertain:{' '}
                  {dashboard.overview.uncertain_events}
                </small>
              </div>
              <div className="panel f07-kpi-card">
                <span className="f07-kpi-label">Unreviewed Backlog</span>
                <strong className="f07-kpi-value">{dashboard.overview.unreviewed_backlog}</strong>
                <small className="f07-muted">Events with effective_review_status = UNREVIEWED.</small>
              </div>
              <div className="panel f07-kpi-card">
                <span className="f07-kpi-label">Cameras with Activity</span>
                <strong className="f07-kpi-value">{dashboard.overview.cameras_with_activity}</strong>
                <small className="f07-muted">
                  Distinct cameras emitting ≥1 event (NOT online uptime).
                </small>
              </div>
              <div className="panel f07-kpi-card">
                <span className="f07-kpi-label">Session-Scoped Tracks</span>
                <strong className="f07-kpi-value">{dashboard.overview.tracks_total}</strong>
                <small className="f07-muted">
                  {dashboard.overview.track_observations_total} track observations (single-camera).
                </small>
              </div>
              <div className="panel f07-kpi-card">
                <span className="f07-kpi-label">Frame-Level Detections</span>
                <strong className="f07-kpi-value">{dashboard.overview.detections_total}</strong>
                <small className="f07-muted">Per-frame model outputs (NOT unique people/vehicles).</small>
              </div>
              <div className="panel f07-kpi-card">
                <span className="f07-kpi-label">Zone &amp; Line Events</span>
                <strong className="f07-kpi-value">{dashboard.overview.f05_events_total}</strong>
                <small className="f07-muted">Zone entry/exit, line crossing, dwell &amp; occupancy.</small>
              </div>
              <div className="panel f07-kpi-card">
                <span className="f07-kpi-label">Evidence Metadata</span>
                <strong className="f07-kpi-value">
                  {dashboard.overview.events_with_evidence} / {dashboard.overview.events_total}
                </strong>
                <small className="f07-muted">
                  {dashboard.overview.events_without_evidence} event(s) without attached evidence.
                </small>
              </div>
            </div>

            {/* Event Trend Over Time (Accessible Native SVG Chart) */}
            <section className="panel f07-chart-panel">
              <div className="f07-panel-header">
                <div>
                  <h3>Persisted Events Over Time ({dashboard.period.granularity} buckets)</h3>
                  <p className="f07-muted">
                    Unit: events / {dashboard.period.granularity} · Timezone:{' '}
                    {dashboard.period.timezone_name} · Zero-baseline scale (0 means 0 persisted
                    events, not proof of zero real-world incidents).
                  </p>
                </div>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => drillToSearch({})}
                >
                  <ExternalLink size={13} /> Inspect in Event Search
                </button>
              </div>

              {dashboard.events_timeseries.length === 0 ? (
                <p className="f07-muted">No time buckets available for this period.</p>
              ) : (
                <div className="f07-svg-scroll">
                  <svg
                    className="f07-trend-svg"
                    viewBox={`0 0 ${Math.max(560, dashboard.events_timeseries.length * 32 + 48)} 190`}
                    role="img"
                    aria-label={`Events over time chart across ${dashboard.events_timeseries.length} ${dashboard.period.granularity} buckets, peak ${maxBucketVal} events`}
                  >
                    {/* Y-axis baseline & max guide */}
                    <line x1="36" y1="20" x2="100%" y2="20" className="f07-grid-line" />
                    <line x1="36" y1="145" x2="100%" y2="145" className="f07-axis-line" />
                    <text x="30" y="24" textAnchor="end" className="f07-axis-text">
                      {maxBucketVal}
                    </text>
                    <text x="30" y="148" textAnchor="end" className="f07-axis-text">
                      0
                    </text>

                    {dashboard.events_timeseries.map((b, idx) => {
                      const x = 44 + idx * 32;
                      const h = maxBucketVal > 0 ? Math.round((b.total / maxBucketVal) * 125) : 0;
                      const verifiedH =
                        maxBucketVal > 0 ? Math.round((b.HUMAN_VERIFIED / maxBucketVal) * 125) : 0;
                      const shortLabel = b.bucket.slice(b.bucket.length > 10 ? 11 : 5);
                      return (
                        <g key={b.bucket}>
                          <title>
                            {`${b.bucket}: ${b.total} event(s) (Proposed=${b.MODEL_PROPOSED}, Verified=${b.HUMAN_VERIFIED}, Rejected=${b.HUMAN_REJECTED}, Uncertain=${b.UNCERTAIN})`}
                          </title>
                          {h > 0 ? (
                            <rect
                              x={x}
                              y={145 - h}
                              width={20}
                              height={h}
                              rx={3}
                              className="f07-bar-proposed"
                            />
                          ) : null}
                          {verifiedH > 0 ? (
                            <rect
                              x={x}
                              y={145 - verifiedH}
                              width={20}
                              height={verifiedH}
                              rx={3}
                              className="f07-bar-verified"
                            />
                          ) : null}
                          {idx % Math.max(1, Math.ceil(dashboard.events_timeseries.length / 12)) === 0 ? (
                            <text x={x + 10} y="164" textAnchor="middle" className="f07-axis-text">
                              {shortLabel}
                            </text>
                          ) : null}
                        </g>
                      );
                    })}
                  </svg>
                </div>
              )}
            </section>

            {/* Clickable Breakdowns (Click any row to jump to F06 Event Search!) */}
            <div className="f07-two-col">
              <section className="panel f07-card">
                <div className="f07-panel-header">
                  <h3>Events by Type</h3>
                  <span className="f07-muted">Click any bar to search</span>
                </div>
                {dashboard.breakdowns.by_type.length === 0 ? (
                  <p className="f07-muted">No persisted events in this period.</p>
                ) : (
                  <div className="f07-bar-list">
                    {dashboard.breakdowns.by_type.map((row) => {
                      const maxC = dashboard.breakdowns.by_type[0]?.count || 1;
                      return (
                        <button
                          key={row.key}
                          type="button"
                          className="f07-bar-row"
                          onClick={() => drillToSearch({ event_type: row.key })}
                        >
                          <div className="f07-bar-head">
                            <span>{row.key}</span>
                            <strong>{row.count} events</strong>
                          </div>
                          <div className="f07-bar-track">
                            <div
                              className="f07-bar-fill blue"
                              style={{ width: `${barPercent(row.count, maxC)}%` }}
                            />
                          </div>
                        </button>
                      );
                    })}
                  </div>
                )}
              </section>

              <section className="panel f07-card">
                <div className="f07-panel-header">
                  <h3>Verification &amp; Review Outcomes</h3>
                  <span className="f07-muted">Click any bar to inspect</span>
                </div>
                <div className="f07-bar-list">
                  {(['MODEL_PROPOSED', 'HUMAN_VERIFIED', 'HUMAN_REJECTED', 'UNCERTAIN'] as const).map(
                    (prov) => {
                      const cnt = dashboard.breakdowns.by_provenance[prov] || 0;
                      return (
                        <button
                          key={prov}
                          type="button"
                          className="f07-bar-row"
                          onClick={() => drillToSearch({ provenance_status: prov })}
                        >
                          <div className="f07-bar-head">
                            <span>{formatProvenanceLabel(prov)}</span>
                            <strong>{cnt} events</strong>
                          </div>
                          <div className="f07-bar-track">
                            <div
                              className={`f07-bar-fill ${
                                prov === 'HUMAN_VERIFIED'
                                  ? 'good'
                                  : prov === 'HUMAN_REJECTED'
                                    ? 'bad'
                                    : 'warn'
                              }`}
                              style={{
                                width: `${barPercent(cnt, Math.max(1, dashboard.overview.events_total))}%`,
                              }}
                            />
                          </div>
                        </button>
                      );
                    },
                  )}
                </div>
              </section>
            </div>

            {/* F05 Spatial Analytics & Object/Track Analytics */}
            <div className="f07-two-col">
              <section className="panel f07-card">
                <div className="f07-panel-header">
                  <h3>
                    <Pentagon size={15} /> Zone &amp; Motion Activity
                  </h3>
                </div>

                {dashboard.f05_spatial_analytics.total_events === 0 ? (
                  <p className="f07-muted">No zone or line-crossing events in this period.</p>
                ) : (
                  <>
                    <div className="f07-bar-list">
                      {dashboard.f05_spatial_analytics.by_rule_type.map((r) => (
                        <button
                          key={r.event_type}
                          type="button"
                          className="f07-bar-row"
                          onClick={() => drillToSearch({ f05_rule_type: r.rule_type })}
                        >
                          <div className="f07-bar-head">
                            <span>{r.rule_type.replace(/_/g, ' ')}</span>
                            <strong>{r.count} events</strong>
                          </div>
                          <div className="f07-bar-track">
                            <div
                              className="f07-bar-fill blue"
                              style={{
                                width: `${barPercent(r.count, dashboard.f05_spatial_analytics.total_events)}%`,
                              }}
                            />
                          </div>
                        </button>
                      ))}
                    </div>

                    <div className="f07-stat-pills">
                      <span>
                        Line crossings: <strong>A→B: {dashboard.f05_spatial_analytics.line_crossings_by_direction.A_TO_B ?? 0}</strong>,{' '}
                        <strong>B→A: {dashboard.f05_spatial_analytics.line_crossings_by_direction.B_TO_A ?? 0}</strong>
                      </span>
                      <span>
                        Dwell mean:{' '}
                        <strong>
                          {formatDurationSeconds(dashboard.f05_spatial_analytics.dwell_summary.mean_seconds)}
                        </strong>{' '}
                        (n={dashboard.f05_spatial_analytics.dwell_summary.valid_event_count}; excluded uncertain:{' '}
                        {dashboard.f05_spatial_analytics.dwell_summary.excluded_uncertain_timestamp_count})
                      </span>
                    </div>
                  </>
                )}
                <p className="f07-muted f07-small-note">
                  {dashboard.f05_spatial_analytics.multi_camera_disclaimer}
                </p>
              </section>

              <section className="panel f07-card">
                <div className="f07-panel-header">
                  <h3>
                    <Layers size={15} /> Object Detections &amp; Session Tracks
                  </h3>
                </div>
                <p className="f07-muted f07-small-note">
                  {dashboard.object_track_analytics.unit_caveat}
                </p>

                <div className="f07-stat-pills">
                  <span>
                    Valid track duration median:{' '}
                    <strong>
                      {formatDurationSeconds(
                        dashboard.object_track_analytics.track_duration_stats.median_seconds,
                      )}
                    </strong>{' '}
                    (p90:{' '}
                    {formatDurationSeconds(
                      dashboard.object_track_analytics.track_duration_stats.p90_seconds,
                    )}
                    ; excluded missing timestamps:{' '}
                    {dashboard.object_track_analytics.track_duration_stats.excluded_missing_timestamp_count})
                  </span>
                </div>

                {dashboard.object_track_analytics.detections_by_class.length > 0 ? (
                  <div className="table-wrap">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>Model Class</th>
                          <th>Frame Detections</th>
                          <th>Session Tracks</th>
                          <th>Track Observations</th>
                        </tr>
                      </thead>
                      <tbody>
                        {dashboard.object_track_analytics.detections_by_class.slice(0, 10).map((d) => {
                          const tr = dashboard.object_track_analytics.tracks_by_class.find(
                            (t) => t.class_name === d.class_name,
                          );
                          return (
                            <tr key={d.class_name}>
                              <td>
                                <strong>{d.class_name}</strong>
                              </td>
                              <td>{d.count}</td>
                              <td>{tr ? tr.tracks : 0}</td>
                              <td>{tr ? tr.observations : 0}</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p className="f07-muted">No persisted detections in this period.</p>
                )}
              </section>
            </div>

            {/* Review Workload & Current Connectivity / Unavailable Metrics */}
            <div className="f07-two-col">
              <section className="panel f07-card">
                <div className="f07-panel-header">
                  <h3>
                    <ShieldCheck size={15} /> Review Workload &amp; Turnaround
                  </h3>
                </div>
                <div className="f07-stat-pills">
                  <span>
                    Reviews in period: <strong>{dashboard.review_workload.reviews_total_in_period}</strong>
                  </span>
                  <span>
                    <Clock size={12} /> Median turnaround:{' '}
                    <strong>
                      {formatDurationSeconds(dashboard.review_workload.turnaround.median_seconds)}
                    </strong>{' '}
                    (p90: {formatDurationSeconds(dashboard.review_workload.turnaround.p90_seconds)}, n=
                    {dashboard.review_workload.turnaround.sample_count})
                  </span>
                </div>

                {dashboard.review_workload.reviewer_workload_restricted ? (
                  <p className="f07-muted">
                    Per-reviewer workload breakdown is restricted to Administrator accounts.
                  </p>
                ) : dashboard.review_workload.reviewer_workload &&
                  dashboard.review_workload.reviewer_workload.length > 0 ? (
                  <div className="f07-mini-list">
                    {dashboard.review_workload.reviewer_workload.map((rw) => (
                      <div key={rw.reviewer_id} className="f07-mini-row">
                        <span>{rw.reviewer_name}</span>
                        <strong>{rw.review_count} reviews</strong>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="f07-muted">No human review records in this period.</p>
                )}

                {dashboard.breakdowns.by_camera.length > 0 ? (
                  <div className="f07-subblock">
                    <h4>Top Cameras by Persisted Events (click to search)</h4>
                    <div className="f07-bar-list">
                      {dashboard.breakdowns.by_camera.slice(0, 6).map((cam) => (
                        <button
                          key={cam.id}
                          type="button"
                          className="f07-bar-row"
                          onClick={() => drillToSearch({ camera_id: cam.id })}
                        >
                          <div className="f07-bar-head">
                            <span>
                              <Camera size={12} /> {cam.label}
                            </span>
                            <strong>{cam.count} events</strong>
                          </div>
                          <div className="f07-bar-track">
                            <div
                              className="f07-bar-fill blue"
                              style={{
                                width: `${barPercent(cam.count, dashboard.breakdowns.by_camera[0]?.count || 1)}%`,
                              }}
                            />
                          </div>
                        </button>
                      ))}
                    </div>
                  </div>
                ) : null}
              </section>

              <section className="panel f07-card">
                <div className="f07-panel-header">
                  <h3>
                    <Activity size={15} /> Camera Connectivity Snapshot
                  </h3>
                </div>

                <div className="f07-chip-row">
                  <StatusBadge tone="neutral">
                    Registered cameras: {dashboard.coverage_snapshot.registered_cameras_in_scope}
                  </StatusBadge>
                  {Object.entries(dashboard.coverage_snapshot.current_connection_states).map(
                    ([st, cnt]) => (
                      <StatusBadge key={st} tone={st === 'CONNECTED' ? 'good' : 'neutral'}>
                        {st}: {cnt}
                      </StatusBadge>
                    ),
                  )}
                </div>

                <TechnicalDetails
                  summary="Data coverage notes & unavailable metrics"
                  badge={dashboard.unavailable_metrics.length}
                >
                  <p className="f07-muted f07-small-note">{dashboard.coverage_snapshot.caveat}</p>
                  <div className="f07-unavailable-list">
                    {dashboard.unavailable_metrics.map((u) => (
                      <div key={u.id} className="f07-unavailable-item">
                        <div className="f07-unavailable-top">
                          <strong>
                            <AlertTriangle size={13} /> {u.label}
                          </strong>
                          <StatusBadge tone="warn">Not measurable</StatusBadge>
                        </div>
                        <p className="f07-muted">{u.reason}</p>
                      </div>
                    ))}
                  </div>
                </TechnicalDetails>
              </section>
            </div>
          </>
        )
      ) : (
        /* =================================================================== */
        /* TAB 2: DAILY / WEEKLY / MONTHLY / CUSTOM REPORT WORKSPACE           */
        /* =================================================================== */
        <section className="panel f07-report-workspace">
          <div className="f07-report-toolbar">
            <div className="f07-header-actions">
              {REPORT_PRESETS.map((rp) => (
                <button
                  key={rp}
                  type="button"
                  className={`btn btn-sm ${reportPreset === rp ? 'btn-primary' : 'btn-secondary'}`}
                  onClick={() => void handleGenerateReport(rp)}
                >
                  {PRESET_LABELS[rp]}
                </button>
              ))}
            </div>
            <div className="f07-header-actions">
              <input
                type="text"
                className="f07-title-input"
                placeholder="Optional custom report title..."
                value={reportTitle}
                maxLength={200}
                onChange={(e) => setReportTitle(e.target.value)}
              />
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => void handleGenerateReport(reportPreset)}
                disabled={reportLoading}
              >
                <CheckCircle2 size={14} /> {reportLoading ? 'Generating...' : 'Generate report'}
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => void handleExportCsv(reportPreset)}
                disabled={exporting}
              >
                <Download size={14} /> Export CSV
              </button>
            </div>
          </div>

          {meta?.pdf_export_note ? (
            <div className="f07-disclaimer">
              <Info size={14} />
              <span>{meta.pdf_export_note}</span>
            </div>
          ) : null}

          {reportLoading ? (
            <LoadingIndicator label="Compiling deterministic operational report..." />
          ) : report ? (
            <div className="f07-report-preview">
              <div className="f07-report-head">
                <h2>{report.report_title}</h2>
                <div className="f07-muted">
                  Period: <strong>{report.period.from_local}</strong> →{' '}
                  <strong>{report.period.to_local}</strong> ({report.period.timezone_name}) ·
                  Generated: {new Date(report.generated_at).toLocaleString()} · Mode:{' '}
                  <code>{report.summary_mode}</code>
                </div>
              </div>

              <div className="f07-report-section">
                <h3>Summary</h3>
                <ul className="f07-summary-list">
                  {report.deterministic_summary.map((line, i) => (
                    <li key={i}>{line}</li>
                  ))}
                </ul>
              </div>

              <TechnicalDetails
                summary="Data-quality caveats & metric definitions"
                badge={report.metric_dictionary.length}
              >
                <div className="f07-report-section">
                  <h3>Data-Quality &amp; Coverage Notes</h3>
                  <ul className="f07-summary-list">
                    {report.caveats.map((c, i) => (
                      <li key={i}>{c}</li>
                    ))}
                  </ul>
                </div>

                <div className="f07-report-section">
                  <h3>Metric Definitions</h3>
                  <div className="table-wrap">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>Metric</th>
                          <th>Unit</th>
                          <th>Formula</th>
                          <th>Time Field</th>
                          <th>Notes</th>
                        </tr>
                      </thead>
                      <tbody>
                        {report.metric_dictionary.map((m) => (
                          <tr key={m.id}>
                            <td><strong>{m.label}</strong></td>
                            <td>{m.unit}</td>
                            <td>{m.formula}</td>
                            <td><code>{m.time_field}</code></td>
                            <td>{m.provenance}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </TechnicalDetails>
            </div>
          ) : (
            <EmptyState
              icon={FileText}
              title="Generate an operational report"
              description="Choose Daily, Weekly, Monthly, or Custom Range above to compile a deterministic report backed by persisted VIMAS records."
            />
          )}
        </section>
      )}
    </div>
  );
}
