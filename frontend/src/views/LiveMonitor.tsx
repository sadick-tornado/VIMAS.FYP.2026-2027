import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';

import {
  Activity,
  AlertCircle,
  Camera,
  Check,
  CircleStop,
  Clock3,
  Cloud,
  Cpu,
  Eye,
  Flame,
  Layers,
  Radio,
  RefreshCw,
  ShieldCheck,
  Signal,
  Video,
  Wifi,
  WifiOff,
} from 'lucide-react';

import {
  api,
  asList,
  getAccessToken,
  socketUrl,
  type Camera as CameraType,
  type Model,
  type MonitoringStatus,
} from '../services/api';

import {
  EmptyState,
  Notice,
  PageTitle,
  StatusBadge,
} from '../components/ui';

/* -------------------------------------------------------------------------- */
/* Types                                                                      */
/* -------------------------------------------------------------------------- */

type SocketStatus =
  | 'disconnected'
  | 'connecting'
  | 'connected'
  | 'error';

interface Detection {
  class_id?: number;
  class_name?: string;
  confidence?: number;
  source_model?: string;
  bbox?: {
    x1?: number;
    y1?: number;
    x2?: number;
    y2?: number;
  };
  tracking_id?: string | number;
}

interface DetectionFrame {
  camera_id: string;
  camera_name?: string;
  detections: Detection[];
  frame_width?: number;
  frame_height?: number;
  timestamp?: string;
}

interface SocketMessage {
  type?: string;
  [key: string]: unknown;
}

interface ActiveCamera {
  id: string;
  name?: string;
  status?: string;
  last_error?: string | null;
}

/* -------------------------------------------------------------------------- */
/* Helpers                                                                    */
/* -------------------------------------------------------------------------- */

function toCameraId(value: unknown): string | null {
  if (
    typeof value === 'string' ||
    typeof value === 'number'
  ) {
    return String(value);
  }

  if (
    value &&
    typeof value === 'object' &&
    'id' in value
  ) {
    const id = (value as { id?: unknown }).id;

    if (
      typeof id === 'string' ||
      typeof id === 'number'
    ) {
      return String(id);
    }
  }

  return null;
}

function readActiveCameras(
  value: unknown,
): ActiveCamera[] {
  if (!Array.isArray(value)) {
    return [];
  }

  return value.flatMap(item => {
    if (!item || typeof item !== 'object') {
      return [];
    }

    const record = item as Record<string, unknown>;

    const id = toCameraId(record.id);

    if (!id) {
      return [];
    }

    return [
      {
        id,
        name:
          typeof record.name === 'string'
            ? record.name
            : undefined,
        status:
          typeof record.status === 'string'
            ? record.status
            : undefined,
        last_error:
          typeof record.last_error === 'string'
            ? record.last_error
            : null,
      },
    ];
  });
}

function formatTime(value?: string): string {
  if (!value) {
    return 'Time unavailable';
  }

  const date = new Date(value);

  if (Number.isNaN(date.getTime())) {
    return value;
  }

  return date.toLocaleTimeString();
}

function confidenceLabel(value?: number): string {
  if (
    typeof value !== 'number' ||
    !Number.isFinite(value)
  ) {
    return '—';
  }

  return `${(value * 100).toFixed(1)}%`;
}

function isRecord(
  value: unknown,
): value is Record<string, unknown> {
  return (
    typeof value === 'object' &&
    value !== null &&
    !Array.isArray(value)
  );
}

function getSocketTone(
  status: SocketStatus,
): 'neutral' | 'good' | 'warn' | 'bad' {
  if (status === 'connected') return 'good';
  if (status === 'connecting') return 'warn';
  if (status === 'error') return 'bad';

  return 'neutral';
}

function getCameraTone(
  status?: string,
): 'neutral' | 'good' | 'warn' | 'bad' {
  const normalized = String(status || '').toLowerCase();

  if (['online', 'running', 'connected'].includes(normalized)) {
    return 'good';
  }

  if (['connecting', 'starting'].includes(normalized)) {
    return 'warn';
  }

  if (['offline', 'error', 'failed'].includes(normalized)) {
    return 'bad';
  }

  return 'neutral';
}

/* -------------------------------------------------------------------------- */
/* Component                                                                  */
/* -------------------------------------------------------------------------- */

