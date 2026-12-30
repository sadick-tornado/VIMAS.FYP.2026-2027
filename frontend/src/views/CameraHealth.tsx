/**
 * F09 — Camera & Recorder Health and Reliability Monitoring Workspace.
 *
 * Displays strictly measured backend telemetry for registered cameras and
 * recorder devices. Never renders stale or unverified devices as Healthy,
 * never fabricates uptime percentages or placeholder charts, and never
 * launches F03/F04 preview decoders during health checks.
 */

import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Play,
  RefreshCw,
  Settings,
  ShieldAlert,
} from 'lucide-react';
import {
  api,
  type HealthMonitoringDeviceDetailResponse,
  type HealthMonitoringDeviceRow,
  type HealthMonitoringIncidentItem,
  type HealthMonitoringMetaResponse,
  type HealthMonitoringPolicy,
  type HealthMonitoringSummaryResponse,
  type User,
} from '../services/api';
import {
  formatEvidenceAge,
  formatLatencyMs,
  formatOutageDuration,
  healthStatusMeta,
  recordingStatusMeta,
} from '../services/healthHelpers';
import { SecondaryHeader, type PageKey, type SubTab } from '../components/ui';
import { InfoHint } from '../components/Disclosure';

type ActiveTab = 'devices' | 'incidents' | 'policy';

interface CameraHealthProps {
  user: User | null;
  onNavigate: (page: PageKey) => void;
}

const PAGE_SIZE = 25;

