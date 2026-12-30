import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
} from 'react';
import { createPortal } from 'react-dom';

import {
  Activity,
  AlertCircle,
  Camera,
  Check,
  CircleStop,
  Clock3,
  Cloud,
  Cpu,
  Download,
  Eye,
  FileJson,
  Film,
  Flame,
  Layers,
  LayoutGrid,
  Maximize2,
  MessageSquareText,
  Minus,
  Move,
  Pause,
  Play,
  Plus,
  Radio,
  RefreshCw,
  ShieldCheck,
  Signal,
  Video,
  Wifi,
  WifiOff,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';

import {
  api,
  asList,
  socketUrl,
  type Camera as CameraType,
  type Model,
  type MonitoringStatus,
  type User,
} from '../services/api';

import {
  EmptyState,
  Notice,
  SecondaryHeader,
  StatusBadge,
  type PageKey,
  type SubTab,
} from '../components/ui';
import { useUiMode } from '../components/Disclosure';
import { AiProvenanceBanner } from '../components/AiProvenanceBanner';
import { playAudioCue } from '../services/audioFeedback';
import { ContextualVideoOverlay } from '../components/ContextualVideoOverlay';
import {
  loadContextualOverlayEnabled,
  persistContextualOverlayEnabled,
} from '../services/contextualOverlay';
import {
  buildLiveSessionExportPayload,
  createLiveCameraContextState,
  ingestLiveAlertEvent,
  ingestLiveDetectionFrame,
  maskLivePlateForViewer,
  toLiveContextualFeedResponse,
  type LiveCameraContextState,
  type LiveDetectionInput,
} from '../services/liveContextualFeed';

/* -------------------------------------------------------------------------- */
/* Types                                                                      */
/* -------------------------------------------------------------------------- */

type SocketStatus =
  | 'disconnected'
  | 'connecting'
  | 'connected'
  | 'error';

interface Detection extends LiveDetectionInput {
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
  plate_text?: string | null;
  plate_confidence?: number | null;
  vehicle_color?: string | null;
  vehicle_type?: string | null;
}

type LiveViewMode = 'analyzed' | 'original' | 'dual';

function describeLiveAspect(width: number, height: number): string {
  if (width <= 0 || height <= 0) return 'Detecting…';
  const gcd = (a: number, b: number): number => (b === 0 ? a : gcd(b, a % b));
  const g = gcd(Math.round(width), Math.round(height));
  const rw = Math.round(width / g);
  const rh = Math.round(height / g);
  const ratioStr = rw <= 32 && rh <= 32 ? `${rw}:${rh}` : (width / height).toFixed(2);
  const orient = height > width ? 'Portrait' : width > height ? 'Landscape' : 'Square';
  return `${width}×${height} px (${ratioStr} ${orient})`;
}

function computeLiveScaledSize(
  stageW: number,
  stageH: number,
  nativeW: number,
  nativeH: number,
  mode: 'fit' | 'native',
  zoomFactor: number,
): { width: number; height: number; pctOfNative: number } {
  const ow = nativeW > 0 ? nativeW : 640;
  const oh = nativeH > 0 ? nativeH : 360;
  const aw = Math.max(140, stageW - 16);
  const ah = Math.max(140, stageH - 16);
  if (mode === 'native') {
    const w = Math.max(64, Math.round(ow * zoomFactor));
    const h = Math.max(64, Math.round(oh * zoomFactor));
    return { width: w, height: h, pctOfNative: Math.round((w / ow) * 100) };
  }
  const scale = Math.min(aw / ow, ah / oh);
  const w = Math.max(64, Math.round(ow * scale * zoomFactor));
  const h = Math.max(64, Math.round(oh * scale * zoomFactor));
  return { width: w, height: h, pctOfNative: Math.round((w / ow) * 100) };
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

  if (['connecting', 'starting', 'degraded'].includes(normalized)) {
    return 'warn';
  }

  if (
    ['offline', 'error', 'failed', 'degraded_safety_detector_offline'].includes(
      normalized,
    ) ||
    normalized.includes('degraded_safety')
  ) {
    return 'bad';
  }

  return 'neutral';
}

/* -------------------------------------------------------------------------- */
/* Component                                                                  */
/* -------------------------------------------------------------------------- */

export default function LiveMonitor({
  user,
  onNavigate,
}: {
  user?: User | null;
  onNavigate?: (page: PageKey) => void;
}) {
  const { advancedMode } = useUiMode();
  const maskPlates = user?.role === 'viewer';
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
  const [liveContextByCamera, setLiveContextByCamera] =
    useState<Record<string, LiveCameraContextState>>({});

  // Video-Analysis parity features in Live Streaming:
  // 1) Contextual Video Information Overlay (On/Off toggle persisted in localStorage)
  const [contextOverlayEnabled, setContextOverlayEnabled] = useState<boolean>(() =>
    loadContextualOverlayEnabled(typeof window !== 'undefined' ? window.localStorage : null, true),
  );
  // 2) View mode: AI Analyzed | Original Raw | Dual Side-by-Side
  const [viewMode, setViewMode] = useState<LiveViewMode>('analyzed');
  // 3) Assessed dimensions + Non-Cropping Zoom & Pan (inline & expanded/fullscreen modal)
  const [intrinsicDims, setIntrinsicDims] = useState<{ width: number; height: number }>({ width: 0, height: 0 });
  const [inlineStageSize, setInlineStageSize] = useState<{ width: number; height: number }>({ width: 640, height: 420 });
  const [zoomMode, setZoomMode] = useState<'fit' | 'native'>('fit');
  const [zoomFactor, setZoomFactor] = useState<number>(1.0);
  const [expandedOpen, setExpandedOpen] = useState<boolean>(false);
  const [modalStageSize, setModalStageSize] = useState<{ width: number; height: number }>({ width: 1100, height: 680 });
  const [modalZoomMode, setModalZoomMode] = useState<'fit' | 'native'>('fit');
  const [modalZoomFactor, setModalZoomFactor] = useState<number>(1.0);
  // 4) Detection Intelligence panel tabs (Current Frame vs Live Timeline) & class filter
  const [intelTab, setIntelTab] = useState<'current' | 'timeline'>('current');
  const [classFilter, setClassFilter] = useState<string>('all');
  // 5) Live Preview Pause / Resume (freezes current frame cleanly without stopping backend AI monitoring)
  const [streamPaused, setStreamPaused] = useState<boolean>(false);
  const [frozenAnalyzedUrl, setFrozenAnalyzedUrl] = useState<string | null>(null);
  const [frozenRawUrl, setFrozenRawUrl] = useState<string | null>(null);
  const [pausedElapsedSec, setPausedElapsedSec] = useState<number>(0);
  const rawImgRef = useRef<HTMLImageElement | null>(null);

  const [messages, setMessages] = useState<string[]>([]);

  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);

  const [error, setError] = useState('');
  const [streamError, setStreamError] = useState('');
  const [detectorAlerts, setDetectorAlerts] = useState<
    Record<string, { detector: string; cameraName: string; message: string; severity: string }>
  >({});

  const [streamNonce, setStreamNonce] = useState(0);
  const [streamLoaded, setStreamLoaded] = useState(false);

  const socketRef = useRef<WebSocket | null>(null);
  const mountedRef = useRef(true);
  const lastCriticalAudioAtRef = useRef<number>(0);
  const inlineViewportRef = useRef<HTMLDivElement | null>(null);
  const modalViewportRef = useRef<HTMLDivElement | null>(null);
  const modalOverlayHostRef = useRef<HTMLDivElement | null>(null);
  const liveImgRef = useRef<HTMLImageElement | null>(null);
  const panDragRef = useRef<{
    active: boolean;
    startX: number;
    startY: number;
    scrollLeft: number;
    scrollTop: number;
    target: HTMLDivElement | null;
  }>({ active: false, startX: 0, startY: 0, scrollLeft: 0, scrollTop: 0, target: null });

  const toggleContextOverlay = useCallback(() => {
    setContextOverlayEnabled((prev) => {
      const next = !prev;
      persistContextualOverlayEnabled(typeof window !== 'undefined' ? window.localStorage : null, next);
      return next;
    });
  }, []);

  const toggleLiveTrueFullscreen = useCallback(() => {
    const host = modalOverlayHostRef.current;
    if (!host || typeof document === 'undefined') return;
    if (document.fullscreenElement === host) {
      void document.exitFullscreen().catch(() => {});
    } else if (typeof host.requestFullscreen === 'function') {
      void host.requestFullscreen().catch(() => {});
    }
  }, []);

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

  const assessedDims = useMemo(() => {
    if (intrinsicDims.width > 0 && intrinsicDims.height > 0) return intrinsicDims;
    if (currentFrame?.frame_width && currentFrame?.frame_height) {
      return { width: currentFrame.frame_width, height: currentFrame.frame_height };
    }
    return { width: 640, height: 360 };
  }, [intrinsicDims, currentFrame]);

  const isPortraitStream = assessedDims.height > assessedDims.width;

  const inlineMediaSize = useMemo(
    () =>
      computeLiveScaledSize(
        viewMode === 'dual' ? Math.max(240, inlineStageSize.width / 2 - 8) : inlineStageSize.width,
        inlineStageSize.height,
        assessedDims.width,
        assessedDims.height,
        zoomMode,
        zoomFactor,
      ),
    [inlineStageSize, assessedDims, zoomMode, zoomFactor, viewMode],
  );

  const modalMediaSize = useMemo(
    () =>
      computeLiveScaledSize(
        viewMode === 'dual' ? Math.max(300, modalStageSize.width / 2 - 12) : modalStageSize.width,
        modalStageSize.height,
        assessedDims.width,
        assessedDims.height,
        modalZoomMode,
        modalZoomFactor,
      ),
    [modalStageSize, assessedDims, modalZoomMode, modalZoomFactor, viewMode],
  );

  const activeLiveContextState = streamCameraId ? liveContextByCamera[streamCameraId] || null : null;
  const captureImgFrameUrl = (img: HTMLImageElement | null): string | null => {
    if (!img || !img.complete || img.naturalWidth <= 0 || img.naturalHeight <= 0) {
      return null;
    }
    try {
      const canvas = document.createElement('canvas');
      canvas.width = img.naturalWidth;
      canvas.height = img.naturalHeight;
      const ctx = canvas.getContext('2d');
      if (!ctx) return null;
      ctx.drawImage(img, 0, 0);
      return canvas.toDataURL('image/jpeg', 0.92);
    } catch {
      return null;
    }
  };

  const toggleLiveStreamPause = useCallback(() => {
    if (!monitoringRunning || !streamCameraId) return;
    setStreamPaused((prev) => {
      if (!prev) {
        const snapMain = captureImgFrameUrl(liveImgRef.current);
        const snapRaw = captureImgFrameUrl(rawImgRef.current);
        setFrozenAnalyzedUrl(snapMain);
        setFrozenRawUrl(snapRaw);
        setPausedElapsedSec(activeLiveContextState?.latestElapsedSec ?? 0);
        return true;
      }
      setFrozenAnalyzedUrl(null);
      setFrozenRawUrl(null);
      setStreamNonce((v) => v + 1);
      return false;
    });
  }, [monitoringRunning, streamCameraId, activeLiveContextState?.latestElapsedSec]);

  useEffect(() => {
    setStreamPaused(false);
    setFrozenAnalyzedUrl(null);
    setFrozenRawUrl(null);
  }, [streamCameraId, monitoringRunning]);

  useEffect(() => {
    if (!monitoringRunning || !streamCameraId) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (
        e.target instanceof HTMLInputElement ||
        e.target instanceof HTMLTextAreaElement ||
        e.target instanceof HTMLSelectElement ||
        (e.target instanceof HTMLElement && e.target.isContentEditable)
      ) {
        return;
      }
      const lower = e.key.toLowerCase();
      if (lower === 'p' || (e.key === ' ' && !(e.target instanceof HTMLButtonElement))) {
        e.preventDefault();
        toggleLiveStreamPause();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [monitoringRunning, streamCameraId, toggleLiveStreamPause]);

  const activeLiveContextFeed = useMemo(
    () =>
      activeLiveContextState
        ? toLiveContextualFeedResponse(activeLiveContextState, maskPlates)
        : null,
    [activeLiveContextState, maskPlates],
  );

  const filteredCurrentDetections = useMemo(() => {
    if (classFilter === 'all') return currentDetections;
    return currentDetections.filter((d) => {
      const c = String(d.class_name || '').toLowerCase();
      if (classFilter === 'vehicles') {
        return ['car', 'truck', 'bus', 'motorcycle', 'van', 'suv', 'bicycle'].includes(c);
      }
      if (classFilter === 'plates') return Boolean(d.plate_text);
      return c === classFilter;
    });
  }, [currentDetections, classFilter]);

  const beginDragPan = (ev: ReactMouseEvent<HTMLDivElement>) => {
    if (ev.button !== 0) return;
    const el = ev.currentTarget;
    if (el.scrollWidth <= el.clientWidth + 2 && el.scrollHeight <= el.clientHeight + 2) return;
    panDragRef.current = {
      active: true,
      startX: ev.clientX,
      startY: ev.clientY,
      scrollLeft: el.scrollLeft,
      scrollTop: el.scrollTop,
      target: el,
    };
  };

  const moveDragPan = (ev: ReactMouseEvent<HTMLDivElement>) => {
    const p = panDragRef.current;
    if (!p.active || !p.target) return;
    ev.preventDefault();
    p.target.scrollLeft = p.scrollLeft - (ev.clientX - p.startX);
    p.target.scrollTop = p.scrollTop - (ev.clientY - p.startY);
  };

  const endDragPan = () => {
    panDragRef.current.active = false;
    panDragRef.current.target = null;
  };

  // Measure inline live viewport for accurate uncropped Fit & Portrait Side-Rail gutters
  useEffect(() => {
    const el = inlineViewportRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const sync = () => {
      const r = el.getBoundingClientRect();
      if (r.width > 40 && r.height > 40) {
        setInlineStageSize({ width: r.width, height: r.height });
      }
    };
    sync();
    const ro = new ResizeObserver(sync);
    ro.observe(el);
    return () => ro.disconnect();
  }, [streamCameraId, viewMode, isPortraitStream]);

  // Measure expanded modal viewport via ResizeObserver
  useEffect(() => {
    if (!expandedOpen) return;
    setModalZoomMode('fit');
    setModalZoomFactor(1.0);
    const el = modalViewportRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const sync = () => {
      const r = el.getBoundingClientRect();
      if (r.width > 40 && r.height > 40) {
        setModalStageSize({ width: r.width, height: r.height });
      }
    };
    sync();
    const ro = new ResizeObserver(sync);
    ro.observe(el);
    return () => ro.disconnect();
  }, [expandedOpen, viewMode]);

  // Warm-start Contextual Video Overlay from backend live ring buffer when selecting an active camera
  useEffect(() => {
    if (!monitoringRunning || !streamCameraId) return;
    let cancelled = false;
    void api
      .monitoringContext(streamCameraId)
      .then((res) => {
        if (cancelled || !Array.isArray(res.frames) || res.frames.length === 0) return;
        setLiveContextByCamera((prev) => {
          if (prev[streamCameraId] && prev[streamCameraId].frameCount >= res.frames.length) {
            return prev;
          }
          let state = createLiveCameraContextState(
            streamCameraId,
            res.camera_name || streamCamera?.name || `Camera ${streamCameraId}`,
          );
          for (const fr of res.frames) {
            state = ingestLiveDetectionFrame(
              state,
              {
                camera_id: streamCameraId,
                camera_name: fr.camera_name,
                detections: (fr.detections || []) as LiveDetectionInput[],
                frame_width: fr.frame_width,
                frame_height: fr.frame_height,
                timestamp: fr.timestamp,
              },
              { maskPlates },
            );
          }
          return { ...prev, [streamCameraId]: state };
        });
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [monitoringRunning, streamCameraId, streamCamera?.name, maskPlates]);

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

          if (message.type === 'system.detector_failure') {
            const detName = typeof message.detector === 'string' ? message.detector : 'detector';
            const camKey = toCameraId(message.camera_id) || 'service';
            const camName =
              typeof message.camera_name === 'string' && message.camera_name
                ? message.camera_name
                : camKey;
            const alertKey = `${camKey}:${detName}`;
            const bannerText =
              typeof message.banner === 'string' && message.banner
                ? message.banner
                : typeof message.error === 'string' && message.error
                  ? `${detName} detector failure: ${message.error}`
                  : `${detName} detector failure`;
            setDetectorAlerts((prev) => ({
              ...prev,
              [alertKey]: {
                detector: detName,
                cameraName: camName,
                message: bannerText,
                severity: typeof message.severity === 'string' ? message.severity : 'critical',
              },
            }));
            return;
          }

          if (message.type === 'system.detector_recovered') {
            const detName = typeof message.detector === 'string' ? message.detector : 'detector';
            const camKey = toCameraId(message.camera_id) || 'service';
            const alertKey = `${camKey}:${detName}`;
            setDetectorAlerts((prev) => {
              if (!(alertKey in prev)) return prev;
              const next = { ...prev };
              delete next[alertKey];
              return next;
            });
            return;
          }

          if (message.type === 'event' || message.type === 'vehicle.watchlist') {
            const evCamId = toCameraId(message.camera_id);
            if (evCamId) {
              setLiveContextByCamera((prev) => {
                const base =
                  prev[evCamId] ??
                  createLiveCameraContextState(
                    evCamId,
                    typeof message.camera_name === 'string' ? message.camera_name : '',
                  );
                return {
                  ...prev,
                  [evCamId]: ingestLiveAlertEvent(base, {
                    title: typeof message.title === 'string' ? message.title : undefined,
                    event_type: typeof message.event_type === 'string' ? message.event_type : undefined,
                    severity: typeof message.severity === 'string' ? message.severity : undefined,
                    explanation: typeof message.explanation === 'string' ? message.explanation : undefined,
                    watchlist_label: typeof message.watchlist_label === 'string' ? message.watchlist_label : undefined,
                    watchlist_category:
                      typeof message.watchlist_category === 'string' ? message.watchlist_category : undefined,
                  }),
                };
              });
            }
            return;
          }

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

          setLiveContextByCamera((previous) => {
            const base =
              previous[cameraId] ??
              createLiveCameraContextState(cameraId, frame.camera_name || `Camera ${cameraId}`);
            return {
              ...previous,
              [cameraId]: ingestLiveDetectionFrame(base, frame, { maskPlates }),
            };
          });

          // Play subtle multimodal critical chime (~150 ms attention cue) on fire/smoke detections,
          // rate-limited to avoid repetitive audio fatigue during continuous frames.
          const hasFireOrSmoke = detections.some((det) => {
            const name = (det.class_name || '').toLowerCase();
            return (
              det.source_model === 'fire_smoke' ||
              name === 'fire' ||
              name === 'smoke'
            );
          });
          if (hasFireOrSmoke) {
            const nowMs = Date.now();
            if (nowMs - lastCriticalAudioAtRef.current >= 8000) {
              lastCriticalAudioAtRef.current = nowMs;
              playAudioCue('criticalAlert');
            }
          }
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
  }, [monitoringRunning, maskPlates]);

  /* ------------------------------------------------------------------------ */
  /* Construct authenticated MJPEG stream URL (HttpOnly session cookie)       */
  /* ------------------------------------------------------------------------ */

  const streamUrl = useMemo(() => {
    if (!streamCameraId) {
      return '';
    }

    const query = new URLSearchParams();
    query.set('v', String(streamNonce));

    return `/api/monitoring/stream/${encodeURIComponent(streamCameraId)}?${query.toString()}`;
  }, [streamCameraId, streamNonce]);

  const rawStreamUrl = useMemo(() => {
    if (!streamCameraId) return '';
    const query = new URLSearchParams();
    query.set('raw', 'true');
    query.set('v', String(streamNonce));
    return `/api/monitoring/stream/${encodeURIComponent(streamCameraId)}?${query.toString()}`;
  }, [streamCameraId, streamNonce]);

  useEffect(() => {
    setStreamLoaded(false);
    setStreamError('');
    setIntrinsicDims({ width: 0, height: 0 });
  }, [streamUrl]);

  const handleCaptureLiveSnapshot = () => {
    const img = liveImgRef.current;
    if (!img || !img.naturalWidth || !img.naturalHeight) {
      setNoticeMessage('Wait for a live video frame before capturing a snapshot.');
      return;
    }
    try {
      const canvas = document.createElement('canvas');
      canvas.width = img.naturalWidth;
      canvas.height = img.naturalHeight;
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      ctx.drawImage(img, 0, 0);
      const url = canvas.toDataURL('image/png');
      const a = document.createElement('a');
      a.href = url;
      const safeName = (streamCamera?.name || streamCameraId || 'live').replace(/[^a-z0-9_-]+/gi, '_');
      a.download = `${safeName}_snapshot_${Date.now()}.png`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setNoticeMessage('Saved live frame snapshot (PNG).');
    } catch {
      setNoticeMessage('Could not capture snapshot from the live stream.');
    }
  };

  const handleExportLiveSessionJson = () => {
    if (!activeLiveContextState) {
      setNoticeMessage('No live session telemetry recorded yet.');
      return;
    }
    const activeNames = models
      .filter((m) => selectedModelIds.includes(String(m.id)))
      .map((m) => m.name || String(m.id));
    const payload = buildLiveSessionExportPayload(activeLiveContextState, activeNames);
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    const safeName = (streamCamera?.name || streamCameraId || 'live').replace(/[^a-z0-9_-]+/gi, '_');
    a.download = `${safeName}_live_session.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    setNoticeMessage('Exported live session contextual JSON.');
  };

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
      setLiveContextByCamera({});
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

  type LiveTab = 'wall' | 'feed' | 'pipeline' | 'telemetry';
  const [activeTab, setActiveTab] = useState<LiveTab>('feed');

  const liveTabs: SubTab<LiveTab>[] = [
    ...(onNavigate ? [{ id: 'wall' as const, label: 'Multi-Camera Wall', icon: LayoutGrid }] : []),
    { id: 'feed', label: 'Single-Camera AI', icon: Video },
    ...(advancedMode
      ? [
          { id: 'pipeline' as const, label: 'AI Model Pipeline', icon: Cpu },
          { id: 'telemetry' as const, label: 'Diagnostics', icon: Signal, badge: activeCameras.length || undefined },
        ]
      : []),
  ];

  const effectiveLiveTab: LiveTab =
    !advancedMode && (activeTab === 'pipeline' || activeTab === 'telemetry')
      ? 'feed'
      : activeTab;

  /* ------------------------------------------------------------------------ */
  /* Render                                                                   */
  /* ------------------------------------------------------------------------ */

  return (
    <div className="view live-workspace">
      <SecondaryHeader<LiveTab>
        tabs={liveTabs}
        activeTab={effectiveLiveTab}
        onTabChange={(next) => {
          if (next === 'wall' && onNavigate) {
            onNavigate('wall');
            return;
          }
          setActiveTab(next);
        }}
        actions={
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
            {monitoringRunning ? (
              <button
                type="button"
                className="button button-danger button-sm"
                onClick={() => void stopMonitoring()}
                disabled={busy}
              >
                <CircleStop size={14} />
                {busy ? 'Stopping…' : 'Stop monitoring'}
              </button>
            ) : (
              <button
                type="button"
                className="button button-primary button-sm"
                onClick={() => void startMonitoring()}
                disabled={
                  busy ||
                  loading ||
                  enabledCameras.length === 0
                }
              >
                <Radio size={14} />
                {busy ? 'Starting…' : 'Start monitoring'}
              </button>
            )}

            <button
              type="button"
              className="button button-secondary button-sm"
              onClick={() => void loadWorkspace()}
              disabled={loading}
            >
              <RefreshCw size={14} className={loading ? 'spin' : ''} />
              Refresh
            </button>
          </div>
        }
      />

      <AiProvenanceBanner
        scope="fire_smoke_and_anpr"
        provenance={monitoring?.ai_provenance}
        vehicledinoEnabled={Boolean(monitoring?.ai_provenance?.vehicledino_enabled_by_policy)}
      />

      {(monitoring?.detector_health?.safety_detector_degraded ||
        activeCameras.some((cam) => cam.status === 'degraded_safety_detector_offline') ||
        Object.keys(detectorAlerts).length > 0) && (
        <Notice kind="error">
          <div role="alert" aria-live="assertive">
            <strong>
              {monitoring?.detector_health?.degraded_banner ||
                'Fire/Smoke detection unavailable — camera NOT monitored for fire'}
            </strong>
            {Object.values(detectorAlerts).length > 0 && (
              <div style={{ marginTop: 4, fontSize: '0.88em' }}>
                {Object.values(detectorAlerts)
                  .map((a) => `${a.cameraName} [${a.detector}]: ${a.message}`)
                  .join(' · ')}
              </div>
            )}
          </div>
        </Notice>
      )}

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

      {/* TAB 1: CAMERA STREAM FEED & DETECTIONS */}
      {effectiveLiveTab === 'feed' && (
        <>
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
        </>
      )}

      {/* TAB 2: AI MODEL PIPELINE */}
      {effectiveLiveTab === 'pipeline' && models.length > 0 && (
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

      {/* TAB 1: CAMERA STREAM FEED & DETECTIONS */}
      {effectiveLiveTab === 'feed' && (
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
                <button
                  type="button"
                  className={`button va-btn-xs ${streamPaused ? 'button-primary' : 'button-secondary'}`}
                  onClick={toggleLiveStreamPause}
                  disabled={!monitoringRunning || !streamCameraId}
                  title={
                    streamPaused
                      ? 'Resume live camera preview (Shortcut: Space or P)'
                      : 'Pause / freeze live preview frame for inspection (Shortcut: Space or P)'
                  }
                >
                  {streamPaused ? <Play size={13} /> : <Pause size={13} />}
                  {streamPaused ? 'Play' : 'Pause'}
                </button>

                <div className="aw-mode-toggle-group" role="group" aria-label="Live stream view mode">
                  <button
                    type="button"
                    className={`button va-btn-xs ${viewMode === 'analyzed' ? 'button-primary' : 'button-secondary'}`}
                    onClick={() => setViewMode('analyzed')}
                  >
                    <Layers size={12} /> AI Analyzed
                  </button>
                  <button
                    type="button"
                    className={`button va-btn-xs ${viewMode === 'original' ? 'button-primary' : 'button-secondary'}`}
                    onClick={() => setViewMode('original')}
                  >
                    <Film size={12} /> Original Raw
                  </button>
                  <button
                    type="button"
                    className={`button va-btn-xs ${viewMode === 'dual' ? 'button-primary' : 'button-secondary'}`}
                    onClick={() => setViewMode('dual')}
                  >
                    Dual View
                  </button>
                </div>

                <button
                  type="button"
                  className={`button va-btn-xs ${contextOverlayEnabled ? 'button-primary' : 'button-secondary'}`}
                  onClick={toggleContextOverlay}
                  aria-pressed={contextOverlayEnabled}
                  title="Toggle real-time Contextual Video Information Overlay"
                >
                  <MessageSquareText size={13} />
                  {contextOverlayEnabled ? 'Context: On' : 'Context: Off'}
                </button>

                <button
                  type="button"
                  className="button button-secondary va-btn-xs"
                  onClick={handleCaptureLiveSnapshot}
                  disabled={!monitoringRunning || !streamLoaded}
                  title="Download current live frame as PNG snapshot"
                >
                  <Download size={13} /> Snapshot
                </button>

                <button
                  type="button"
                  className="button button-secondary va-btn-xs"
                  onClick={handleExportLiveSessionJson}
                  disabled={!activeLiveContextState || activeLiveContextState.frameCount === 0}
                  title="Export live contextual detections & narration as JSON"
                >
                  <FileJson size={13} /> Export JSON
                </button>

                <button
                  type="button"
                  className="button button-secondary va-btn-xs"
                  onClick={() => setExpandedOpen(true)}
                  disabled={!monitoringRunning || !streamCameraId}
                  title="Expand & Fullscreen live viewer with Contextual Overlay"
                >
                  <Maximize2 size={13} /> Fullscreen
                </button>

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

            {/* Always-Accessible Quick Multi-Model Selector (General + Fire/Smoke) */}
            {models.length > 0 ? (
              <div className="live-model-strip">
                <span className="live-model-strip-label">
                  <Cpu size={13} /> Active AI Models:
                </span>
                <button
                  type="button"
                  className={`button va-btn-xs ${allReadySelected ? 'button-primary' : 'button-secondary'}`}
                  disabled={switchingModels || readyModels.length === 0}
                  onClick={() => void applyLiveModelSelection(readyModels.map((m) => String(m.id)))}
                >
                  <Check size={11} /> All Models ({readyModels.length})
                </button>
                {readyModels.some((m) => m.role !== 'fire_smoke') ? (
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
                      if (gen.length > 0) void applyLiveModelSelection([String(gen[0].id)]);
                    }}
                  >
                    <Layers size={11} /> General Only
                  </button>
                ) : null}
                {readyModels.some((m) => m.role === 'fire_smoke') ? (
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
                      if (fs.length > 0) void applyLiveModelSelection([String(fs[0].id)]);
                    }}
                  >
                    <Flame size={11} /> Fire &amp; Smoke Only
                  </button>
                ) : null}
              </div>
            ) : null}

            {/* Assessed Native Dimensions & Non-Cropping Zoom/Pan Bar */}
            {monitoringRunning && streamCameraId ? (
              <div className="va-zoom-toolbar live-zoom-bar">
                <div className="va-dims-badge">
                  <Move size={13} />
                  <span>
                    Stream: <b>{describeLiveAspect(assessedDims.width, assessedDims.height)}</b>
                  </span>
                  <small>
                    {inlineMediaSize.width}×{inlineMediaSize.height}px ({inlineMediaSize.pctOfNative}% · 0% cropped)
                  </small>
                </div>
                <div className="va-zoom-controls">
                  <button
                    type="button"
                    className={`button va-btn-xs ${zoomMode === 'fit' && Math.abs(zoomFactor - 1) < 0.01 ? 'button-primary' : 'button-secondary'}`}
                    onClick={() => {
                      setZoomMode('fit');
                      setZoomFactor(1.0);
                    }}
                  >
                    Fit
                  </button>
                  <button
                    type="button"
                    className={`button va-btn-xs ${zoomMode === 'native' && Math.abs(zoomFactor - 1) < 0.01 ? 'button-primary' : 'button-secondary'}`}
                    onClick={() => {
                      setZoomMode('native');
                      setZoomFactor(1.0);
                    }}
                  >
                    1:1
                  </button>
                  <button
                    type="button"
                    className="button button-secondary va-btn-xs"
                    disabled={zoomFactor <= 0.25}
                    onClick={() => setZoomFactor((z) => Math.max(0.25, Number((z - 0.25).toFixed(2))))}
                  >
                    <ZoomOut size={12} /> <Minus size={10} />
                  </button>
                  <input
                    type="range"
                    className="va-zoom-slider"
                    min={0.25}
                    max={3.0}
                    step={0.05}
                    value={zoomFactor}
                    onChange={(e) => setZoomFactor(Number(e.target.value))}
                    aria-label="Live stream zoom level"
                  />
                  <span className="va-zoom-readout">{Math.round(zoomFactor * 100)}%</span>
                  <button
                    type="button"
                    className="button button-secondary va-btn-xs"
                    disabled={zoomFactor >= 3.0}
                    onClick={() => setZoomFactor((z) => Math.min(3.0, Number((z + 0.25).toFixed(2))))}
                  >
                    <ZoomIn size={12} /> <Plus size={10} />
                  </button>
                </div>
              </div>
            ) : null}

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

            {(() => {
              const vi = (monitoring?.vehicle_intelligence as Record<string, unknown> | undefined) ?? {
                enabled: true,
                anpr_enabled: true,
                ocr_model: 'cct-s-v2-global-model',
                attributes_enabled: true,
                make_model_enabled: false,
              };
              const updateLiveVi = async (patch: Record<string, unknown>) => {
                try {
                  const updated = await api.configureMonitoringVehicleIntelligence(patch);
                  setMonitoring(updated);
                } catch (cause) {
                  setError(cause instanceof Error ? cause.message : 'Could not update live Vehicle Intelligence.');
                }
              };
              return (
                <div className="vi-inline-config-bar" style={{ marginBottom: '10px' }}>
                  <div className="vi-inline-config-header">
                    <strong>Live Vehicle Intelligence &amp; ANPR</strong>
                    <label className="bulk-checkbox">
                      <input
                        type="checkbox"
                        checked={Boolean(vi.enabled)}
                        onChange={(e) => void updateLiveVi({ enabled: e.target.checked })}
                      />
                      <span>Enabled on vehicle frames</span>
                    </label>
                  </div>
                  {Boolean(vi.enabled) ? (
                    <div className="bulk-toggles-row" style={{ marginTop: 0 }}>
                      <label className="bulk-checkbox">
                        <input
                          type="checkbox"
                          checked={Boolean(vi.anpr_enabled ?? true)}
                          onChange={(e) => void updateLiveVi({ anpr_enabled: e.target.checked })}
                        />
                        <span>FastALPR OCR</span>
                      </label>
                      <label className="bulk-checkbox">
                        <input
                          type="checkbox"
                          checked={Boolean(vi.attributes_enabled ?? true)}
                          onChange={(e) => void updateLiveVi({ attributes_enabled: e.target.checked })}
                        />
                        <span>Colour &amp; Type</span>
                      </label>
                      <label
                        className="bulk-checkbox"
                        title={
                          monitoring?.ai_provenance?.vehicledino_enabled_by_policy
                            ? 'Experimental VehicleDINO make/model estimation'
                            : monitoring?.ai_provenance?.vehicledino_disabled_notice ||
                              'Disabled by Phase 0 AI containment (ENABLE_EXPERIMENTAL_VEHICLEDINO=false)'
                        }
                      >
                        <input
                          type="checkbox"
                          checked={
                            Boolean(monitoring?.ai_provenance?.vehicledino_enabled_by_policy) &&
                            Boolean(vi.make_model_enabled ?? false)
                          }
                          disabled={!monitoring?.ai_provenance?.vehicledino_enabled_by_policy}
                          onChange={(e) => void updateLiveVi({ make_model_enabled: e.target.checked })}
                        />
                        <span>
                          Make/Model{' '}
                          {monitoring?.ai_provenance?.vehicledino_enabled_by_policy
                            ? '(Exp.)'
                            : '(Disabled — Containment)'}
                        </span>
                      </label>
                      <label className="bulk-checkbox">
                        <span>OCR:</span>
                        <select
                          value={String(vi.ocr_model || 'cct-s-v2-global-model')}
                          onChange={(e) => void updateLiveVi({ ocr_model: e.target.value })}
                        >
                          <option value="cct-s-v2-global-model">cct-s-v2</option>
                          <option value="cct-xs-v2-global-model">cct-xs-v2</option>
                        </select>
                      </label>
                    </div>
                  ) : null}
                </div>
              );
            })()}

            <div
              ref={inlineViewportRef}
              className={`live-video-frame live-stage-viewport ${isPortraitStream ? 'is-portrait-stage' : ''} ${
                zoomFactor > 1.02 || zoomMode === 'native' ? 'is-pannable' : ''
              }`}
              onMouseDown={beginDragPan}
              onMouseMove={moveDragPan}
              onMouseUp={endDragPan}
              onMouseLeave={endDragPan}
            >
              {monitoringRunning && streamCameraId ? (
                <>
                  {streamPaused ? (
                    <div className="live-paused-banner" role="status" aria-live="polite">
                      <Pause size={12} />
                      <span>PAUSED — Frozen frame</span>
                      <button
                        type="button"
                        className="button button-primary va-btn-xs"
                        onClick={toggleLiveStreamPause}
                      >
                        <Play size={11} /> Resume
                      </button>
                    </div>
                  ) : null}

                  {viewMode === 'dual' ? (
                    <div className="live-dual-canvas">
                      <div className="live-dual-pane">
                        <span className="live-dual-tag">ORIGINAL RAW</span>
                        <img
                          ref={rawImgRef}
                          className="va-sized-media"
                          style={{
                            width: `${inlineMediaSize.width}px`,
                            height: `${inlineMediaSize.height}px`,
                          }}
                          src={streamPaused ? (frozenRawUrl || frozenAnalyzedUrl || '') : rawStreamUrl}
                          alt="Live original raw feed"
                        />
                      </div>
                      <div className="live-dual-pane">
                        <span className="live-dual-tag is-ai">AI ANALYZED</span>
                        <img
                          ref={liveImgRef}
                          className="va-sized-media"
                          style={{
                            width: `${inlineMediaSize.width}px`,
                            height: `${inlineMediaSize.height}px`,
                          }}
                          src={streamPaused ? (frozenAnalyzedUrl || '') : streamUrl}
                          alt={
                            streamCamera
                              ? `Live annotated feed from ${streamCamera.name || 'selected camera'}`
                              : 'Live annotated camera feed'
                          }
                          onLoad={(ev) => {
                            setStreamLoaded(true);
                            setStreamError('');
                            const nw = ev.currentTarget.naturalWidth;
                            const nh = ev.currentTarget.naturalHeight;
                            if (nw > 0 && nh > 0) setIntrinsicDims({ width: nw, height: nh });
                          }}
                          onError={() => {
                            if (streamPaused) return;
                            setStreamLoaded(false);
                            setStreamError(
                              'The video stream could not be loaded. Check camera availability, backend streaming and authentication.',
                            );
                          }}
                        />
                      </div>
                    </div>
                  ) : (
                    <div className="va-video-scroll-canvas">
                      <img
                        ref={liveImgRef}
                        className={`va-sized-media live-sized-img ${streamLoaded || streamPaused ? 'is-loaded' : ''}`}
                        style={{
                          width: `${inlineMediaSize.width}px`,
                          height: `${inlineMediaSize.height}px`,
                        }}
                        src={
                          streamPaused
                            ? ((viewMode === 'original' ? frozenRawUrl : frozenAnalyzedUrl) || frozenAnalyzedUrl || frozenRawUrl || '')
                            : (viewMode === 'original' ? rawStreamUrl : streamUrl)
                        }
                        alt={
                          streamCamera
                            ? `Live ${viewMode === 'original' ? 'original' : 'annotated'} feed from ${streamCamera.name || 'selected camera'}`
                            : 'Live camera feed'
                        }
                        onLoad={(ev) => {
                          setStreamLoaded(true);
                          setStreamError('');
                          const nw = ev.currentTarget.naturalWidth;
                          const nh = ev.currentTarget.naturalHeight;
                          if (nw > 0 && nh > 0) setIntrinsicDims({ width: nw, height: nh });
                        }}
                        onError={() => {
                          if (streamPaused) return;
                          setStreamLoaded(false);
                          setStreamError(
                            'The video stream could not be loaded. Check camera availability, backend streaming and authentication.',
                          );
                        }}
                      />
                    </div>
                  )}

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

                  {/* Real-Time Contextual Video Information Overlay (Portrait Side Rails & Landscape Glass HUD) */}
                  <ContextualVideoOverlay
                    enabled={contextOverlayEnabled}
                    feed={activeLiveContextFeed}
                    loading={false}
                    currentTime={streamPaused ? pausedElapsedSec : (activeLiveContextState?.latestElapsedSec ?? 0)}
                    videoWidth={viewMode === 'dual' ? inlineMediaSize.width * 2 : assessedDims.width}
                    videoHeight={viewMode === 'dual' ? inlineMediaSize.height : assessedDims.height}
                    stageWidth={inlineStageSize.width}
                    stageHeight={inlineStageSize.height}
                    renderedVideoWidth={
                      viewMode === 'dual' ? inlineMediaSize.width * 2 + 12 : inlineMediaSize.width
                    }
                    bottomClearancePx={12}
                    compact={true}
                  />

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

          {/* Detection panel */}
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

            <div className="va-tabs-bar" style={{ marginBottom: '10px' }}>
              <button
                type="button"
                className={`va-tab-btn ${intelTab === 'current' ? 'is-active' : ''}`}
                onClick={() => setIntelTab('current')}
              >
                Current Frame ({filteredCurrentDetections.length})
              </button>
              <button
                type="button"
                className={`va-tab-btn ${intelTab === 'timeline' ? 'is-active' : ''}`}
                onClick={() => setIntelTab('timeline')}
              >
                Live Timeline ({activeLiveContextState?.items.length ?? 0})
              </button>
            </div>

            {intelTab === 'current' ? (
              <>
                <div className="aw-class-chips-row" style={{ marginBottom: '10px' }}>
                  {(['all', 'fire', 'smoke', 'vehicles', 'person', 'plates'] as const).map((cls) => (
                    <button
                      key={cls}
                      type="button"
                      className={`aw-class-chip ${classFilter === cls ? 'is-active' : ''}`}
                      onClick={() => setClassFilter(cls)}
                    >
                      {cls === 'all' ? 'All' : cls.charAt(0).toUpperCase() + cls.slice(1)}
                    </button>
                  ))}
                </div>

                {filteredCurrentDetections.length > 0 ? (
                  <div className="live-detection-list">
                    {filteredCurrentDetections.map((detection, index) => {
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
                      const plateShown = detection.plate_text
                        ? maskPlates
                          ? maskLivePlateForViewer(detection.plate_text)
                          : detection.plate_text
                        : '';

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
                              {plateShown ? ` · ${plateShown}` : ''}
                            </b>

                            <span>
                              {sourceLabel}
                              {detection.vehicle_color ? ` · ${detection.vehicle_color}` : ''}
                              {detection.tracking_id !== undefined && detection.tracking_id !== null
                                ? ` · Track ${detection.tracking_id}`
                                : ''}
                            </span>
                          </div>

                          <div className="live-detection-confidence">
                            <b>{confidenceLabel(detection.confidence)}</b>
                            <span>Confidence</span>
                          </div>
                        </div>
                      );
                    })}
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
              </>
            ) : activeLiveContextState && activeLiveContextState.items.length > 0 ? (
              <div className="live-timeline-log">
                {[...activeLiveContextState.items].reverse().slice(0, 40).map((entry) => (
                  <div key={entry.id} className={`live-timeline-item is-${entry.severity}`}>
                    <div className="live-timeline-head">
                      <strong>{entry.headline}</strong>
                      <span>{entry.meta_label}</span>
                    </div>
                    <p>{entry.detail}</p>
                  </div>
                ))}
              </div>
            ) : (
              <EmptyState
                icon={Clock3}
                title="No live timeline entries yet"
                description="Human-readable scene insights, hazards, vehicles, and plates will stream here chronologically as monitoring runs."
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
      )}

      {/* TAB 3: PIPELINES & TELEMETRY */}
      {effectiveLiveTab === 'telemetry' && (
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
                type="button"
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
                      setActiveTab('feed');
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
      )}

      {/* EXPANDED & TRUE FULLSCREEN LIVE VIEWER WITH CONTEXTUAL VIDEO OVERLAY */}
      {expandedOpen &&
        monitoringRunning &&
        streamCameraId &&
        createPortal(
          <div
            className="analysis-modal-backdrop"
            role="presentation"
            onClick={() => setExpandedOpen(false)}
          >
            <section
              className="analysis-modal-card analysis-media-modal-card"
              role="dialog"
              aria-modal="true"
              onClick={(ev) => ev.stopPropagation()}
            >
              <div className="analysis-modal-header">
                <div>
                  <span>LIVE STREAM · {viewMode.toUpperCase()}</span>
                  <h3>
                    {streamCamera?.name || `Camera ${streamCameraId}`} —{' '}
                    {describeLiveAspect(assessedDims.width, assessedDims.height)}
                  </h3>
                </div>

                <div className="va-zoom-controls">
                  <button
                    type="button"
                    className={`button va-btn-xs ${streamPaused ? 'button-primary' : 'button-secondary'}`}
                    onClick={toggleLiveStreamPause}
                    title={streamPaused ? 'Resume live stream (Space / P)' : 'Pause / freeze frame (Space / P)'}
                  >
                    {streamPaused ? <Play size={13} /> : <Pause size={13} />}
                    {streamPaused ? 'Play' : 'Pause'}
                  </button>
                  <button
                    type="button"
                    className={`button va-btn-xs ${viewMode === 'analyzed' ? 'button-primary' : 'button-secondary'}`}
                    onClick={() => setViewMode('analyzed')}
                  >
                    AI Analyzed
                  </button>
                  <button
                    type="button"
                    className={`button va-btn-xs ${viewMode === 'original' ? 'button-primary' : 'button-secondary'}`}
                    onClick={() => setViewMode('original')}
                  >
                    Original Raw
                  </button>
                  <button
                    type="button"
                    className={`button va-btn-xs ${viewMode === 'dual' ? 'button-primary' : 'button-secondary'}`}
                    onClick={() => setViewMode('dual')}
                  >
                    Dual View
                  </button>

                  <span className="va-divider-dot">|</span>

                  <button
                    type="button"
                    className={`button va-btn-xs ${modalZoomMode === 'fit' && Math.abs(modalZoomFactor - 1) < 0.01 ? 'button-primary' : 'button-secondary'}`}
                    onClick={() => {
                      setModalZoomMode('fit');
                      setModalZoomFactor(1.0);
                    }}
                  >
                    Fit
                  </button>
                  <button
                    type="button"
                    className={`button va-btn-xs ${modalZoomMode === 'native' && Math.abs(modalZoomFactor - 1) < 0.01 ? 'button-primary' : 'button-secondary'}`}
                    onClick={() => {
                      setModalZoomMode('native');
                      setModalZoomFactor(1.0);
                    }}
                  >
                    1:1
                  </button>
                  <button
                    type="button"
                    className="button button-secondary va-btn-xs"
                    disabled={modalZoomFactor <= 0.25}
                    onClick={() => setModalZoomFactor((z) => Math.max(0.25, Number((z - 0.25).toFixed(2))))}
                  >
                    <ZoomOut size={13} />
                  </button>
                  <input
                    type="range"
                    className="va-zoom-slider"
                    min={0.25}
                    max={3.0}
                    step={0.05}
                    value={modalZoomFactor}
                    onChange={(e) => setModalZoomFactor(Number(e.target.value))}
                    aria-label="Expanded live stream zoom"
                  />
                  <span className="va-zoom-readout">{Math.round(modalZoomFactor * 100)}%</span>
                  <button
                    type="button"
                    className="button button-secondary va-btn-xs"
                    disabled={modalZoomFactor >= 3.0}
                    onClick={() => setModalZoomFactor((z) => Math.min(3.0, Number((z + 0.25).toFixed(2))))}
                  >
                    <ZoomIn size={13} />
                  </button>

                  <button
                    type="button"
                    className={`button va-btn-xs ${contextOverlayEnabled ? 'button-primary' : 'button-secondary'}`}
                    onClick={toggleContextOverlay}
                    aria-pressed={contextOverlayEnabled}
                  >
                    <MessageSquareText size={13} />
                    {contextOverlayEnabled ? 'Context: On' : 'Context: Off'}
                  </button>
                  <button
                    type="button"
                    className="button button-secondary va-btn-xs"
                    onClick={toggleLiveTrueFullscreen}
                    title="Open true OS fullscreen while keeping the Contextual Video Overlay active"
                  >
                    <Maximize2 size={13} /> Fullscreen
                  </button>
                  <button
                    type="button"
                    className="icon-button"
                    onClick={() => setExpandedOpen(false)}
                    aria-label="Close expanded live viewer"
                  >
                    <X size={18} />
                  </button>
                </div>
              </div>

              <div ref={modalOverlayHostRef} className="va-stage-overlay-host">
                <div
                  ref={modalViewportRef}
                  className="analysis-media-modal-stage va-modal-scroll-stage"
                  onMouseDown={beginDragPan}
                  onMouseMove={moveDragPan}
                  onMouseUp={endDragPan}
                  onMouseLeave={endDragPan}
                >
                  {streamPaused ? (
                    <div className="live-paused-banner" role="status" aria-live="polite">
                      <Pause size={12} />
                      <span>PAUSED — Frozen frame</span>
                      <button
                        type="button"
                        className="button button-primary va-btn-xs"
                        onClick={toggleLiveStreamPause}
                      >
                        <Play size={11} /> Resume
                      </button>
                    </div>
                  ) : null}
                  {viewMode === 'dual' ? (
                    <div className="va-modal-dual-canvas">
                      <img
                        src={streamPaused ? (frozenRawUrl || frozenAnalyzedUrl || '') : rawStreamUrl}
                        alt="Expanded live original feed"
                        style={{ width: `${modalMediaSize.width}px`, height: `${modalMediaSize.height}px` }}
                        className="va-sized-media"
                      />
                      <img
                        src={streamPaused ? (frozenAnalyzedUrl || '') : streamUrl}
                        alt="Expanded live AI analyzed feed"
                        style={{ width: `${modalMediaSize.width}px`, height: `${modalMediaSize.height}px` }}
                        className="va-sized-media"
                      />
                    </div>
                  ) : (
                    <div className="va-video-scroll-canvas">
                      <img
                        src={
                          streamPaused
                            ? ((viewMode === 'original' ? frozenRawUrl : frozenAnalyzedUrl) || frozenAnalyzedUrl || frozenRawUrl || '')
                            : (viewMode === 'original' ? rawStreamUrl : streamUrl)
                        }
                        alt="Expanded live camera stream"
                        style={{ width: `${modalMediaSize.width}px`, height: `${modalMediaSize.height}px` }}
                        className="va-sized-media"
                      />
                    </div>
                  )}
                </div>

                <ContextualVideoOverlay
                  enabled={contextOverlayEnabled}
                  feed={activeLiveContextFeed}
                  loading={false}
                  currentTime={streamPaused ? pausedElapsedSec : (activeLiveContextState?.latestElapsedSec ?? 0)}
                  videoWidth={viewMode === 'dual' ? modalMediaSize.width * 2 : assessedDims.width}
                  videoHeight={viewMode === 'dual' ? modalMediaSize.height : assessedDims.height}
                  stageWidth={modalStageSize.width}
                  stageHeight={modalStageSize.height}
                  renderedVideoWidth={
                    viewMode === 'dual' ? modalMediaSize.width * 2 + 12 : modalMediaSize.width
                  }
                  bottomClearancePx={22}
                  compact={false}
                />
              </div>
            </section>
          </div>,
          document.body,
        )}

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