export default function LiveMonitor() {
  const [cameras, setCameras] = useState<CameraType[]>([]);
  const [models, setModels] = useState<Model[]>([]);
  const [selectedModelIds, setSelectedModelIds] = useState<string[]>([]);
  const [switchingModels, setSwitchingModels] = useState(false);

  const [monitoring, setMonitoring] =
    useState<MonitoringStatus>({
      running: false,
      active_cameras: [],
    });

  const [selectedCameraId, setSelectedCameraId] =
    useState('');

  const [socketStatus, setSocketStatus] =
    useState<SocketStatus>('disconnected');

  const [detectionsByCamera, setDetectionsByCamera] =
    useState<Record<string, DetectionFrame>>({});

  const [messages, setMessages] = useState<string[]>([]);

  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);

  const [error, setError] = useState('');
  const [streamError, setStreamError] = useState('');

  const [streamNonce, setStreamNonce] = useState(0);
  const [streamLoaded, setStreamLoaded] = useState(false);

  const socketRef = useRef<WebSocket | null>(null);
  const mountedRef = useRef(true);

  /* ------------------------------------------------------------------------ */
  /* Derived state                                                            */
  /* ------------------------------------------------------------------------ */

  const activeCameras = useMemo(
    () => readActiveCameras(monitoring.active_cameras),
    [monitoring.active_cameras],
  );

  const activeCameraIds = useMemo(
    () => activeCameras.map(camera => camera.id),
    [activeCameras],
  );

  const enabledCameras = useMemo(
    () => cameras.filter(camera => camera.enabled !== false),
    [cameras],
  );

  const streamCameraId = useMemo(() => {
    if (
      selectedCameraId &&
      activeCameraIds.includes(selectedCameraId)
    ) {
      return selectedCameraId;
    }

    return activeCameraIds[0] || '';
  }, [activeCameraIds, selectedCameraId]);

  const streamCamera = useMemo(
    () =>
      cameras.find(
        camera => String(camera.id) === streamCameraId,
      ) ?? null,
    [cameras, streamCameraId],
  );

  const activeCameraState = useMemo(
    () =>
      activeCameras.find(
        camera => camera.id === streamCameraId,
      ) ?? null,
    [activeCameras, streamCameraId],
  );

  const currentFrame = streamCameraId
    ? detectionsByCamera[streamCameraId]
    : undefined;

  const currentDetections =
    currentFrame?.detections ?? [];

  const monitoringRunning =
    monitoring.running === true;

  const detectionCount = currentDetections.length;

  const latestDetectionTime = currentFrame?.timestamp
    ? formatTime(currentFrame.timestamp)
    : 'Waiting for first detection update';

  /* ------------------------------------------------------------------------ */
  /* Load cameras and monitoring state                                        */
  /* ------------------------------------------------------------------------ */

  const readyModels = useMemo(
    () =>
      models.filter(
        (m) => m.available !== false && m.runtime_ready !== false,
      ),
    [models],
  );

  const allReadySelected = useMemo(
    () =>
      readyModels.length > 0 &&
      readyModels.every((m) => selectedModelIds.includes(String(m.id))),
    [readyModels, selectedModelIds],
  );

  const refreshStatus = useCallback(async () => {
    const status = await api.monitoringStatus();

    if (mountedRef.current) {
      setMonitoring(status);
      if (status.running && Array.isArray(status.selected_model_ids) && status.selected_model_ids.length > 0) {
        setSelectedModelIds(status.selected_model_ids.map(String));
      }
    }

    return status;
  }, []);

  const loadWorkspace = useCallback(async () => {
    setLoading(true);
    setError('');

    try {
      const [cameraResponse, statusResponse, modelsResponse] =
        await Promise.all([
          api.cameras(),
          api.monitoringStatus(),
          api.models().catch(() => [] as Model[]),
        ]);

      if (!mountedRef.current) return;

      const cameraList = asList<CameraType>(
        cameraResponse,
        'cameras',
      );
      const modelList = asList<Model>(modelsResponse, 'models');

      setCameras(cameraList);
      setModels(modelList);
      setMonitoring(statusResponse);

      setSelectedModelIds((current) => {
        if (
          statusResponse.running &&
          Array.isArray(statusResponse.selected_model_ids) &&
          statusResponse.selected_model_ids.length > 0
        ) {
          return statusResponse.selected_model_ids.map(String);
        }
        const validCurrent = current.filter((id) =>
          modelList.some((m) => String(m.id) === id),
        );
        if (validCurrent.length > 0) {
          return validCurrent;
        }
        const readyIds = modelList
          .filter((m) => m.available !== false && m.runtime_ready !== false)
          .map((m) => String(m.id));
        if (readyIds.length > 0) {
          return readyIds;
        }
        return modelList.slice(0, 1).map((m) => String(m.id));
      });

      setSelectedCameraId(current => {
        if (
          current &&
          cameraList.some(
            camera => String(camera.id) === current,
          )
        ) {
          return current;
        }

        const firstEnabled = cameraList.find(
          camera => camera.enabled !== false,
        );

        return firstEnabled
          ? String(firstEnabled.id)
          : '';
      });
    } catch (cause) {
      if (mountedRef.current) {
        setError(
          cause instanceof Error
            ? cause.message
            : 'Could not load the monitoring workspace.',
        );
      }
    } finally {
      if (mountedRef.current) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;

    void loadWorkspace();

    return () => {
      mountedRef.current = false;
    };
  }, [loadWorkspace]);

  /* ------------------------------------------------------------------------ */
  /* Keep service status current                                              */
  /* ------------------------------------------------------------------------ */

  useEffect(() => {
    const interval = window.setInterval(() => {
      void refreshStatus().catch(() => {
        // Preserve the last known state if a temporary request fails.
      });
    }, 5000);

    return () => {
      window.clearInterval(interval);
    };
  }, [refreshStatus]);

  /* ------------------------------------------------------------------------ */
  /* WebSocket connection                                                     */
  /* ------------------------------------------------------------------------ */

  useEffect(() => {
    if (!monitoringRunning) {
      setSocketStatus('disconnected');
      return;
    }

    let active = true;
    let reconnectTimer: number | undefined;
    let currentSocket: WebSocket | null = null;

    const connect = () => {
      if (!active) return;

      setSocketStatus('connecting');

      try {
        const ws = new WebSocket(socketUrl());

        currentSocket = ws;
        socketRef.current = ws;

        ws.onopen = () => {
          if (!active) return;

          setSocketStatus('connected');
          setError('');
        };

        ws.onmessage = (event: MessageEvent<string>) => {
          if (!active) return;

          const raw = String(event.data);

          setMessages(previous => [
            `${new Date().toISOString()} ${raw}`,
            ...previous,
          ].slice(0, 30));

          let payload: unknown;

          try {
            payload = JSON.parse(raw) as unknown;
          } catch {
            return;
          }

          if (!isRecord(payload)) {
            return;
          }

          const message = payload as SocketMessage;

          if (message.type !== 'detection.update') {
            return;
          }

          const cameraId = toCameraId(
            message.camera_id,
          );

          if (!cameraId) {
            return;
          }

          const detections = Array.isArray(
            message.detections,
          )
            ? message.detections.filter(
                isRecord,
              ) as Detection[]
            : [];

          const frame: DetectionFrame = {
            camera_id: cameraId,

            camera_name:
              typeof message.camera_name === 'string'
                ? message.camera_name
                : undefined,

            detections,

            frame_width:
              typeof message.frame_width === 'number'
                ? message.frame_width
                : undefined,

            frame_height:
              typeof message.frame_height === 'number'
                ? message.frame_height
                : undefined,

            timestamp:
              typeof message.timestamp === 'string'
                ? message.timestamp
                : new Date().toISOString(),
          };

          setDetectionsByCamera(previous => ({
            ...previous,
            [cameraId]: frame,
          }));
        };

        ws.onerror = () => {
          if (!active) return;

          setSocketStatus('error');
        };

        ws.onclose = () => {
          if (!active) return;

          setSocketStatus('disconnected');

          reconnectTimer = window.setTimeout(
            connect,
            3000,
          );
        };
      } catch {
        if (!active) return;

        setSocketStatus('error');

        reconnectTimer = window.setTimeout(
          connect,
          3000,
        );
      }
    };

    connect();

    return () => {
      active = false;

      if (reconnectTimer !== undefined) {
        window.clearTimeout(reconnectTimer);
      }

      currentSocket?.close();

      if (socketRef.current === currentSocket) {
        socketRef.current = null;
      }
    };
  }, [monitoringRunning]);

  /* ------------------------------------------------------------------------ */
  /* Construct authenticated MJPEG stream URL                                */
  /* ------------------------------------------------------------------------ */

  const streamUrl = useMemo(() => {
    if (!streamCameraId) {
      return '';
    }

    const token = getAccessToken();

    const query = new URLSearchParams();

    if (token) {
      query.set('token', token);
    }

    query.set('v', String(streamNonce));

    const queryString = query.toString();

    return (
      `/api/monitoring/stream/${encodeURIComponent(streamCameraId)}` +
      (queryString ? `?${queryString}` : '')
    );
  }, [streamCameraId, streamNonce]);

  useEffect(() => {
    setStreamLoaded(false);
    setStreamError('');
  }, [streamUrl]);

  /* ------------------------------------------------------------------------ */
  /* Start monitoring                                                         */
  /* ------------------------------------------------------------------------ */

  const applyLiveModelSelection = async (nextIds: string[]) => {
    if (nextIds.length === 0 || switchingModels) return;
    setSelectedModelIds(nextIds);
    if (!monitoringRunning) {
      return;
    }
    setSwitchingModels(true);
    setError('');
    try {
      const updated = await api.configureMonitoringModels(nextIds);
      setMonitoring(updated);
      const names = models
        .filter((m) => nextIds.includes(String(m.id)))
        .map((m) => m.name || String(m.id))
        .join(' + ');
      setNoticeMessage(`Active live detection updated: ${names || 'selected models'}.`);
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : 'Could not update active live detection models.',
      );
      await refreshStatus().catch(() => undefined);
    } finally {
      setSwitchingModels(false);
    }
  };

  const toggleLiveModelCard = (modelId: string) => {
    const exists = selectedModelIds.includes(modelId);
    if (exists && selectedModelIds.length <= 1) {
      setNoticeMessage('Keep at least one detection model selected.');
      return;
    }
    const next = exists
      ? selectedModelIds.filter((id) => id !== modelId)
      : [...selectedModelIds, modelId];
    void applyLiveModelSelection(next);
  };

  const startMonitoring = async () => {
    if (busy) return;

    setBusy(true);
    setError('');

    try {
      const cameraIds = selectedCameraId
        ? [selectedCameraId]
        : undefined;

      const modelIdsToRun =
        selectedModelIds.length > 0 ? selectedModelIds : undefined;

      const response = await api.startMonitoring(
        cameraIds,
        modelIdsToRun,
      );

      setMonitoring(response as MonitoringStatus);

      // Re-read the service status because it is the canonical state.
      await refreshStatus();

      setNoticeMessage(
        'Monitoring start request accepted. Selected models are running on the camera pipeline.',
      );
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : 'Monitoring could not be started.',
      );
    } finally {
      setBusy(false);
    }
  };

  /* ------------------------------------------------------------------------ */
  /* Stop monitoring                                                          */
  /* ------------------------------------------------------------------------ */

  const stopMonitoring = async () => {
    if (busy) return;

    setBusy(true);
    setError('');

    try {
      const response = await api.stopMonitoring();

      setMonitoring(response as MonitoringStatus);

      await refreshStatus();

      setDetectionsByCamera({});
      setMessages([]);
      setStreamLoaded(false);

      setNoticeMessage(
        'Monitoring stop request completed.',
      );
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : 'Monitoring could not be stopped.',
      );
    } finally {
      setBusy(false);
    }
  };

  /* ------------------------------------------------------------------------ */
  /* Notifications                                                            */
  /* ------------------------------------------------------------------------ */

  const [noticeMessage, setNoticeMessage] =
    useState('');

  useEffect(() => {
    if (!noticeMessage) return;

    const timeout = window.setTimeout(
      () => setNoticeMessage(''),
      5000,
    );

    return () => {
      window.clearTimeout(timeout);
    };
  }, [noticeMessage]);

  /* ------------------------------------------------------------------------ */
  /* Stream refresh                                                           */
  /* ------------------------------------------------------------------------ */

  const refreshStream = () => {
    setStreamLoaded(false);
    setStreamError('');
    setStreamNonce(value => value + 1);
  };

  /* ------------------------------------------------------------------------ */
  /* Render                                                                   */
  /* ------------------------------------------------------------------------ */

  return (
    <div className="view live-workspace">
      <PageTitle
        eyebrow="REAL-TIME MONITORING"
        title="Live monitor"
        subtitle="Inspect camera streams and real YOLO detection telemetry from the active monitoring service."
        actions={
          monitoringRunning ? (
            <button
              className="button button-danger"
              onClick={() => void stopMonitoring()}
              disabled={busy}
            >
              <CircleStop size={16} />
              {busy ? 'Stopping…' : 'Stop monitoring'}
            </button>
          ) : (
            <button
              className="button button-primary"
              onClick={() => void startMonitoring()}
              disabled={
                busy ||
                loading ||
                enabledCameras.length === 0
              }
            >
              <Radio size={16} />
              {busy ? 'Starting…' : 'Start monitoring'}
            </button>
          )
        }
      />

      {error && (
        <Notice kind="error">
          {error}
        </Notice>
      )}

      {noticeMessage && (
        <Notice kind="success">
          {noticeMessage}
        </Notice>
      )}

      {/* -------------------------------------------------------------- */}
      {/* Monitoring summary                                             */}
      {/* -------------------------------------------------------------- */}

      <div className="live-summary-grid">
        <article className="panel live-summary-card">
          <div className="live-summary-icon live-icon-purple">
            <Radio size={18} />
          </div>

          <div>
            <span>Monitoring service</span>
            <b>
              {monitoringRunning ? 'Running' : 'Stopped'}
            </b>
            <small>
              {monitoringRunning
                ? monitoring.model_ready && monitoring.fire_smoke_model_ready
                  ? 'Simultaneous General + Fire & Smoke active'
                  : monitoring.fire_smoke_model_ready
                    ? 'Fire & Smoke active'
                    : monitoring.model_ready
                      ? 'General active · Fire & Smoke inactive'
                      : 'No model loaded'
                : `${selectedModelIds.length} model(s) selected for next start`}
            </small>
          </div>

          <span
            className={`live-summary-indicator ${
              monitoringRunning ? 'is-active' : ''
            }`}
          />
        </article>

        <article className="panel live-summary-card">
          <div className="live-summary-icon live-icon-blue">
            <Camera size={18} />
          </div>

          <div>
            <span>Active cameras</span>
            <b>{activeCameras.length}</b>
            <small>
              {cameras.length} configured camera
              {cameras.length === 1 ? '' : 's'}
            </small>
          </div>
        </article>

        <article className="panel live-summary-card">
          <div className="live-summary-icon live-icon-green">
            <Activity size={18} />
          </div>

          <div>
            <span>Current detections</span>
            <b>{detectionCount}</b>
            <small>
              {streamCamera
                ? `On ${streamCamera.name || 'selected camera'}`
                : 'Select an active camera'}
            </small>
          </div>
        </article>

        <article className="panel live-summary-card">
          <div className="live-summary-icon live-icon-amber">
            <Signal size={18} />
          </div>

          <div>
            <span>Telemetry connection</span>
            <b className="live-summary-status">
              {socketStatus === 'connected'
                ? 'Connected'
                : socketStatus === 'connecting'
                  ? 'Connecting'
                  : socketStatus === 'error'
                    ? 'Error'
                    : 'Offline'}
            </b>
            <small>
              WebSocket detection updates
            </small>
          </div>
        </article>
      </div>

      {/* -------------------------------------------------------------- */}
      {/* Real-time Multi-Model & Select-All Selector                    */}
      {/* -------------------------------------------------------------- */}

      {models.length > 0 && (
        <section className="panel va-live-models-panel">
          <div className="va-multimodel-bar">
            <div className="va-multimodel-title">
              <Cpu size={16} />
              <div>
                <b>Real-time detection models ({selectedModelIds.length} selected)</b>
                <small>
                  Run General YOLO (people, vehicles &amp; objects) and Fire/Smoke ONNX simultaneously on live camera feeds, or select an individual model.
                </small>
              </div>
            </div>

            <div className="va-multimodel-presets">
              <button
                type="button"
                className={`button va-btn-xs ${allReadySelected ? 'button-primary' : 'button-secondary'}`}
                disabled={switchingModels || readyModels.length === 0}
                onClick={() =>
                  void applyLiveModelSelection(readyModels.map((m) => String(m.id)))
                }
              >
                <Check size={12} />
                Select All Models (People/Objects + Fire &amp; Smoke)
              </button>

              {readyModels.some((m) => m.role !== 'fire_smoke') && (
                <button
                  type="button"
                  className={`button va-btn-xs ${
                    selectedModelIds.length === 1 &&
                    models.find((m) => String(m.id) === selectedModelIds[0])?.role !== 'fire_smoke'
                      ? 'button-primary'
                      : 'button-secondary'
                  }`}
                  disabled={switchingModels}
                  onClick={() => {
                    const gen = readyModels.filter((m) => m.role !== 'fire_smoke');
                    if (gen.length > 0) {
                      void applyLiveModelSelection([String(gen[0].id)]);
                    }
                  }}
                >
                  <Layers size={12} />
                  General Only
                </button>
              )}

              {readyModels.some((m) => m.role === 'fire_smoke') && (
                <button
                  type="button"
                  className={`button va-btn-xs ${
                    selectedModelIds.length === 1 &&
                    models.find((m) => String(m.id) === selectedModelIds[0])?.role === 'fire_smoke'
                      ? 'button-primary'
                      : 'button-secondary'
                  }`}
                  disabled={switchingModels}
                  onClick={() => {
                    const fs = readyModels.filter((m) => m.role === 'fire_smoke');
                    if (fs.length > 0) {
                      void applyLiveModelSelection([String(fs[0].id)]);
                    }
                  }}
                >
                  <Flame size={12} />
                  Fire &amp; Smoke Only
                </button>
              )}
            </div>
          </div>

          <div className="va-model-cards">
            {models.map((m) => {
              const idStr = String(m.id);
              const isSelected = selectedModelIds.includes(idStr);
              const isFireSmoke = m.role === 'fire_smoke';
              const ready = m.available !== false && m.runtime_ready !== false;
              const isLiveLoaded = monitoringRunning
                ? isFireSmoke
                  ? monitoring.fire_smoke_model_ready === true
                  : monitoring.model_ready === true
                : false;
              const classesArr = Array.isArray(m.class_names)
                ? m.class_names
                : m.class_names && typeof m.class_names === 'object'
                  ? Object.values(m.class_names)
                  : [];
              const classesText =
                classesArr.length <= 4 && classesArr.length > 0
                  ? classesArr.join(', ')
                  : `${classesArr.length || 80} COCO classes (person, car, …)`;

              return (
                <button
                  type="button"
                  key={idStr}
                  disabled={!ready || switchingModels}
                  className={`va-model-card ${isSelected ? 'is-selected' : ''} ${
                    isFireSmoke ? 'is-fire-smoke' : 'is-general'
                  }`}
                  onClick={() => toggleLiveModelCard(idStr)}
                >
                  <div className="va-model-card-head">
                    <span className="va-model-role-tag">
                      <span className={`va-model-check ${isSelected ? 'is-checked' : ''}`}>
                        {isSelected ? <Check size={11} /> : null}
                      </span>
                      {isFireSmoke ? <Flame size={13} /> : <Layers size={13} />}
                      {isFireSmoke ? 'Fire & Smoke Detector' : 'General Object Detector'}
                    </span>
                    <StatusBadge tone={isLiveLoaded ? 'good' : ready ? 'blue' : 'warn'}>
                      {isLiveLoaded
                        ? 'Running Live'
                        : isSelected
                          ? 'Selected'
                          : ready
                            ? 'Ready'
                            : 'Runtime Missing'}
                    </StatusBadge>
                  </div>
                  <b className="va-model-name">{m.name || `Model ${idStr}`}</b>
                  <div className="va-model-meta">
                    <span>Detects: {classesText}</span>
                  </div>
                </button>
              );
            })}
          </div>
        </section>
      )}

      {/* -------------------------------------------------------------- */}
      {/* Main stream workspace                                          */}
      {/* -------------------------------------------------------------- */}

      <div className="live-main-grid">
        <section className="panel live-video-panel">
          <div className="panel-heading live-video-heading">
            <div>
              <h2>Camera preview</h2>
              <p>
                Backend-annotated frames with YOLO bounding boxes.
              </p>
            </div>

            <div className="live-video-heading-actions">
              <StatusBadge
                tone={
                  monitoringRunning &&
                  streamCameraId
                    ? 'good'
                    : 'neutral'
                }
              >
                {monitoringRunning
                  ? 'Monitoring active'
                  : 'Not streaming'}
              </StatusBadge>

              <button
                className="icon-button"
                aria-label="Refresh video stream"
                onClick={refreshStream}
                disabled={!monitoringRunning || !streamCameraId}
              >
                <RefreshCw size={15} />
              </button>
            </div>
          </div>

          <div className="live-camera-toolbar">
            <label htmlFor="live-camera-select">
              <Camera size={15} />
              Camera source
            </label>

            <select
              id="live-camera-select"
              value={selectedCameraId}
              onChange={event => {
                setSelectedCameraId(event.target.value);
              }}
              disabled={loading || cameras.length === 0}
            >
              <option value="">
                Select a camera
              </option>

              {cameras.map(camera => (
                <option
                  key={String(camera.id)}
                  value={String(camera.id)}
                  disabled={camera.enabled === false}
                >
                  {camera.name || `Camera ${camera.id}`}
                  {camera.enabled === false
                    ? ' · Disabled'
                    : ''}
                </option>
              ))}
            </select>
          </div>

          <div className="live-video-frame">
            {monitoringRunning && streamCameraId ? (
              <>
                <img
                  className={`live-video-image ${
                    streamLoaded ? 'is-loaded' : ''
                  }`}
                  src={streamUrl}
                  alt={
                    streamCamera
                      ? `Live annotated feed from ${streamCamera.name || 'selected camera'}`
                      : 'Live annotated camera feed'
                  }
                  onLoad={() => {
                    setStreamLoaded(true);
                    setStreamError('');
                  }}
                  onError={() => {
                    setStreamLoaded(false);
                    setStreamError(
                      'The video stream could not be loaded. Check camera availability, backend streaming and authentication.',
                    );
                  }}
                />

                {!streamLoaded && (
                  <div className="live-video-overlay">
                    <div className="live-video-overlay-icon">
                      {streamError ? (
                        <AlertCircle size={23} />
                      ) : (
                        <LoaderCircleIcon />
                      )}
                    </div>

                    <b>
                      {streamError
                        ? 'Video feed unavailable'
                        : 'Waiting for camera frames'}
                    </b>

                    <span>
                      {streamError ||
                        'The camera worker must publish a frame before the preview appears.'}
                    </span>

                    {streamError && (
                      <button
                        className="button button-secondary"
                        onClick={refreshStream}
                      >
                        <RefreshCw size={14} />
                        Retry stream
                      </button>
                    )}
                  </div>
                )}

                <div className="live-video-status">
                  <span className="live-video-status-dot" />
                  LIVE
                </div>

                {streamCamera && (
                  <div className="live-video-camera-name">
                    <Camera size={13} />
                    {streamCamera.name || `Camera ${streamCamera.id}`}
                  </div>
                )}
              </>
            ) : (
              <div className="live-video-empty">
                <div className="live-video-empty-icon">
                  <Video size={27} />
                </div>

                <h3>
                  {loading
                    ? 'Loading cameras'
                    : cameras.length === 0
                      ? 'No cameras configured'
                      : !monitoringRunning
                        ? 'Monitoring is not active'
                        : 'No active camera selected'}
                </h3>

                <p>
                  {loading
                    ? 'Retrieving camera configuration and monitoring status.'
                    : cameras.length === 0
                      ? 'Add and enable a camera in Camera Manager before starting live monitoring.'
                      : !monitoringRunning
                        ? 'Choose an enabled camera, then start monitoring to receive an annotated video stream.'
                        : 'Select an active camera to view its feed.'}
                </p>

                {monitoringRunning &&
                  activeCameraIds.length === 0 && (
                    <StatusBadge tone="warn">
                      No active camera pipeline
                    </StatusBadge>
                  )}
              </div>
            )}
          </div>

          <div className="live-video-meta">
            <div>
              <span>Selected feed</span>
              <b>
                {streamCamera?.name ||
                  (streamCameraId
                    ? `Camera ${streamCameraId}`
                    : 'No camera')}
              </b>
            </div>

            <div>
              <span>Camera pipeline</span>
              <StatusBadge
                tone={getCameraTone(activeCameraState?.status)}
              >
                {activeCameraState?.status || 'Inactive'}
              </StatusBadge>
            </div>

            <div>
              <span>Last telemetry update</span>
              <b>{latestDetectionTime}</b>
            </div>
          </div>

          {activeCameraState?.last_error && (
            <div className="live-camera-error">
              <AlertCircle size={15} />
              <span>{activeCameraState.last_error}</span>
            </div>
          )}
        </section>

        {/* ------------------------------------------------------------ */}
        {/* Detection panel                                              */}
        {/* ------------------------------------------------------------ */}

        <section className="panel live-detection-panel">
          <div className="panel-heading">
            <div>
              <h2>Detection intelligence</h2>
              <p>
                Latest detections received from YOLO inference.
              </p>
            </div>

            <div className="live-detection-total">
              <Eye size={15} />
              {detectionCount}
            </div>
          </div>

          <div className="live-detection-context">
            <div>
              <span>Camera</span>
              <b>
                {streamCamera?.name ||
                  'No camera selected'}
              </b>
            </div>

            <div>
              <span>Frame dimensions</span>
              <b>
                {currentFrame?.frame_width &&
                currentFrame?.frame_height
                  ? `${currentFrame.frame_width} × ${currentFrame.frame_height}`
                  : 'Not reported'}
              </b>
            </div>
          </div>

          {currentDetections.length > 0 ? (
            <div className="live-detection-list">
              {currentDetections.map(
                (detection, index) => {
                  const normalizedClass = String(detection.class_name || '').trim().toLowerCase();
                  const isFireSmoke = detection.source_model === 'fire_smoke';
                  const isFire = isFireSmoke && normalizedClass === 'fire';
                  const isSmoke = isFireSmoke && normalizedClass === 'smoke';
                  const rowToneClass = isFire
                    ? 'is-hazard-fire'
                    : isSmoke
                      ? 'is-hazard-smoke'
                      : '';
                  const sourceLabel = isFireSmoke
                    ? 'Fire & Smoke model'
                    : detection.source_model === 'general'
                      ? 'General model'
                      : detection.source_model || 'General model';

                  return (
                    <div
                      className={`live-detection-row ${rowToneClass}`}
                      key={`${detection.source_model ?? 'general'}-${detection.tracking_id ?? detection.class_id ?? detection.class_name ?? 'object'}-${index}`}
                    >
                      <div className="live-detection-symbol">
                        {isFire ? (
                          <Flame size={16} />
                        ) : isSmoke ? (
                          <Cloud size={16} />
                        ) : (
                          <Eye size={16} />
                        )}
                      </div>

                      <div className="live-detection-copy">
                        <b>
                          {isFire
                            ? 'FIRE'
                            : isSmoke
                              ? 'SMOKE'
                              : detection.class_name ||
                                `Class ${detection.class_id ?? 'unknown'}`}
                        </b>

                        <span>
                          {sourceLabel}
                          {detection.tracking_id !== undefined
                            ? ` · Track ${detection.tracking_id}`
                            : ''}
                        </span>
                      </div>

                      <div className="live-detection-confidence">
                        <b>
                          {confidenceLabel(
                            detection.confidence,
                          )}
                        </b>
                        <span>Confidence</span>
                      </div>
                    </div>
                  );
                },
              )}
            </div>
          ) : (
            <EmptyState
              icon={Eye}
              title={
                monitoringRunning
                  ? 'Waiting for detections'
                  : 'No active detections'
              }
              description={
                monitoringRunning
                  ? 'Detection information will appear when the backend publishes a detection update for this camera.'
                  : 'Start monitoring to receive actual YOLO detection updates.'
              }
            />
          )}

          <div className="live-detection-footnote">
            <ShieldCheck size={14} />
            <span>
              Detection labels and confidence scores are
              received from the backend. No client-side
              detections are simulated.
            </span>
          </div>
        </section>
      </div>

      {/* -------------------------------------------------------------- */}
      {/* Active camera and telemetry panels                             */}
      {/* -------------------------------------------------------------- */}

      <div className="live-secondary-grid">
        <section className="panel live-camera-list-panel">
          <div className="panel-heading">
            <div>
              <h2>Camera pipelines</h2>
              <p>
                Status reported by the monitoring manager.
              </p>
            </div>

            <button
              className="icon-button"
              aria-label="Refresh monitoring status"
              onClick={() => {
                void refreshStatus().catch(cause => {
                  setError(
                    cause instanceof Error
                      ? cause.message
                      : 'Could not refresh monitoring status.',
                  );
                });
              }}
            >
              <RefreshCw size={15} />
            </button>
          </div>

          {activeCameras.length > 0 ? (
            <div className="live-camera-list">
              {activeCameras.map(camera => (
                <button
                  type="button"
                  className={`live-camera-row ${
                    streamCameraId === camera.id
                      ? 'selected'
                      : ''
                  }`}
                  key={camera.id}
                  onClick={() => {
                    setSelectedCameraId(camera.id);
                  }}
                >
                  <span className="live-camera-row-icon">
                    <Camera size={16} />
                  </span>

                  <span className="live-camera-row-copy">
                    <b>
                      {camera.name ||
                        `Camera ${camera.id}`}
                    </b>
                    <small>
                      {camera.id}
                    </small>
                  </span>

                  <StatusBadge
                    tone={getCameraTone(camera.status)}
                  >
                    {camera.status || 'Unknown'}
                  </StatusBadge>
                </button>
              ))}
            </div>
          ) : (
            <EmptyState
              icon={Camera}
              title="No active pipelines"
              description="The monitoring service has not reported an active camera pipeline."
            />
          )}
        </section>

        <section className="panel live-telemetry-panel">
          <div className="panel-heading">
            <div>
              <h2>Connection telemetry</h2>
              <p>
                WebSocket messages received by this browser.
              </p>
            </div>

            <StatusBadge tone={getSocketTone(socketStatus)}>
              {socketStatus}
            </StatusBadge>
          </div>

          <div className="live-telemetry-state">
            {socketStatus === 'connected' ? (
              <Wifi size={17} />
            ) : (
              <WifiOff size={17} />
            )}

            <div>
              <b>
                {socketStatus === 'connected'
                  ? 'Live telemetry connected'
                  : socketStatus === 'connecting'
                    ? 'Connecting to telemetry'
                    : socketStatus === 'error'
                      ? 'Telemetry connection error'
                      : 'Telemetry disconnected'}
              </b>

              <span>
                {messages.length} message
                {messages.length === 1 ? '' : 's'} received
              </span>
            </div>
          </div>

          {messages.length > 0 ? (
            <div className="live-message-list">
              {messages.slice(0, 8).map(
                (message, index) => (
                  <div
                    className="live-message-row"
                    key={`${index}-${message.slice(0, 24)}`}
                  >
                    <span className="live-message-dot" />
                    <code>{message}</code>
                  </div>
                ),
              )}
            </div>
          ) : (
            <div className="live-telemetry-empty">
              <Clock3 size={16} />
              Waiting for backend messages.
            </div>
          )}
        </section>
      </div>

      <div className="live-footer-note">
        <ShieldCheck size={14} />
        <span>
          Live inference and annotated frames are generated by the
          backend monitoring pipeline. Leaving this page does not
          stop the monitoring service.
        </span>
      </div>
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/* Small local loading icon                                                   */
/* -------------------------------------------------------------------------- */

function LoaderCircleIcon() {
  return (
    <RefreshCw
      size={23}
      className="spin"
    />
  );
}