export default function CameraHealth({ user }: CameraHealthProps) {
  const [tab, setTab] = useState<ActiveTab>('devices');
  const [meta, setMeta] = useState<HealthMonitoringMetaResponse | null>(null);
  const [summary, setSummary] = useState<HealthMonitoringSummaryResponse | null>(null);
  const [devices, setDevices] = useState<HealthMonitoringDeviceRow[]>([]);
  const [total, setTotal] = useState(0);
  const [incidents, setIncidents] = useState<HealthMonitoringIncidentItem[]>([]);
  const [incidentsTotal, setIncidentsTotal] = useState(0);

  // Filters
  const [siteId, setSiteId] = useState('');
  const [areaId, setAreaId] = useState('');
  const [deviceType, setDeviceType] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [staleOnly, setStaleOnly] = useState(false);
  const [incidentState, setIncidentState] = useState('');
  const [offset, setOffset] = useState(0);

  // Detail inspector
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [detail, setDetail] = useState<HealthMonitoringDeviceDetailResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [checkingNow, setCheckingNow] = useState(false);
  const [checkFeedback, setCheckFeedback] = useState<string | null>(null);

  // Policy draft
  const [policyDraft, setPolicyDraft] = useState<HealthMonitoringPolicy | null>(null);
  const [policySaving, setPolicySaving] = useState(false);
  const [policyFeedback, setPolicyFeedback] = useState<string | null>(null);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const canManualCheck = user?.role === 'admin' || user?.role === 'operator';
  const canEditPolicy = user?.role === 'admin';

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [m, s, d, inc] = await Promise.all([
        api.healthMonitoringMeta(),
        api.healthMonitoringSummary({ site_id: siteId || undefined, area_id: areaId || undefined }),
        api.healthMonitoringDevices({
          site_id: siteId || undefined,
          area_id: areaId || undefined,
          device_type: deviceType || undefined,
          status: statusFilter || undefined,
          stale_only: staleOnly,
          limit: PAGE_SIZE,
          offset,
        }),
        api.healthMonitoringIncidents({
          site_id: siteId || undefined,
          state: incidentState || undefined,
          limit: 50,
          offset: 0,
        }),
      ]);
      setMeta(m);
      setPolicyDraft((prev) => prev || m.policy);
      setSummary(s);
      setDevices(d.items);
      setTotal(d.total);
      setIncidents(inc.items);
      setIncidentsTotal(inc.total);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load camera health telemetry.');
    } finally {
      setLoading(false);
    }
  }, [siteId, areaId, deviceType, statusFilter, staleOnly, incidentState, offset]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const loadDeviceDetail = useCallback(async (row: Pick<HealthMonitoringDeviceRow, 'device_id' | 'device_type'>) => {
    const key = `${row.device_type}:${row.device_id}`;
    setTab('devices');
    setSelectedKey(key);
    setDetailLoading(true);
    setDetailError(null);
    setCheckFeedback(null);
    try {
      const res = await api.healthMonitoringDeviceDetail(row.device_id, row.device_type);
      setDetail(res);
    } catch (err) {
      setDetailError(err instanceof Error ? err.message : 'Could not load device health detail.');
      setDetail(null);
    } finally {
      setDetailLoading(false);
    }
  }, []);

  const triggerManualCheck = async (row: HealthMonitoringDeviceDetailResponse, includeRecordingSearch = false) => {
    if (!canManualCheck) return;
    setCheckingNow(true);
    setCheckFeedback(null);
    try {
      const updated = await api.healthMonitoringManualCheck(row.device_id, {
        device_type: row.device_type,
        include_onvif: true,
        include_recording_search: includeRecordingSearch,
      });
      setDetail(updated);
      setCheckFeedback(`Bounded probe completed (${healthStatusMeta(updated.effective_status, updated.is_stale).label}).`);
      void loadAll();
    } catch (err) {
      setCheckFeedback(err instanceof Error ? err.message : 'Manual check failed.');
    } finally {
      setCheckingNow(false);
    }
  };

  const savePolicy = async () => {
    if (!policyDraft || !canEditPolicy) return;
    setPolicySaving(true);
    setPolicyFeedback(null);
    try {
      const updated = await api.healthMonitoringUpdatePolicy(policyDraft);
      setPolicyDraft(updated);
      setPolicyFeedback('Health monitoring policy updated and recorded in audit log.');
      void loadAll();
    } catch (err) {
      setPolicyFeedback(err instanceof Error ? err.message : 'Could not update policy.');
    } finally {
      setPolicySaving(false);
    }
  };

  const filteredAreas = useMemo(
    () => (meta?.areas || []).filter((a) => !siteId || a.site_id === siteId),
    [meta, siteId],
  );

  const clearFilters = () => {
    setSiteId('');
    setAreaId('');
    setDeviceType('');
    setStatusFilter('');
    setStaleOnly(false);
    setOffset(0);
  };

  const counts = summary?.counts || {};
  const pageNum = Math.floor(offset / PAGE_SIZE) + 1;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  const healthTabs: SubTab<ActiveTab>[] = [
    { id: 'devices', label: 'Devices & Recorders', icon: Activity, badge: summary?.total_devices ?? 0 },
    { id: 'incidents', label: 'Camera Outages', icon: ShieldAlert, badge: summary?.open_incidents_count ?? 0 },
    ...(canEditPolicy ? [{ id: 'policy' as const, label: 'Policy & Worker', icon: Settings }] : []),
  ];

  const effectiveHealthTab: ActiveTab =
    tab === 'policy' && !canEditPolicy ? 'devices' : tab;

  return (
    <div className="view f09-page">
      <SecondaryHeader<ActiveTab>
        tabs={healthTabs}
        activeTab={effectiveHealthTab}
        onTabChange={setTab}
        actions={
          <>
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => void loadAll()}>
              <RefreshCw size={14} aria-hidden="true" /> Refresh
            </button>
            {summary && (
              <InfoHint
                title="About health checks"
                text={`${summary.point_in_time_notice} Stale threshold: ${summary.stale_threshold_seconds}s.${
                  meta?.worker
                    ? ` Background monitor: ${meta.worker.running ? 'Active' : 'Standby'}.`
                    : ''
                }`}
              />
            )}
          </>
        }
      />

      {/* Focused 4-card Summary Strip */}
      <div className="f09-kpi-grid" aria-label="Health summary counts">
        <div className="f09-kpi-card ok">
          <div className="f09-kpi-label">Online</div>
          <div className="f09-kpi-value">{counts.HEALTHY ?? 0}</div>
          <div className="f09-kpi-note">Recent check passed</div>
        </div>
        <div className="f09-kpi-card warn">
          <div className="f09-kpi-label">Degraded</div>
          <div className="f09-kpi-value">{counts.DEGRADED ?? 0}</div>
          <div className="f09-kpi-note">Partial failure or slow response</div>
        </div>
        <div className="f09-kpi-card danger">
          <div className="f09-kpi-label">Offline</div>
          <div className="f09-kpi-value">{counts.OFFLINE ?? 0}</div>
          <div className="f09-kpi-note">{summary?.open_incidents_count ?? 0} open outage(s)</div>
        </div>
        <div className="f09-kpi-card muted">
          <div className="f09-kpi-label">Unchecked</div>
          <div className="f09-kpi-value">{(counts.UNKNOWN ?? 0) + (counts.DISABLED ?? 0)}</div>
          <div className="f09-kpi-note">{summary?.stale_count ?? 0} stale · {counts.DISABLED ?? 0} disabled</div>
        </div>
      </div>

      {error && (
        <div className="f09-banner warn" role="alert">
          <AlertTriangle size={15} aria-hidden="true" /> {error}
        </div>
      )}

      {effectiveHealthTab === 'devices' && (
        <>
          <section className="f09-card" aria-label="Device health filters">
            <div className="f09-filter-grid">
              <label>
                <span>Site</span>
                <select value={siteId} onChange={(e) => { setSiteId(e.target.value); setAreaId(''); setOffset(0); }}>
                  <option value="">All sites</option>
                  {(meta?.sites || []).map((s) => (
                    <option key={s.id} value={s.id}>{s.name}</option>
                  ))}
                </select>
              </label>

              <label>
                <span>Area</span>
                <select value={areaId} onChange={(e) => { setAreaId(e.target.value); setOffset(0); }}>
                  <option value="">All areas</option>
                  {filteredAreas.map((a) => (
                    <option key={a.id} value={a.id}>{a.name}</option>
                  ))}
                </select>
              </label>

              <label>
                <span>Device Type</span>
                <select value={deviceType} onChange={(e) => { setDeviceType(e.target.value); setOffset(0); }}>
                  <option value="">Cameras &amp; Recorders</option>
                  <option value="CAMERA">Cameras</option>
                  <option value="RECORDER">NVR/DVR Recorders</option>
                </select>
              </label>

              <label>
                <span>Health State</span>
                <select value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setOffset(0); }}>
                  <option value="">All states</option>
                  <option value="HEALTHY">Healthy</option>
                  <option value="DEGRADED">Degraded</option>
                  <option value="OFFLINE">Offline</option>
                  <option value="UNKNOWN">Unknown</option>
                  <option value="DISABLED">Disabled</option>
                </select>
              </label>

              <label className="f09-checkbox">
                <input
                  type="checkbox"
                  checked={staleOnly}
                  onChange={(e) => { setStaleOnly(e.target.checked); setOffset(0); }}
                />
                <span>Stale or never checked only</span>
              </label>
            </div>

            <div className="f09-actions">
              <button type="button" className="btn-secondary" onClick={clearFilters}>Clear filters</button>
              <button type="button" className="btn-primary" onClick={() => void loadAll()}>
                <RefreshCw size={14} aria-hidden="true" /> Refresh
              </button>
            </div>
          </section>

          <div className="f09-split">
            <section className="f09-card" aria-label="Monitored devices">
              <div className="f09-panel-head">
                <h2>Registered Devices ({total})</h2>
                <span className="f09-muted-xs">Page {pageNum} / {totalPages}</span>
              </div>

              {loading ? (
                <p className="f09-empty">Loading camera &amp; recorder health states…</p>
              ) : devices.length === 0 ? (
                <p className="f09-empty">
                  No active cameras or recorders match the selected filters. Register devices under
                  Sites &amp; Cameras to enable bounded health monitoring.
                </p>
              ) : (
                <div className="f09-table-wrap">
                  <table className="f09-table">
                    <thead>
                      <tr>
                        <th>Device</th>
                        <th>Site / Area</th>
                        <th>Health State</th>
                        <th>Last Checked</th>
                        <th>Streak</th>
                        <th>Sanitized Reason</th>
                      </tr>
                    </thead>
                    <tbody>
                      {devices.map((row) => {
                        const rowKey = `${row.device_type}:${row.device_id}`;
                        const metaStatus = healthStatusMeta(row.effective_status, row.is_stale);
                        return (
                          <tr
                            key={rowKey}
                            className={selectedKey === rowKey ? 'selected' : ''}
                            tabIndex={0}
                            onClick={() => void loadDeviceDetail(row)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter' || e.key === ' ') {
                                e.preventDefault();
                                void loadDeviceDetail(row);
                              }
                            }}
                          >
                            <td>
                              <strong>{row.name}</strong>
                              <div className="f09-muted-xs">
                                {row.device_type}{row.code ? ` · ${row.code}` : ''}
                              </div>
                            </td>
                            <td>
                              {row.site_name || '—'}
                              {row.area_name && <div className="f09-muted-xs">{row.area_name}</div>}
                            </td>
                            <td>
                              <span className={`f09-badge ${metaStatus.tone}`} aria-label={metaStatus.ariaLabel}>
                                {metaStatus.label}
                              </span>
                              <div className="f09-muted-xs">
                                {row.supported_checks.length > 0 ? row.supported_checks.join(', ') : 'Not configured'}
                              </div>
                            </td>
                            <td>
                              {formatEvidenceAge(row.evidence_age_seconds)}
                              <div className="f09-muted-xs">
                                {row.last_latency_ms !== null ? formatLatencyMs(row.last_latency_ms) : row.freshness_label}
                              </div>
                            </td>
                            <td>
                              +{row.consecutive_successes} / -{row.consecutive_failures}
                            </td>
                            <td className="f09-reason-cell">{row.sanitized_reason || '—'}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}

              <div className="f09-pagination">
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={offset === 0 || loading}
                  onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                >
                  Previous
                </button>
                <span className="f09-muted-xs">
                  Showing {devices.length === 0 ? 0 : offset + 1}–{offset + devices.length} of {total}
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

            {/* Detail Panel */}
            <section className="f09-card" aria-label="Device health detail">
              {!selectedKey && (
                <div className="f09-empty">
                  Select a camera or recorder to inspect RTSP, ONVIF, recorder channel, recording
                  availability, check history, and outage intervals.
                </div>
              )}
              {detailLoading && <div className="f09-empty">Loading device health timeline…</div>}
              {detailError && (
                <div className="f09-banner warn" role="alert">
                  <AlertTriangle size={15} aria-hidden="true" /> {detailError}
                </div>
              )}

              {detail && !detailLoading && (
                <div className="f09-detail-body">
                  <div className="f09-panel-head">
                    <div>
                      <h2>{detail.name}</h2>
                      <div className="f09-muted-xs">
                        {detail.device_type} · {detail.site_name || 'Unassigned site'}
                        {detail.area_name ? ` / ${detail.area_name}` : ''}
                      </div>
                    </div>
                    <span
                      className={`f09-badge ${healthStatusMeta(detail.effective_status, detail.is_stale).tone}`}
                    >
                      {healthStatusMeta(detail.effective_status, detail.is_stale).label}
                    </span>
                  </div>

                  {canManualCheck && (
                    <div className="f09-actions">
                      <button
                        type="button"
                        className="btn-primary"
                        disabled={checkingNow || !detail.is_configured}
                        onClick={() => void triggerManualCheck(detail, false)}
                      >
                        <Play size={13} aria-hidden="true" /> {checkingNow ? 'Probing…' : 'Check now (bounded probe)'}
                      </button>
                      {detail.device_type === 'RECORDER' && (
                        <button
                          type="button"
                          className="btn-secondary"
                          disabled={checkingNow || !detail.is_configured}
                          onClick={() => void triggerManualCheck(detail, true)}
                        >
                          Check + bounded recording search
                        </button>
                      )}
                    </div>
                  )}

                  {checkFeedback && <div className="f09-banner info">{checkFeedback}</div>}

                  <div className="f09-detail-grid">
                    <div>
                      <span className="f09-muted-xs">Last Checked</span>
                      <div>{formatEvidenceAge(detail.evidence_age_seconds)}</div>
                    </div>
                    <div>
                      <span className="f09-muted-xs">Last Successful Check</span>
                      <div>{detail.last_success_at ? new Date(detail.last_success_at).toLocaleString() : 'Never succeeded'}</div>
                    </div>
                    <div>
                      <span className="f09-muted-xs">Probe Latency</span>
                      <div>{formatLatencyMs(detail.last_latency_ms)}</div>
                    </div>
                    <div>
                      <span className="f09-muted-xs">Consecutive Streak</span>
                      <div>+{detail.consecutive_successes} ok / -{detail.consecutive_failures} fail</div>
                    </div>
                  </div>

                  <p className="f09-muted-xs">
                    <strong>Sanitized status reason:</strong> {detail.sanitized_reason || 'None'}
                  </p>

                  {/* Separate Health Dimensions */}
                  <div className="f09-dims-grid">
                    <div className="f09-dim-card">
                      <h3>RTSP Endpoint</h3>
                      <div className="f09-muted-xs">
                        {detail.dimensions.rtsp && 'ok' in detail.dimensions.rtsp
                          ? (detail.dimensions.rtsp.ok ? 'Probe succeeded' : `Failed (${String(detail.dimensions.rtsp.error_code || 'error')})`)
                          : (detail.device_type === 'RECORDER' ? 'Not applicable (recorder API)' : 'Not checked')}
                      </div>
                    </div>
                    <div className="f09-dim-card">
                      <h3>ONVIF Service</h3>
                      <div className="f09-muted-xs">
                        {detail.dimensions.onvif && 'ok' in detail.dimensions.onvif
                          ? (detail.dimensions.onvif.ok ? 'Device service responded' : `Failed (${String(detail.dimensions.onvif.error_code || 'error')})`)
                          : 'Not supported or not checked'}
                      </div>
                    </div>
                    <div className="f09-dim-card">
                      <h3>Recording Availability</h3>
                      <span className={`f09-badge ${recordingStatusMeta(detail.dimensions.recording_availability.status).tone}`}>
                        {recordingStatusMeta(detail.dimensions.recording_availability.status).label}
                      </span>
                      <div className="f09-muted-xs">
                        {String(detail.dimensions.recording_availability.details?.reason || '')}
                      </div>
                    </div>
                  </div>

                  {/* Recorder Channels when applicable */}
                  {detail.recorder_channels.length > 0 && (
                    <div className="f09-subbox">
                      <h3>Recorder Channels ({detail.recorder_channels.length})</h3>
                      <ul className="f09-list">
                        {detail.recorder_channels.map((ch) => (
                          <li key={ch.id}>
                            Ch {ch.channel_number}: <strong>{ch.name}</strong> ({ch.enabled ? 'Enabled' : 'Disabled'} · Recording: {ch.recording_support})
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {/* Outage & Recovery Incidents */}
                  <div className="f09-subbox">
                    <h3>Outage &amp; Recovery History ({detail.incidents.length})</h3>
                    {detail.incidents.length === 0 ? (
                      <p className="f09-muted-xs">No debounced outages recorded for this device.</p>
                    ) : (
                      <ul className="f09-list">
                        {detail.incidents.map((inc) => (
                          <li key={inc.id}>
                            <span className={`f09-badge ${inc.state === 'OPEN' ? 'danger' : 'ok'}`}>{inc.state}</span>{' '}
                            {inc.open_reason_code || 'OFFLINE'} · Opened {inc.opened_at ? new Date(inc.opened_at).toLocaleString() : '—'}
                            {' · '}Duration: {formatOutageDuration(inc.duration_seconds, inc.duration_uncertain)}
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>

                  {/* Check History Timeline */}
                  <div className="f09-subbox">
                    <h3>Recent Observations ({detail.recent_observations.length})</h3>
                    {detail.recent_observations.length === 0 ? (
                      <p className="f09-muted-xs">No persisted check observations yet.</p>
                    ) : (
                      <ul className="f09-list">
                        {detail.recent_observations.slice(0, 10).map((obs) => (
                          <li key={obs.id}>
                            <Clock size={12} aria-hidden="true" />{' '}
                            {obs.checked_at ? new Date(obs.checked_at).toLocaleString() : '—'} ·{' '}
                            <strong>{obs.health_status}</strong> ({obs.check_type}, {obs.trigger})
                            {obs.is_transition && <span className="f09-badge warn">Transition</span>}
                            {obs.latency_ms !== null && ` · ${formatLatencyMs(obs.latency_ms)}`}
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </div>
              )}
            </section>
          </div>
        </>
      )}

      {effectiveHealthTab === 'incidents' && (
        <section className="f09-card" aria-label="Operational health incidents">
          <div className="f09-panel-head">
            <h2>Debounced Operational Outage Incidents ({incidentsTotal})</h2>
            <select value={incidentState} onChange={(e) => setIncidentState(e.target.value)}>
              <option value="">Open &amp; Resolved</option>
              <option value="OPEN">Open only</option>
              <option value="RESOLVED">Resolved only</option>
            </select>
          </div>
          <p className="f09-muted-xs">
            Camera outages are tracked separately from AI detection events.
          </p>
          {incidents.length === 0 ? (
            <p className="f09-empty">No operational health incidents recorded.</p>
          ) : (
            <div className="f09-table-wrap">
              <table className="f09-table">
                <thead>
                  <tr>
                    <th>State</th>
                    <th>Device</th>
                    <th>Site</th>
                    <th>Opened</th>
                    <th>Resolved</th>
                    <th>Duration</th>
                    <th>Sanitized Reason</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {incidents.map((inc) => {
                    const normalizedType: 'CAMERA' | 'RECORDER' =
                      inc.device_type === 'RECORDER' ? 'RECORDER' : 'CAMERA';
                    const openIncidentDevice = () =>
                      void loadDeviceDetail({
                        device_id: inc.device_id,
                        device_type: normalizedType,
                      });
                    return (
                    <tr
                      key={inc.id}
                      tabIndex={0}
                      style={{ cursor: 'pointer' }}
                      onClick={openIncidentDevice}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          openIncidentDevice();
                        }
                      }}
                    >
                      <td>
                        <span className={`f09-badge ${inc.state === 'OPEN' ? 'danger' : 'ok'}`}>
                          {inc.state}
                        </span>
                      </td>
                      <td>
                        <strong>{inc.device_name || inc.device_id}</strong>
                        <div className="f09-muted-xs">{inc.device_type} · {inc.check_type}</div>
                      </td>
                      <td>{inc.site_name || '—'}</td>
                      <td>{inc.opened_at ? new Date(inc.opened_at).toLocaleString() : '—'}</td>
                      <td>{inc.resolved_at ? new Date(inc.resolved_at).toLocaleString() : 'Ongoing'}</td>
                      <td>{formatOutageDuration(inc.duration_seconds, inc.duration_uncertain)}</td>
                      <td>{inc.open_sanitized_reason || '—'}</td>
                      <td onClick={(e) => e.stopPropagation()}>
                        <button
                          type="button"
                          className="btn-secondary"
                          onClick={openIncidentDevice}
                        >
                          Open
                        </button>
                      </td>
                    </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {effectiveHealthTab === 'policy' && policyDraft && (
        <section className="f09-card" aria-label="Health monitoring policy">
          <div className="f09-panel-head">
            <h2>Health Monitoring Policy &amp; Resource Bounds</h2>
            {!canEditPolicy && <span className="f09-badge muted">Read-only (admin required to edit)</span>}
          </div>

          <div className="f09-filter-grid">
            <label className="f09-checkbox">
              <input
                type="checkbox"
                disabled={!canEditPolicy}
                checked={policyDraft.enabled}
                onChange={(e) => setPolicyDraft({ ...policyDraft, enabled: e.target.checked })}
              />
              <span>Background monitoring enabled</span>
            </label>
            <label>
              <span>Lightweight probe interval (s)</span>
              <input
                type="number"
                disabled={!canEditPolicy}
                min={15}
                max={3600}
                value={policyDraft.lightweight_interval_seconds}
                onChange={(e) => setPolicyDraft({ ...policyDraft, lightweight_interval_seconds: Number(e.target.value) })}
              />
            </label>
            <label>
              <span>Recorder search interval (s)</span>
              <input
                type="number"
                disabled={!canEditPolicy}
                min={60}
                max={86400}
                value={policyDraft.recorder_search_interval_seconds}
                onChange={(e) => setPolicyDraft({ ...policyDraft, recorder_search_interval_seconds: Number(e.target.value) })}
              />
            </label>
            <label>
              <span>Probe timeout (s)</span>
              <input
                type="number"
                disabled={!canEditPolicy}
                min={1}
                max={20}
                step={0.5}
                value={policyDraft.probe_timeout_seconds}
                onChange={(e) => setPolicyDraft({ ...policyDraft, probe_timeout_seconds: Number(e.target.value) })}
              />
            </label>
            <label>
              <span>Max concurrency (1–4)</span>
              <input
                type="number"
                disabled={!canEditPolicy}
                min={1}
                max={4}
                value={policyDraft.max_concurrency}
                onChange={(e) => setPolicyDraft({ ...policyDraft, max_concurrency: Number(e.target.value) })}
              />
            </label>
            <label>
              <span>Failure threshold (hysteresis)</span>
              <input
                type="number"
                disabled={!canEditPolicy}
                min={1}
                max={10}
                value={policyDraft.failure_threshold}
                onChange={(e) => setPolicyDraft({ ...policyDraft, failure_threshold: Number(e.target.value) })}
              />
            </label>
            <label>
              <span>Recovery threshold (hysteresis)</span>
              <input
                type="number"
                disabled={!canEditPolicy}
                min={1}
                max={10}
                value={policyDraft.recovery_threshold}
                onChange={(e) => setPolicyDraft({ ...policyDraft, recovery_threshold: Number(e.target.value) })}
              />
            </label>
            <label>
              <span>Stale threshold (s)</span>
              <input
                type="number"
                disabled={!canEditPolicy}
                min={30}
                max={86400}
                value={policyDraft.stale_threshold_seconds}
                onChange={(e) => setPolicyDraft({ ...policyDraft, stale_threshold_seconds: Number(e.target.value) })}
              />
            </label>
            <label>
              <span>Retention (days)</span>
              <input
                type="number"
                disabled={!canEditPolicy}
                min={1}
                max={365}
                value={policyDraft.retention_days}
                onChange={(e) => setPolicyDraft({ ...policyDraft, retention_days: Number(e.target.value) })}
              />
            </label>
          </div>

          {canEditPolicy && (
            <div className="f09-actions">
              <button type="button" className="btn-primary" disabled={policySaving} onClick={() => void savePolicy()}>
                <CheckCircle2 size={14} aria-hidden="true" /> {policySaving ? 'Saving…' : 'Save policy'}
              </button>
            </div>
          )}
          {policyFeedback && <div className="f09-banner info">{policyFeedback}</div>}

          {meta?.disclosures && (
            <ul className="f09-list">
              {meta.disclosures.map((d, idx) => (
                <li key={idx} className="f09-muted-xs">{d}</li>
              ))}
            </ul>
          )}
        </section>
      )}
    </div>
  );
}
