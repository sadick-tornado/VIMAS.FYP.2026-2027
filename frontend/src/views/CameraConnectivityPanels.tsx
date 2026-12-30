import { useCallback, useEffect, useState, type FormEvent } from 'react';

import {
  Activity,
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  CircleStop,
  Download,
  HardDrive,
  Link2,
  Play,
  Radar,
  RefreshCw,
  ShieldCheck,
  Square,
  Video,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';

import {
  api,
  type CameraConnectivityDetail,
  type CameraInventoryRecord,
  type ConnectivityMeta,
  type DiscoveredDeviceRecord,
  type RecorderDeviceRecord,
  type RecordingRetrievalTaskRecord,
  type SiteRecord,
} from '../services/api';
import { EmptyState, LoadingIndicator, Notice, StatusBadge } from '../components/ui';
import { connectionLabels, labelFor } from './siteRegistryLabels';

export function connectionTone(state: string | null | undefined): 'good' | 'warn' | 'bad' | 'neutral' {
  switch (state) {
    case 'ONLINE':
      return 'good';
    case 'CONNECTING':
    case 'CONFIGURED':
    case 'DISCOVERED':
    case 'DEGRADED':
      return 'warn';
    case 'OFFLINE':
    case 'AUTH_FAILED':
    case 'ERROR':
    case 'UNSUPPORTED':
      return 'bad';
    default:
      return 'neutral';
  }
}

function errMsg(cause: unknown, fallback: string): string {
  if (cause && typeof cause === 'object' && 'payload' in cause) {
    const detail = (cause as { payload?: { detail?: unknown } }).payload?.detail;
    if (detail && typeof detail === 'object' && 'message' in detail) {
      const d = detail as { error_code?: string; message?: string };
      return d.error_code ? `[${d.error_code}] ${d.message}` : String(d.message);
    }
  }
  return cause instanceof Error ? cause.message : fallback;
}

/* -------------------------------------------------------------------------- */
/* Camera Connectivity Inspector (embedded in CameraDetailsModal)             */
/* -------------------------------------------------------------------------- */

type InspectorTab = 'connection' | 'capabilities' | 'preview' | 'ptz';

export function CameraConnectivityInspector({
  camera,
  canManage,
  onUpdated,
}: {
  camera: CameraInventoryRecord;
  canManage: boolean;
  onUpdated?: () => void;
}) {
  const [tab, setTab] = useState<InspectorTab>('connection');
  const [meta, setMeta] = useState<ConnectivityMeta | null>(null);
  const [detail, setDetail] = useState<CameraConnectivityDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  // Form fields (credentials NEVER prefilled from API)
  const [protocolMode, setProtocolMode] = useState('MANUAL_RTSP');
  const [host, setHost] = useState('');
  const [rtspPort, setRtspPort] = useState('554');
  const [rtspScheme, setRtspScheme] = useState('rtsp');
  const [rtspPath, setRtspPath] = useState('');
  const [substreamPath, setSubstreamPath] = useState('');
  const [rtspTransport, setRtspTransport] = useState('tcp');
  const [onvifPort, setOnvifPort] = useState('80');
  const [onvifUseTls, setOnvifUseTls] = useState(false);
  const [tlsVerify, setTlsVerify] = useState(true);
  const [trustedCert, setTrustedCert] = useState('');
  const [monitoringProfile, setMonitoringProfile] = useState('substream');
  const [syncRuntime, setSyncRuntime] = useState(false);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [clearCreds, setClearCreds] = useState(false);

  // Preview state
  const [previewProfile, setPreviewProfile] = useState<'substream' | 'main'>('substream');
  const [previewCacheKey, setPreviewCacheKey] = useState(0);

  // PTZ state
  const [ptzPreset, setPtzPreset] = useState('');
  const [confirmPreset, setConfirmPreset] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [m, d] = await Promise.all([
        api.connectivityMeta(),
        api.cameraConnectivity(camera.id),
      ]);
      setMeta(m);
      setDetail(d);
      if (d.connection) {
        setProtocolMode(d.connection.protocol_mode);
        setHost(d.connection.host);
        setRtspPort(String(d.connection.rtsp_port));
        setRtspScheme(d.connection.rtsp_scheme);
        setRtspPath(d.connection.rtsp_path ?? '');
        setSubstreamPath(d.connection.substream_path ?? '');
        setRtspTransport(d.connection.rtsp_transport);
        setOnvifPort(d.connection.onvif_port ? String(d.connection.onvif_port) : '80');
        setOnvifUseTls(d.connection.onvif_use_tls);
        setTlsVerify(d.connection.tls_verify);
        setTrustedCert(d.connection.trusted_cert_sha256 ?? '');
        setMonitoringProfile(d.connection.selected_monitoring_profile || 'substream');
      }
      const presets = d.capability_snapshot?.ptz_capabilities?.presets ?? [];
      if (presets.length > 0 && !ptzPreset) {
        setPtzPreset(presets[0].token);
      }
    } catch (cause) {
      setError(errMsg(cause, 'Could not load camera connectivity state.'));
    } finally {
      setLoading(false);
    }
  }, [camera.id, ptzPreset]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleSave = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const payload: Record<string, unknown> = {
        protocol_mode: protocolMode,
        host: host.trim(),
        rtsp_port: Number(rtspPort) || 554,
        rtsp_scheme: rtspScheme,
        rtsp_path: rtspPath.trim() || null,
        substream_path: substreamPath.trim() || null,
        rtsp_transport: rtspTransport,
        onvif_port: onvifPort ? Number(onvifPort) : null,
        onvif_use_tls: onvifUseTls,
        tls_verify: tlsVerify,
        trusted_cert_sha256: trustedCert.trim() || null,
        selected_monitoring_profile: monitoringProfile,
        clear_credentials: clearCreds,
        sync_runtime_camera: syncRuntime,
      };
      if (!clearCreds && (username.trim() || password)) {
        payload.username = username.trim();
        payload.password = password;
      }
      const saved = await api.configureCameraConnectivity(camera.id, payload);
      setDetail(saved);
      setUsername('');
      setPassword('');
      setClearCreds(false);
      setNotice('Connection configuration saved securely.');
      onUpdated?.();
    } catch (cause) {
      setError(errMsg(cause, 'Could not save connection configuration.'));
    } finally {
      setBusy(false);
    }
  };

  const handleRtspTest = async (profile: 'main' | 'substream') => {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await api.testCameraRtsp(camera.id, profile);
      if (res.success) {
        setNotice(`RTSP ${profile} stream verified (${String(res.stream.video_codec ?? 'video')} ${String(res.stream.width ?? '?')}×${String(res.stream.height ?? '?')}).`);
      } else {
        setError(`[${res.error_code ?? 'RTSP_ERROR'}] ${res.error_message ?? 'RTSP test failed.'}`);
      }
      await load();
      onUpdated?.();
    } catch (cause) {
      setError(errMsg(cause, 'RTSP probe failed.'));
    } finally {
      setBusy(false);
    }
  };

  const handleOnvifInspect = async () => {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api.inspectCameraOnvif(camera.id);
      setNotice('ONVIF device inspection completed and capability snapshot updated.');
      await load();
      onUpdated?.();
    } catch (cause) {
      setError(errMsg(cause, 'ONVIF device inspection failed.'));
    } finally {
      setBusy(false);
    }
  };

  const handleFetchProfile = async (token: string, slot: 'main' | 'substream') => {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api.fetchCameraProfileUri(camera.id, token, slot);
      setNotice(`Saved sanitized RTSP stream path from ONVIF profile '${token}' to ${slot}.`);
      await load();
    } catch (cause) {
      setError(errMsg(cause, 'Could not fetch ONVIF stream URI.'));
    } finally {
      setBusy(false);
    }
  };

  const handleStartPreview = async () => {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api.startCameraPreview(camera.id, previewProfile);
      setPreviewCacheKey(Date.now());
      await load();
    } catch (cause) {
      setError(errMsg(cause, 'Could not start preview stream.'));
    } finally {
      setBusy(false);
    }
  };

  const handleStopPreview = async () => {
    setBusy(true);
    setError('');
    try {
      await api.stopCameraPreview(camera.id, previewProfile);
      await load();
    } catch (cause) {
      setError(errMsg(cause, 'Could not stop preview stream.'));
    } finally {
      setBusy(false);
    }
  };

  const handlePtz = async (
    action: 'continuous_move' | 'relative_move' | 'goto_preset' | 'stop',
    opts: { pan?: number; tilt?: number; zoom?: number } = {},
  ) => {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api.sendCameraPtz(camera.id, {
        action,
        pan: opts.pan ?? 0,
        tilt: opts.tilt ?? 0,
        zoom: opts.zoom ?? 0,
        duration_seconds: 1.0,
        preset_token: action === 'goto_preset' ? ptzPreset : undefined,
        confirm_preset: action === 'goto_preset' ? confirmPreset : false,
      });
      setNotice(`PTZ ${action} command acknowledged.`);
    } catch (cause) {
      setError(errMsg(cause, 'PTZ command rejected.'));
    } finally {
      setBusy(false);
    }
  };

  if (loading && !detail) {
    return <LoadingIndicator label="Loading connectivity diagnostics" />;
  }

  const snap = detail?.capability_snapshot;
  const ptz = snap?.ptz_capabilities;
  const activeStream = detail?.active_streams?.[previewProfile] ?? null;

  return (
    <div className="f03-inspector">
      {meta && !meta.credential_vault.configured ? (
        <Notice kind="info">
          Credential encryption is not configured ({meta.credential_vault.setup_hint}).
        </Notice>
      ) : null}
      {notice ? <Notice kind="success">{notice}</Notice> : null}
      {error ? <Notice kind="error">{error}</Notice> : null}

      <div className="f03-subtabs" role="tablist">
        <button type="button" className={`sc-tab ${tab === 'connection' ? 'is-active' : ''}`} onClick={() => setTab('connection')}>
          <Link2 size={13} /> Connection &amp; Secrets
        </button>
        <button type="button" className={`sc-tab ${tab === 'capabilities' ? 'is-active' : ''}`} onClick={() => setTab('capabilities')}>
          <ShieldCheck size={13} /> Capabilities &amp; Profiles
        </button>
        <button type="button" className={`sc-tab ${tab === 'preview' ? 'is-active' : ''}`} onClick={() => setTab('preview')}>
          <Video size={13} /> Live Preview &amp; Health
        </button>
        <button type="button" className={`sc-tab ${tab === 'ptz' ? 'is-active' : ''}`} onClick={() => setTab('ptz')}>
          <Activity size={13} /> Manual PTZ
        </button>
      </div>

      {tab === 'connection' ? (
        <form className="f03-form" onSubmit={handleSave}>
          <div className="f03-grid-2">
            <label className="sc-field">
              <span className="sc-field-label">Protocol mode</span>
              <select value={protocolMode} onChange={(e) => setProtocolMode(e.target.value)} disabled={!canManage || busy}>
                <option value="MANUAL_RTSP">Manual RTSP</option>
                <option value="ONVIF">ONVIF + RTSP</option>
                <option value="NVR_CHANNEL">NVR / DVR Channel</option>
              </select>
            </label>
            <label className="sc-field">
              <span className="sc-field-label">Camera host / IP</span>
              <input value={host} onChange={(e) => setHost(e.target.value)} placeholder="192.168.1.50" required disabled={!canManage || busy} />
            </label>
            <label className="sc-field">
              <span className="sc-field-label">RTSP scheme &amp; port</span>
              <div className="f03-inline">
                <select value={rtspScheme} onChange={(e) => setRtspScheme(e.target.value)} disabled={!canManage || busy}>
                  <option value="rtsp">rtsp://</option>
                  <option value="rtsps">rtsps://</option>
                </select>
                <input type="number" value={rtspPort} onChange={(e) => setRtspPort(e.target.value)} min={1} max={65535} disabled={!canManage || busy} />
              </div>
            </label>
            <label className="sc-field">
              <span className="sc-field-label">RTSP transport</span>
              <select value={rtspTransport} onChange={(e) => setRtspTransport(e.target.value)} disabled={!canManage || busy}>
                <option value="tcp">RTSP over TCP (default)</option>
                <option value="udp">RTSP over UDP</option>
                <option value="auto">Auto (TCP fallback UDP)</option>
              </select>
            </label>
            <label className="sc-field">
              <span className="sc-field-label">Main stream path (no credentials)</span>
              <input value={rtspPath} onChange={(e) => setRtspPath(e.target.value)} placeholder="/Streaming/Channels/101" disabled={!canManage || busy} />
            </label>
            <label className="sc-field">
              <span className="sc-field-label">Substream path (preferred for monitoring)</span>
              <input value={substreamPath} onChange={(e) => setSubstreamPath(e.target.value)} placeholder="/Streaming/Channels/102" disabled={!canManage || busy} />
            </label>
            <label className="sc-field">
              <span className="sc-field-label">ONVIF port</span>
              <input type="number" value={onvifPort} onChange={(e) => setOnvifPort(e.target.value)} min={1} max={65535} disabled={!canManage || busy} />
            </label>
            <label className="sc-field">
              <span className="sc-field-label">Monitoring profile preference</span>
              <select value={monitoringProfile} onChange={(e) => setMonitoringProfile(e.target.value)} disabled={!canManage || busy}>
                <option value="substream">Substream (lower CPU)</option>
                <option value="main">Main stream</option>
              </select>
            </label>
          </div>

          <div className="f03-cred-box">
            <strong>Encrypted device credentials</strong>
            <span className="f03-muted">
              {detail?.credentials.configured
                ? `Stored in AES-256-GCM vault (${detail.credentials.scheme}). Leave blank to keep existing credentials; values are never displayed.`
                : 'No credentials stored. Enter username and password to encrypt separately from camera metadata.'}
            </span>
            <div className="f03-grid-2">
              <input
                type="text"
                autoComplete="off"
                placeholder="Username (masked after save)"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                disabled={!canManage || busy || clearCreds}
              />
              <input
                type="password"
                autoComplete="new-password"
                placeholder="Password (never returned by API)"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                disabled={!canManage || busy || clearCreds}
              />
            </div>
            <div className="f03-checks">
              <label>
                <input type="checkbox" checked={onvifUseTls} onChange={(e) => setOnvifUseTls(e.target.checked)} disabled={!canManage || busy} />
                Use HTTPS/TLS for ONVIF
              </label>
              {onvifUseTls ? (
                <label>
                  <input type="checkbox" checked={tlsVerify} onChange={(e) => setTlsVerify(e.target.checked)} disabled={!canManage || busy} />
                  Verify CA certificate
                </label>
              ) : null}
              <label>
                <input type="checkbox" checked={syncRuntime} onChange={(e) => setSyncRuntime(e.target.checked)} disabled={!canManage || busy} />
                Link / sync runtime Camera for Live Monitoring
              </label>
              {detail?.credentials.configured ? (
                <label>
                  <input type="checkbox" checked={clearCreds} onChange={(e) => setClearCreds(e.target.checked)} disabled={!canManage || busy} />
                  Clear stored credentials
                </label>
              ) : null}
            </div>
            {onvifUseTls && !tlsVerify ? (
              <input
                value={trustedCert}
                onChange={(e) => setTrustedCert(e.target.value)}
                placeholder="Required 64-char SHA-256 certificate fingerprint to trust self-signed device"
                disabled={!canManage || busy}
              />
            ) : null}
          </div>

          {canManage ? (
            <div className="f03-actions">
              <button type="submit" className="button button-primary" disabled={busy || !host.trim()}>
                Save configuration
              </button>
              <button type="button" className="button button-secondary" disabled={busy || !detail?.configured} onClick={() => void handleRtspTest('main')}>
                Test Main RTSP
              </button>
              <button type="button" className="button button-secondary" disabled={busy || !detail?.configured} onClick={() => void handleRtspTest('substream')}>
                Test Substream RTSP
              </button>
              <button type="button" className="button button-secondary" disabled={busy || !detail?.configured} onClick={() => void handleOnvifInspect()}>
                Inspect ONVIF
              </button>
              {detail?.connection ? (
                detail.connection.enabled ? (
                  <button
                    type="button"
                    className="button button-secondary"
                    disabled={busy}
                    onClick={() => void api.disableCameraConnectivity(camera.id).then(load).then(() => onUpdated?.())}
                  >
                    Disable
                  </button>
                ) : (
                  <button
                    type="button"
                    className="button button-secondary"
                    disabled={busy}
                    onClick={() => void api.enableCameraConnectivity(camera.id).then(load).then(() => onUpdated?.())}
                  >
                    Enable
                  </button>
                )
              ) : null}
            </div>
          ) : null}
        </form>
      ) : null}

      {tab === 'capabilities' ? (
        <div className="f03-section">
          <div className="f03-kv">
            <span>Operator-declared type: <strong>{detail?.camera_inventory.camera_type_declared ?? 'UNKNOWN'}</strong></span>
            <span>Capability certainty: <StatusBadge tone="neutral">{snap?.certainty_level ?? detail?.camera_inventory.capability_certainty ?? 'UNKNOWN'}</StatusBadge></span>
            <span>Last inspected: <strong>{snap?.observed_at ? new Date(snap.observed_at).toLocaleString() : 'Never'}</strong></span>
          </div>
          {!snap ? (
            <EmptyState
              icon={ShieldCheck}
              title="No device capability snapshot yet"
              description="Run an ONVIF inspection or RTSP stream test to observe real device capabilities separately from operator declarations."
            />
          ) : (
            <>
              <dl className="sc-details">
                <div><dt>Device</dt><dd>{[snap.manufacturer, snap.device_model, snap.firmware_version].filter(Boolean).join(' · ') || '—'}</dd></div>
                <div><dt>Serial (masked)</dt><dd>{snap.serial_masked ?? '—'}</dd></div>
                <div><dt>Clock offset</dt><dd>{snap.clock_offset_seconds !== null ? `${snap.clock_offset_seconds}s` : '—'}</dd></div>
                <div><dt>Self-reported ONVIF profiles</dt><dd>{snap.advertised_profiles.length ? snap.advertised_profiles.join(', ') : 'None advertised'}</dd></div>
                <div><dt>Authoritative conformance verified</dt><dd>{snap.conformance_verified_profiles.length ? snap.conformance_verified_profiles.join(', ') : 'Not independently checked against ONVIF DB'}</dd></div>
              </dl>

              {snap.media_profiles.length > 0 ? (
                <div className="table-wrap">
                  <table className="sc-table">
                    <thead>
                      <tr><th>Profile</th><th>Encoding</th><th>Resolution</th><th>FPS</th>{canManage ? <th>Assign</th> : null}</tr>
                    </thead>
                    <tbody>
                      {snap.media_profiles.map((p) => (
                        <tr key={p.token}>
                          <td><code>{p.token}</code> ({p.name})</td>
                          <td>{p.encoding ?? '—'}</td>
                          <td>{p.width && p.height ? `${p.width}×${p.height}` : '—'}</td>
                          <td>{p.fps ?? '—'}</td>
                          {canManage ? (
                            <td className="f03-inline">
                              <button type="button" className="button button-secondary" disabled={busy} onClick={() => void handleFetchProfile(p.token, 'main')}>Main</button>
                              <button type="button" className="button button-secondary" disabled={busy} onClick={() => void handleFetchProfile(p.token, 'substream')}>Sub</button>
                            </td>
                          ) : null}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : null}

              <div className="f03-matrix">
                {Object.entries(snap.feature_matrix).map(([feat, info]) => (
                  <div key={feat} className="f03-matrix-item">
                    <span>{feat}</span>
                    <StatusBadge tone={info.supported ? 'good' : 'neutral'}>
                      {info.supported ? (info.certainty ?? 'supported') : 'unsupported'}
                    </StatusBadge>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      ) : null}

      {tab === 'preview' ? (
        <div className="f03-section">
          <div className="f03-actions">
            <select value={previewProfile} onChange={(e) => setPreviewProfile(e.target.value as 'main' | 'substream')}>
              <option value="substream">Substream (CPU-safe preview)</option>
              <option value="main">Main stream</option>
            </select>
            {canManage ? (
              <>
                <button type="button" className="button button-primary" disabled={busy || !detail?.configured} onClick={() => void handleStartPreview()}>
                  <Play size={14} /> Open Preview
                </button>
                <button type="button" className="button button-secondary" disabled={busy || !activeStream} onClick={() => void handleStopPreview()}>
                  <Square size={14} /> Stop Preview
                </button>
              </>
            ) : null}
            <button type="button" className="icon-button" aria-label="Refresh health" onClick={() => void load()}>
              <RefreshCw size={14} />
            </button>
          </div>

          <div className="f03-kv">
            <span>State: <StatusBadge tone={connectionTone(detail?.connection?.connection_state)}>{labelFor(connectionLabels, detail?.connection?.connection_state ?? 'NOT_CONFIGURED')}</StatusBadge></span>
            {detail?.connection?.is_test_source ? <StatusBadge tone="warn">TEST SOURCE</StatusBadge> : null}
            <span>Latency: <strong>{detail?.connection?.last_latency_ms != null ? `${detail.connection.last_latency_ms} ms` : '—'}</strong></span>
            <span>Error: <strong>{detail?.connection?.last_error_code ?? 'None'}</strong></span>
          </div>
          {detail?.connection?.last_error_message ? (
            <Notice kind="error">{detail.connection.last_error_message}</Notice>
          ) : null}

          {activeStream ? (
            <div className="f03-preview-frame">
              <img
                src={api.cameraPreviewUrl(camera.id, previewProfile, previewCacheKey)}
                alt={`Live preview for ${camera.name}`}
              />
              <div className="f03-muted">
                Stream state: {activeStream.state} · Measured FPS: {activeStream.measured_fps} · Viewers: {activeStream.consumer_count} · Sanitized URI: <code>{activeStream.sanitized_uri}</code>
              </div>
            </div>
          ) : (
            <EmptyState
              icon={Video}
              title="Preview stream is idle"
              description="Streams open on demand and stop automatically when unwatched to protect CPU resources. Raw RTSP credentials are never sent to the browser."
            />
          )}
        </div>
      ) : null}

      {tab === 'ptz' ? (
        <div className="f03-section">
          {!ptz?.supported ? (
            <EmptyState
              icon={Activity}
              title="PTZ not supported or not verified"
              description="Manual PTZ controls remain hidden until ONVIF inspection verifies an active PTZ service and supported nodes on this camera."
            />
          ) : !canManage ? (
            <Notice kind="info">Viewer accounts cannot issue manual PTZ commands (requires cameras.ptz.control permission).</Notice>
          ) : (
            <div className="f03-ptz-box">
              <div className="f03-ptz-pad">
                {ptz.continuous_move ? (
                  <>
                    <div />
                    <button type="button" className="button button-secondary" disabled={busy} onClick={() => void handlePtz('continuous_move', { tilt: 0.4 })}><ArrowUp size={15} /></button>
                    <div />
                    <button type="button" className="button button-secondary" disabled={busy} onClick={() => void handlePtz('continuous_move', { pan: -0.4 })}><ArrowLeft size={15} /></button>
                    <button type="button" className="button button-danger" disabled={busy} onClick={() => void handlePtz('stop')}><CircleStop size={15} /> STOP</button>
                    <button type="button" className="button button-secondary" disabled={busy} onClick={() => void handlePtz('continuous_move', { pan: 0.4 })}><ArrowRight size={15} /></button>
                    <div />
                    <button type="button" className="button button-secondary" disabled={busy} onClick={() => void handlePtz('continuous_move', { tilt: -0.4 })}><ArrowDown size={15} /></button>
                    <div />
                  </>
                ) : (
                  <button type="button" className="button button-danger" disabled={busy} onClick={() => void handlePtz('stop')}><CircleStop size={15} /> STOP</button>
                )}
              </div>

              {ptz.zoom ? (
                <div className="f03-actions">
                  <button type="button" className="button button-secondary" disabled={busy} onClick={() => void handlePtz('continuous_move', { zoom: 0.4 })}><ZoomIn size={14} /> Zoom In</button>
                  <button type="button" className="button button-secondary" disabled={busy} onClick={() => void handlePtz('continuous_move', { zoom: -0.4 })}><ZoomOut size={14} /> Zoom Out</button>
                </div>
              ) : null}

              {ptz.presets_supported && (ptz.presets?.length ?? 0) > 0 ? (
                <div className="f03-actions">
                  <select value={ptzPreset} onChange={(e) => setPtzPreset(e.target.value)}>
                    {(ptz.presets ?? []).map((pr) => (
                      <option key={pr.token} value={pr.token}>{pr.name} ({pr.token})</option>
                    ))}
                  </select>
                  <label>
                    <input type="checkbox" checked={confirmPreset} onChange={(e) => setConfirmPreset(e.target.checked)} />
                    Confirm preset move
                  </label>
                  <button type="button" className="button button-primary" disabled={busy || !confirmPreset || !ptzPreset} onClick={() => void handlePtz('goto_preset')}>
                    Go to Preset
                  </button>
                </div>
              ) : null}
            </div>
          )}
        </div>
      ) : null}
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/* Explicit ONVIF Discovery Tab                                               */
/* -------------------------------------------------------------------------- */

export function OnvifDiscoveryPanel({
  canManage,
  onMapped,
}: {
  canManage: boolean;
  onMapped: () => void;
}) {
  const [scope, setScope] = useState('multicast');
  const [devices, setDevices] = useState<DiscoveredDeviceRecord[]>([]);
  const [cameras, setCameras] = useState<CameraInventoryRecord[]>([]);
  const [selectedMap, setSelectedMap] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const load = useCallback(async () => {
    try {
      const [dRes, cRes] = await Promise.all([
        api.discoveredDevices(),
        api.cameraInventory({ status: 'ACTIVE', limit: 100, offset: 0 }),
      ]);
      setDevices(dRes.items);
      setCameras(cRes.items);
    } catch (cause) {
      setError(errMsg(cause, 'Could not load discovered devices.'));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const runDiscovery = async () => {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await api.discoverOnvif(scope.trim() || 'multicast', 4.0);
      setNotice(`Discovery complete (${res.scope_value}): ${res.discovered_count} ONVIF device(s) observed.`);
      await load();
    } catch (cause) {
      setError(errMsg(cause, 'ONVIF discovery failed.'));
    } finally {
      setBusy(false);
    }
  };

  const mapDevice = async (discId: string) => {
    const camId = selectedMap[discId];
    if (!camId) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api.mapDiscoveredDevice(discId, camId);
      setNotice('Mapped discovered ONVIF device to camera inventory record. Configure credentials & inspect ONVIF in camera details.');
      await load();
      onMapped();
    } catch (cause) {
      setError(errMsg(cause, 'Could not map discovered device.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel sc-panel">
      {notice ? <Notice kind="success">{notice}</Notice> : null}
      {error ? <Notice kind="error">{error}</Notice> : null}
      <div className="panel-heading">
        <div>
          <h2>ONVIF WS-Discovery</h2>
          <p>Explicit, user-triggered local discovery (UDP multicast 239.255.255.250:3702 or bounded private /24 subnet). Discovered devices are never auto-activated.</p>
        </div>
      </div>
      <div className="f03-actions">
        <input
          value={scope}
          onChange={(e) => setScope(e.target.value)}
          placeholder="multicast or private /24 (e.g. 192.168.1.0/24)"
          disabled={!canManage || busy}
        />
        {canManage ? (
          <button type="button" className="button button-primary" disabled={busy} onClick={() => void runDiscovery()}>
            <Radar size={14} /> Run ONVIF Discovery
          </button>
        ) : null}
        <button type="button" className="icon-button" aria-label="Refresh discovered devices" onClick={() => void load()}>
          <RefreshCw size={14} />
        </button>
      </div>

      {devices.length === 0 ? (
        <EmptyState
          icon={Radar}
          title="No ONVIF devices discovered yet"
          description="Run discovery on your local camera subnet, or configure a camera manually via RTSP from the Camera Inventory tab."
        />
      ) : (
        <div className="table-wrap">
          <table className="sc-table">
            <thead>
              <tr><th>Host</th><th>Device</th><th>Status</th>{canManage ? <th>Assign to Camera</th> : null}</tr>
            </thead>
            <tbody>
              {devices.map((d) => (
                <tr key={d.id}>
                  <td><code>{d.host}:{d.port}</code></td>
                  <td>{[d.manufacturer, d.device_model].filter(Boolean).join(' · ') || d.device_urn}</td>
                  <td><StatusBadge tone={d.status === 'MAPPED' ? 'good' : 'warn'}>{d.status}</StatusBadge></td>
                  {canManage ? (
                    <td className="f03-inline">
                      <select
                        value={selectedMap[d.id] ?? ''}
                        onChange={(e) => setSelectedMap((prev) => ({ ...prev, [d.id]: e.target.value }))}
                      >
                        <option value="">Select camera inventory…</option>
                        {cameras.map((c) => (
                          <option key={c.id} value={c.id}>{c.code} · {c.name}</option>
                        ))}
                      </select>
                      <button type="button" className="button button-secondary" disabled={busy || !selectedMap[d.id]} onClick={() => void mapDevice(d.id)}>
                        Map
                      </button>
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

/* -------------------------------------------------------------------------- */
/* NVR / DVR Recorders & Recording Retrieval Tab                              */
/* -------------------------------------------------------------------------- */

export function RecordersPanel({ canManage }: { canManage: boolean }) {
  const [recorders, setRecorders] = useState<RecorderDeviceRecord[]>([]);
  const [sites, setSites] = useState<SiteRecord[]>([]);
  const [cameras, setCameras] = useState<CameraInventoryRecord[]>([]);
  const [tasks, setTasks] = useState<RecordingRetrievalTaskRecord[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  // Create recorder form
  const [siteId, setSiteId] = useState('');
  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [host, setHost] = useState('');
  const [protocolMode, setProtocolMode] = useState('ONVIF_PROFILE_G');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');

  // Recording search/retrieve state
  const [activeRecId, setActiveRecId] = useState('');
  const [activeChanId, setActiveChanId] = useState('');
  const [startIso, setStartIso] = useState('');
  const [endIso, setEndIso] = useState('');
  const [tzName, setTzName] = useState('UTC');

  const load = useCallback(async () => {
    try {
      const [rRes, sRes, cRes, tRes] = await Promise.all([
        api.recorders(),
        api.sites({ status: 'ACTIVE', limit: 100, offset: 0 }),
        api.cameraInventory({ status: 'ACTIVE', limit: 100, offset: 0 }),
        api.retrievalTasks(),
      ]);
      setRecorders(rRes.items);
      setSites(sRes.items);
      setCameras(cRes.items);
      setTasks(tRes.items);
      if (sRes.items.length > 0 && !siteId) setSiteId(sRes.items[0].id);
      if (rRes.items.length > 0 && !activeRecId) setActiveRecId(rRes.items[0].id);
    } catch (cause) {
      setError(errMsg(cause, 'Could not load NVR/DVR recorders.'));
    }
  }, [siteId, activeRecId]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api.createRecorder({
        site_id: siteId,
        code: code.trim(),
        name: name.trim(),
        host: host.trim(),
        protocol_mode: protocolMode,
        vendor_adapter: protocolMode === 'RTSP_CHANNELS_ONLY' ? 'rtsp_channels_only' : 'generic_onvif',
        username: username.trim() || undefined,
        password: password || undefined,
      });
      setCode('');
      setName('');
      setHost('');
      setUsername('');
      setPassword('');
      setNotice('Recorder registered.');
      await load();
    } catch (cause) {
      setError(errMsg(cause, 'Could not register recorder.'));
    } finally {
      setBusy(false);
    }
  };

  const handleRetrieve = async (e: FormEvent) => {
    e.preventDefault();
    if (!activeRecId || !startIso || !endIso) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api.retrieveRecorderRecording(activeRecId, {
        channel_id: activeChanId || null,
        start_time: new Date(startIso).toISOString(),
        end_time: new Date(endIso).toISOString(),
        timezone_name: tzName || 'UTC',
      });
      setNotice('Recording retrieval queued. Completed clips are saved to Evidence without automatically running AI analysis.');
      await load();
    } catch (cause) {
      setError(errMsg(cause, 'Could not start recording retrieval.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="f03-section">
      {notice ? <Notice kind="success">{notice}</Notice> : null}
      {error ? <Notice kind="error">{error}</Notice> : null}

      {canManage ? (
        <section className="panel sc-panel">
          <div className="panel-heading">
            <div>
              <h2>Register NVR / DVR Recorder</h2>
              <p>Capability-driven recorder registration. Supports ONVIF Profile G where devices expose it, or honest RTSP-channel-only mode.</p>
            </div>
          </div>
          <form className="f03-grid-2" onSubmit={handleCreate}>
            <select value={siteId} onChange={(e) => setSiteId(e.target.value)} required>
              <option value="">Select site…</option>
              {sites.map((s) => <option key={s.id} value={s.id}>{s.name} ({s.code})</option>)}
            </select>
            <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="Code (e.g. NVR-01)" required />
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Recorder name" required />
            <input value={host} onChange={(e) => setHost(e.target.value)} placeholder="Host / IP (e.g. 192.168.1.100)" required />
            <select value={protocolMode} onChange={(e) => setProtocolMode(e.target.value)}>
              <option value="ONVIF_PROFILE_G">ONVIF Profile G (Search/Replay)</option>
              <option value="RTSP_CHANNELS_ONLY">RTSP Channels Only (No Archive API)</option>
            </select>
            <div className="f03-inline">
              <input value={username} onChange={(e) => setUsername(e.target.value)} placeholder="Username (optional)" />
              <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Password (encrypted)" />
            </div>
            <button type="submit" className="button button-primary" disabled={busy || !siteId}>
              <HardDrive size={14} /> Register Recorder
            </button>
          </form>
        </section>
      ) : null}

      <section className="panel sc-panel">
        <div className="panel-heading">
          <div>
            <h2>Registered Recorders &amp; Channels</h2>
            <p>Assign physical recorder channels to cameras at the same site.</p>
          </div>
          <button type="button" className="icon-button" aria-label="Refresh recorders" onClick={() => void load()}>
            <RefreshCw size={14} />
          </button>
        </div>

        {recorders.length === 0 ? (
          <EmptyState icon={HardDrive} title="No recorders registered" description="Add an NVR or DVR above to manage channels and retrieve archived clips." />
        ) : (
          recorders.map((rec) => (
            <div key={rec.id} className="f03-recorder-card">
              <div className="f03-kv">
                <strong>{rec.code} · {rec.name}</strong>
                <span>{rec.site_name} · <code>{rec.host}</code> · {rec.protocol_mode}</span>
                <StatusBadge tone={connectionTone(rec.connection_state)}>{labelFor(connectionLabels, rec.connection_state)}</StatusBadge>
                {canManage ? (
                  <div className="f03-inline">
                    <button type="button" className="button button-secondary" disabled={busy} onClick={() => void api.testRecorder(rec.id).then(load).catch((e) => setError(errMsg(e, 'Recorder test failed.')))}>Test Connection</button>
                    <button type="button" className="button button-secondary" disabled={busy} onClick={() => void api.discoverRecorderChannels(rec.id).then(load).catch((e) => setError(errMsg(e, 'Channel discovery failed.')))}>Discover Channels</button>
                  </div>
                ) : null}
              </div>

              {rec.channels.length > 0 ? (
                <div className="table-wrap">
                  <table className="sc-table">
                    <thead><tr><th>#</th><th>Channel</th><th>Recording</th><th>Mapped Camera</th></tr></thead>
                    <tbody>
                      {rec.channels.map((ch) => (
                        <tr key={ch.id}>
                          <td>{ch.channel_number}</td>
                          <td>{ch.name} (<code>{ch.channel_id}</code>)</td>
                          <td><StatusBadge tone={ch.recording_support === 'SUPPORTED' ? 'good' : 'neutral'}>{ch.recording_support}</StatusBadge></td>
                          <td>
                            {canManage ? (
                              <select
                                value={ch.camera_inventory_id ?? ''}
                                onChange={(e) =>
                                  void api
                                    .mapRecorderChannel(rec.id, ch.id, e.target.value || null)
                                    .then(load)
                                    .catch((err) => setError(errMsg(err, 'Channel mapping failed.')))
                                }
                              >
                                <option value="">Unmapped</option>
                                {cameras
                                  .filter((c) => c.site_id === rec.site_id)
                                  .map((c) => (
                                    <option key={c.id} value={c.id}>{c.code} · {c.name}</option>
                                  ))}
                              </select>
                            ) : (
                              ch.camera_inventory_code ?? 'Unmapped'
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="f03-muted">No channels enumerated yet.</p>
              )}
            </div>
          ))
        )}
      </section>

      {recorders.length > 0 ? (
        <section className="panel sc-panel">
          <div className="panel-heading">
            <div>
              <h2>Retrieve Archived Recording Segment</h2>
              <p>Downloaded clips are automatically verified and saved into Evidence.</p>
            </div>
          </div>
          {canManage ? (
            <form className="f03-grid-2" onSubmit={handleRetrieve}>
              <select value={activeRecId} onChange={(e) => { setActiveRecId(e.target.value); setActiveChanId(''); }}>
                {recorders.map((r) => <option key={r.id} value={r.id}>{r.code} · {r.name}</option>)}
              </select>
              <select value={activeChanId} onChange={(e) => setActiveChanId(e.target.value)}>
                <option value="">Default channel / token</option>
                {(recorders.find((r) => r.id === activeRecId)?.channels ?? []).map((ch) => (
                  <option key={ch.id} value={ch.id}>#{ch.channel_number} {ch.name}</option>
                ))}
              </select>
              <input type="datetime-local" value={startIso} onChange={(e) => setStartIso(e.target.value)} required />
              <input type="datetime-local" value={endIso} onChange={(e) => setEndIso(e.target.value)} required />
              <input value={tzName} onChange={(e) => setTzName(e.target.value)} placeholder="Timezone (e.g. UTC or Africa/Nairobi)" />
              <button type="submit" className="button button-primary" disabled={busy}>
                <Download size={14} /> Retrieve Segment
              </button>
            </form>
          ) : null}

          {tasks.length > 0 ? (
            <div className="table-wrap" style={{ marginTop: 12 }}>
              <table className="sc-table">
                <thead><tr><th>State</th><th>Window (UTC)</th><th>Saved Clip</th><th>Checksum</th><th /></tr></thead>
                <tbody>
                  {tasks.map((t) => (
                    <tr key={t.id}>
                      <td><StatusBadge tone={t.state === 'completed' ? 'good' : t.state === 'failed' ? 'bad' : 'warn'}>{t.state} ({Math.round(t.progress)}%)</StatusBadge></td>
                      <td>{new Date(t.start_time_utc).toLocaleString()} → {new Date(t.end_time_utc).toLocaleString()}</td>
                      <td><code>{t.logical_uri ?? (t.error_code ?? '—')}</code></td>
                      <td><code>{t.sha256 ? `${t.sha256.slice(0, 12)}…` : '—'}</code></td>
                      <td>
                        {canManage && (t.state === 'queued' || t.state === 'downloading') ? (
                          <button type="button" className="button button-secondary" onClick={() => void api.cancelRetrievalTask(t.id).then(load)}>Cancel</button>
                        ) : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
