import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type DragEvent,
  type PointerEvent as ReactPointerEvent,
} from 'react';

import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Camera,
  Check,
  ChevronRight,
  Eye,
  ExternalLink,
  Film,
  Focus,
  GripVertical,
  Layers,
  LayoutGrid,
  Maximize2,
  MessageSquareText,
  Minimize2,
  PanelRightClose,
  PanelRightOpen,
  Pause,
  Pencil,
  Play,
  Radio,
  RefreshCw,
  Save,
  Settings2,
  ShieldAlert,
  Trash2,
  VideoOff,
  X,
} from 'lucide-react';

import {
  api,
  socketUrl,
  type ContextualFeedResponse,
  type EventDetailResponse,
  type PriorityEventCardItem,
  type SiteAreaRecord,
  type SiteRecord,
  type SiteZoneRecord,
  type User,
  type WallCameraItem,
  type WallStreamCapacity,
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
import { InfoHint } from '../components/Disclosure';
import { notify } from '../components/notifications';
import {
  MAX_LOGICAL_TILES,
  MAX_ROW_SPAN,
  addCameraToFirstOpenTile,
  addVideoToFirstOpenTile,
  applyPresetToLayout,
  assignCameraToTile,
  assignVideoToTile,
  clampTileCount,
  createDefaultLayout,
  deletePersonalLayout,
  loadActiveWallLayout,
  loadSavedLayouts,
  reconcileLayoutWithInventory,
  removeTileCamera,
  reorderTiles,
  resizeTile,
  saveActiveWallLayout,
  savePersonalLayout,
  type LayoutPresetKey,
  type PinnedWallVideo,
  type SavedWallLayoutEntry,
  type StreamProfileName,
  type WallLayoutState,
  type WallTileConfig,
} from '../services/wallLayout';
import {
  deterministicVideoBackdrop,
  formatDistinctVideoCode,
  readPriorityItemDrag,
  resolvePriorityCardThumbnailUrl,
  writePriorityItemDrag,
  type PriorityDragPayload,
} from '../services/wallDragDrop';
import {
  StreamSubscriptionCoordinator,
  computeStreamAllocationPlan,
  type StreamAllocationCandidate,
  type TileDisplayStreamState,
} from '../services/streamCoordinator';
import {
  aspectRatioChangedSignificantly,
  computeFullscreenCoverageLayout,
  computeFullscreenUncroppedLayout,
  computeSeamlessWallRows,
  flattenSeamlessRowsToRects,
  resolveSafeAspectRatio,
  type FullscreenMosaicTile,
} from '../services/seamlessWallLayout';
import { ContextualVideoOverlay } from '../components/ContextualVideoOverlay';
import {
  loadContextualOverlayEnabled,
  persistContextualOverlayEnabled,
} from '../services/contextualOverlay';
import {
  createLiveCameraContextState,
  ingestLiveAlertEvent,
  ingestLiveDetectionFrame,
  toLiveContextualFeedResponse,
  type LiveCameraContextState,
  type LiveDetectionInput,
} from '../services/liveContextualFeed';
import { connectionTone } from './CameraConnectivityPanels';
import { connectionLabels, labelFor } from './siteRegistryLabels';

interface CameraWallProps {
  user: User | null;
  onNavigate: (page: PageKey) => void;
  wallFullscreen?: boolean;
  onToggleWallFullscreen?: () => void;
}

function severityTone(sev: string): 'bad' | 'warn' | 'blue' | 'neutral' {
  switch ((sev || '').toLowerCase()) {
    case 'critical':
    case 'high':
      return 'bad';
    case 'medium':
      return 'warn';
    case 'low':
      return 'blue';
    default:
      return 'neutral';
  }
}

function tileStateLabel(state: TileDisplayStreamState): string {
  switch (state) {
    case 'STREAMING':
      return 'Live preview';
    case 'PAUSED_RESOURCE_LIMIT':
      return 'Paused (stream cap)';
    case 'PAUSED_BY_USER':
      return 'Paused';
    case 'NOT_CONFIGURED':
      return 'Not configured';
    case 'DISABLED':
      return 'Disabled';
    case 'OFFLINE':
      return 'Offline';
    case 'AUTH_FAILED':
      return 'Auth failed';
    case 'UNSUPPORTED':
      return 'Unsupported';
    case 'ERROR':
      return 'Stream error';
    case 'READY_IDLE':
    default:
      return 'Ready (click to start)';
  }
}

/* -------------------------------------------------------------------------- */
/* Pinned Critical Video Player (dropped from Priority Alerts onto a wall cube) */
/* -------------------------------------------------------------------------- */

function PinnedPriorityVideoPlayer({
  pinned,
  mediaClassName,
  contextOverlayEnabled,
  stageWidth,
  stageHeight,
  compact,
  videoMode = 'analyzed',
  paused = false,
  onClick,
  onDimensions,
}: {
  pinned: PinnedWallVideo;
  mediaClassName: string;
  contextOverlayEnabled: boolean;
  stageWidth: number;
  stageHeight: number;
  compact: boolean;
  videoMode?: 'analyzed' | 'original';
  paused?: boolean;
  onClick?: () => void;
  onDimensions: (key: string, width: number, height: number) => void;
}) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [fallbackToSource, setFallbackToSource] = useState(false);
  const [currentTime, setCurrentTime] = useState(pinned.seekSeconds ?? 0);
  const [dims, setDims] = useState<{ w: number; h: number }>({ w: 0, h: 0 });
  const [contextFeed, setContextFeed] = useState<ContextualFeedResponse | null>(null);

  useEffect(() => {
    setFallbackToSource(false);
  }, [pinned.jobId, videoMode]);

  useEffect(() => {
    const el = videoRef.current;
    if (!el) return;
    if (paused) {
      el.pause();
    } else {
      void el.play().catch(() => {
        // Autoplay restriction handled cleanly
      });
    }
  }, [paused, pinned.jobId, fallbackToSource, videoMode]);

  useEffect(() => {
    if (!contextOverlayEnabled) return;
    let active = true;
    void api
      .analysisContextualFeed(pinned.jobId)
      .then((res) => {
        if (active) setContextFeed(res);
      })
      .catch(() => {
        if (active) setContextFeed(null);
      });
    return () => {
      active = false;
    };
  }, [contextOverlayEnabled, pinned.jobId]);

  const src =
    videoMode === 'original' || fallbackToSource
      ? api.analysisSourceVideoUrl(pinned.jobId)
      : api.analysisAnnotatedVideoUrl(pinned.jobId);

  return (
    <>
      <video
        ref={videoRef}
        key={`${pinned.jobId}:${videoMode}:${fallbackToSource ? 'src' : 'ann'}`}
        className={mediaClassName}
        src={src}
        autoPlay={!paused}
        loop
        muted
        playsInline
        preload="metadata"
        onClick={onClick}
        onLoadedMetadata={(e) => {
          const el = e.currentTarget;
          if (el.videoWidth > 0 && el.videoHeight > 0) {
            setDims({ w: el.videoWidth, h: el.videoHeight });
            onDimensions(`video:${pinned.jobId}`, el.videoWidth, el.videoHeight);
          }
          if (pinned.seekSeconds && pinned.seekSeconds > 0 && Number.isFinite(el.duration) && el.duration > 0) {
            el.currentTime = Math.min(pinned.seekSeconds, Math.max(0, el.duration - 0.2));
          }
          if (!paused) {
            void el.play().catch(() => {});
          }
        }}
        onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
        onError={() => {
          if (!fallbackToSource && videoMode === 'analyzed') {
            setFallbackToSource(true);
          }
        }}
      />
      {contextOverlayEnabled && contextFeed ? (
        <ContextualVideoOverlay
          enabled={true}
          feed={contextFeed}
          currentTime={currentTime}
          videoWidth={dims.w || 1280}
          videoHeight={dims.h || 720}
          stageWidth={stageWidth}
          stageHeight={stageHeight}
          bottomClearancePx={10}
          compact={compact}
        />
      ) : null}
    </>
  );
}

export default function CameraWall({
  user,
  onNavigate,
  wallFullscreen = false,
  onToggleWallFullscreen,
}: CameraWallProps) {
  const userId = String(user?.id ?? 'anonymous');
  const canManageStreams = user?.role === 'admin' || user?.role === 'operator';
  const canReviewEvents = user?.role === 'admin' || user?.role === 'operator';
  const maskPlates = user?.role === 'viewer';

  // F01 Site/Area/Zone filters
  const [sites, setSites] = useState<SiteRecord[]>([]);
  const [areas, setAreas] = useState<SiteAreaRecord[]>([]);
  const [zones, setZones] = useState<SiteZoneRecord[]>([]);
  const [siteFilter, setSiteFilter] = useState('');
  const [areaFilter, setAreaFilter] = useState('');
  const [zoneFilter, setZoneFilter] = useState('');

  // F01 + F03 Wall cameras & capacity
  const [cameras, setCameras] = useState<WallCameraItem[]>([]);
  const [capacity, setCapacity] = useState<WallStreamCapacity | null>(null);
  const [loadingCameras, setLoadingCameras] = useState(true);
  const [wallError, setWallError] = useState('');
  const [wallNotice, setWallNotice] = useState('');

  // Layout state & personal saved layouts
  const [layout, setLayout] = useState<WallLayoutState>(() => {
    const storage = typeof window !== 'undefined' ? window.localStorage : null;
    return loadActiveWallLayout(storage, userId) ?? createDefaultLayout('4', 4);
  });
  const [customCountInput, setCustomCountInput] = useState('6');
  const [savedLayouts, setSavedLayouts] = useState<SavedWallLayoutEntry[]>(() =>
    loadSavedLayouts(typeof window !== 'undefined' ? window.localStorage : null, userId),
  );
  const [saveName, setSaveName] = useState('');
  const [showLayoutMenu, setShowLayoutMenu] = useState(false);
  const [focusedTileId, setFocusedTileId] = useState<string | null>(null);

  // Edit Mode (OFF by default -> seamless borderless edge-to-edge live video wall)
  const [editMode, setEditMode] = useState(false);
  const [selectedEditTileId, setSelectedEditTileId] = useState<string | null>(null);
  // Full-Screen fit mode: 'fit' (DEFAULT = 0% zoom, 0% crop, 100% of every camera feed visible) vs 'fill'
  const [fullscreenFitMode, setFullscreenFitMode] = useState<'fit' | 'fill'>('fit');
  // Live Contextual Video Information Overlay state (shared toggle preference with Video Analysis & LiveMonitor)
  const [contextOverlayEnabled, setContextOverlayEnabled] = useState<boolean>(() =>
    loadContextualOverlayEnabled(typeof window !== 'undefined' ? window.localStorage : null, true),
  );
  const [liveContextByCam, setLiveContextByCam] = useState<Record<string, LiveCameraContextState>>({});

  const toggleWallContextOverlay = useCallback(() => {
    setContextOverlayEnabled((prev) => {
      const next = !prev;
      persistContextualOverlayEnabled(typeof window !== 'undefined' ? window.localStorage : null, next);
      return next;
    });
  }, []);

  // Measured wall stage dimensions & live detected stream aspect ratios (landscape, 4:3, portrait corridor)
  const wallStageRef = useRef<HTMLDivElement | null>(null);
  const [wallWidth, setWallWidth] = useState<number>(1120);
  const [viewportBudgetH, setViewportBudgetH] = useState<number>(680);
  const [viewportSize, setViewportSize] = useState<{ width: number; height: number }>(() => ({
    width: typeof window !== 'undefined' ? window.innerWidth : 1280,
    height: typeof window !== 'undefined' ? window.innerHeight : 720,
  }));
  const [detectedCamRatios, setDetectedCamRatios] = useState<Record<string, number>>({});

  // Stream subscription coordination
  const coordinatorRef = useRef(new StreamSubscriptionCoordinator(4));
  const [activatedCameras, setActivatedCameras] = useState<Record<string, boolean>>({});
  const [pausedCameras, setPausedCameras] = useState<Record<string, boolean>>({});
  const [streamCacheKeys, setStreamCacheKeys] = useState<Record<string, number>>({});
  const [streamErrors, setStreamErrors] = useState<Record<string, string>>({});

  // Drag resize tracking
  const gridRef = useRef<HTMLDivElement | null>(null);
  const dragResizeRef = useRef<{
    tileId: string;
    startX: number;
    startY: number;
    startCol: number;
    startRow: number;
  } | null>(null);

  // Priority sidebar state
  const [priorityItems, setPriorityItems] = useState<PriorityEventCardItem[]>([]);
  const [priorityDisclaimer, setPriorityDisclaimer] = useState(
    'Explainable operator-attention recommendation based on recorded event metadata. Not proof of danger or a verified threat.',
  );
  const [priorityLoading, setPriorityLoading] = useState(true);
  const [priorityError, setPriorityError] = useState('');
  const [prioritySeverity, setPrioritySeverity] = useState('');
  const [includeClosed, setIncludeClosed] = useState(false);
  const [dismissedEventIds, setDismissedEventIds] = useState<Record<string, boolean>>({});
  const [failedPriorityThumbs, setFailedPriorityThumbs] = useState<Record<string, boolean>>({});
  const [draggingPriority, setDraggingPriority] = useState<PriorityDragPayload | null>(null);
  const [dragOverTileId, setDragOverTileId] = useState<string | null>(null);
  const [pinnedVideoModes, setPinnedVideoModes] = useState<Record<string, 'analyzed' | 'original'>>({});
  const [pinnedVideosPaused, setPinnedVideosPaused] = useState<Record<string, boolean>>({});

  // F02 Event Inspector modal state
  const [inspectEventId, setInspectEventId] = useState<string | null>(null);
  const [inspectDetail, setInspectDetail] = useState<EventDetailResponse | null>(null);
  const [inspectLoading, setInspectLoading] = useState(false);
  const [reviewAction, setReviewAction] = useState<'ACKNOWLEDGE' | 'CONFIRM' | 'REJECT' | 'MARK_UNCERTAIN' | 'CLOSE'>('ACKNOWLEDGE');
  const [reviewNotes, setReviewNotes] = useState('');
  const [reviewBusy, setReviewBusy] = useState(false);

  // Reload saved and active layouts if active user changes
  useEffect(() => {
    const storage = typeof window !== 'undefined' ? window.localStorage : null;
    setSavedLayouts(loadSavedLayouts(storage, userId));
    const restored = loadActiveWallLayout(storage, userId);
    if (restored) {
      setLayout(restored);
    }
  }, [userId]);

  // Persist active wall layout non-sensitively per user
  useEffect(() => {
    saveActiveWallLayout(typeof window !== 'undefined' ? window.localStorage : null, userId, layout);
  }, [userId, layout]);

  // Measure live wall stage width & full viewport dimensions dynamically
  useEffect(() => {
    const updateH = () => {
      if (typeof window !== 'undefined') {
        setViewportBudgetH(Math.max(420, window.innerHeight - 175));
        setViewportSize({ width: window.innerWidth, height: window.innerHeight });
      }
    };
    updateH();
    if (typeof window !== 'undefined') {
      window.addEventListener('resize', updateH);
    }
    const el = wallStageRef.current;
    let ro: ResizeObserver | null = null;
    if (el && typeof ResizeObserver !== 'undefined') {
      const syncW = () => {
        const w = Math.floor(el.getBoundingClientRect().width);
        if (w > 120) setWallWidth(w);
      };
      syncW();
      ro = new ResizeObserver(syncW);
      ro.observe(el);
    }
    return () => {
      if (typeof window !== 'undefined') {
        window.removeEventListener('resize', updateH);
      }
      if (ro) ro.disconnect();
    };
  }, [editMode, layout.sidebarOpen, showLayoutMenu, wallFullscreen]);

  // Entering Full-Screen Wall Mode automatically exits Edit Mode and blurs active button so Space works immediately
  useEffect(() => {
    if (wallFullscreen) {
      setEditMode(false);
      setSelectedEditTileId(null);
      setShowLayoutMenu(false);
      if (typeof document !== 'undefined' && document.activeElement instanceof HTMLElement) {
        document.activeElement.blur();
      }
    }
  }, [wallFullscreen]);

  // Escape exits Focus Mode or Edit Mode cleanly
  useEffect(() => {
    if (!editMode && !focusedTileId) return;
    const onKey = (e: KeyboardEvent) => {
      if (
        e.target instanceof HTMLInputElement ||
        e.target instanceof HTMLTextAreaElement ||
        e.target instanceof HTMLSelectElement
      ) {
        return;
      }
      if (e.key === 'Escape') {
        if (focusedTileId) {
          setFocusedTileId(null);
        } else if (editMode) {
          setEditMode(false);
          setSelectedEditTileId(null);
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [editMode, focusedTileId]);

  const handleStreamDimensions = useCallback((cameraId: string, w: number, h: number) => {
    const ratio = resolveSafeAspectRatio(w, h);
    setDetectedCamRatios((prev) => {
      if (!aspectRatioChangedSignificantly(prev[cameraId], ratio)) return prev;
      return { ...prev, [cameraId]: ratio };
    });
  }, []);

  const handleAutoFillCameras = useCallback(() => {
    if (cameras.length === 0) return;
    setLayout((prev) => {
      let next = prev;
      const toAdd = cameras.slice(0, Math.min(prev.tiles.length, 6));
      for (const cam of toAdd) {
        next = addCameraToFirstOpenTile(
          next,
          cam.id,
          cam.preferred_monitoring_profile ?? 'substream',
        ).layout;
      }
      return next;
    });
  }, [cameras]);

  // Load F01 sites
  useEffect(() => {
    void api
      .sites({ status: 'ACTIVE', limit: 100, offset: 0 })
      .then((res) => setSites(res.items))
      .catch(() => setSites([]));
  }, []);

  // Load site areas & zones when siteFilter changes
  useEffect(() => {
    setAreaFilter('');
    setZoneFilter('');
    if (!siteFilter) {
      setAreas([]);
      setZones([]);
      return;
    }
    void Promise.all([
      api.siteAreas({ site_id: siteFilter, status: 'ACTIVE', limit: 100, offset: 0 }),
      api.siteZones({ site_id: siteFilter, status: 'ACTIVE', limit: 100, offset: 0 }),
    ])
      .then(([aRes, zRes]) => {
        setAreas(aRes.items);
        setZones(zRes.items);
      })
      .catch(() => {
        setAreas([]);
        setZones([]);
      });
  }, [siteFilter]);

  const loadCamerasAndCapacity = useCallback(async () => {
    setLoadingCameras(true);
    setWallError('');
    try {
      const [camRes, capRes] = await Promise.all([
        api.wallCameras({
          site_id: siteFilter || undefined,
          area_id: areaFilter || undefined,
          zone_id: zoneFilter || undefined,
          status: 'ACTIVE',
          limit: 150,
        }),
        api.wallStreamsStatus(),
      ]);
      setCameras(camRes.items);
      setCapacity(capRes);
      coordinatorRef.current.setMaxStreams(capRes.max_active_preview_streams);
    } catch (cause) {
      setWallError(cause instanceof Error ? cause.message : 'Could not load camera wall inventory.');
    } finally {
      setLoadingCameras(false);
    }
  }, [siteFilter, areaFilter, zoneFilter]);

  useEffect(() => {
    void loadCamerasAndCapacity();
  }, [loadCamerasAndCapacity]);

  // Load F02 explainable priority events (bounded polling with visibility guard & error backoff)
  const loadPriorityEvents = useCallback(async () => {
    setPriorityError('');
    try {
      const res = await api.wallPriorityEvents({
        site_id: siteFilter || undefined,
        area_id: areaFilter || undefined,
        zone_id: zoneFilter || undefined,
        severity: prioritySeverity || undefined,
        include_closed: includeClosed,
        limit: 30,
      });
      setPriorityItems(res.items);
      if (res.disclaimer) setPriorityDisclaimer(res.disclaimer);
    } catch (cause) {
      setPriorityError(cause instanceof Error ? cause.message : 'Priority feed unavailable.');
    } finally {
      setPriorityLoading(false);
    }
  }, [siteFilter, areaFilter, zoneFilter, prioritySeverity, includeClosed]);

  useEffect(() => {
    let active = true;
    let timerId: number | null = null;
    let backoffMs = 5000;

    const tick = async () => {
      if (!active) return;
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
        timerId = window.setTimeout(() => void tick(), 5000);
        return;
      }
      try {
        await loadPriorityEvents();
        backoffMs = 5000;
      } catch {
        backoffMs = Math.min(30000, backoffMs * 2);
      }
      if (active) {
        timerId = window.setTimeout(() => void tick(), backoffMs);
      }
    };

    void tick();

    // Reuse existing WebSocket notifications (authenticated via HttpOnly session cookie)
    let ws: WebSocket | null = null;
    try {
      ws = new WebSocket(socketUrl());
      ws.onmessage = (ev) => {
          try {
            const payload = JSON.parse(String(ev.data)) as Record<string, unknown>;
            if (payload.type === 'event' && active) {
              void loadPriorityEvents();
              const evCam = payload.camera_id ? String(payload.camera_id) : '';
              if (evCam) {
                setLiveContextByCam((prev) => {
                  const base =
                    prev[evCam] ??
                    createLiveCameraContextState(
                      evCam,
                      typeof payload.camera_name === 'string' ? payload.camera_name : '',
                    );
                  return {
                    ...prev,
                    [evCam]: ingestLiveAlertEvent(base, {
                      title: typeof payload.title === 'string' ? payload.title : undefined,
                      event_type: typeof payload.event_type === 'string' ? payload.event_type : undefined,
                      severity: typeof payload.severity === 'string' ? payload.severity : undefined,
                      explanation: typeof payload.explanation === 'string' ? payload.explanation : undefined,
                    }),
                  };
                });
              }
            } else if (payload.type === 'detection.update' && active && payload.camera_id) {
              const cid = String(payload.camera_id);
              const dets = Array.isArray(payload.detections)
                ? (payload.detections as LiveDetectionInput[])
                : [];
              setLiveContextByCam((prev) => {
                const base =
                  prev[cid] ??
                  createLiveCameraContextState(
                    cid,
                    typeof payload.camera_name === 'string' ? payload.camera_name : '',
                  );
                return {
                  ...prev,
                  [cid]: ingestLiveDetectionFrame(
                    base,
                    {
                      camera_id: cid,
                      camera_name: typeof payload.camera_name === 'string' ? payload.camera_name : undefined,
                      detections: dets,
                      frame_width: typeof payload.frame_width === 'number' ? payload.frame_width : undefined,
                      frame_height: typeof payload.frame_height === 'number' ? payload.frame_height : undefined,
                      timestamp: typeof payload.timestamp === 'string' ? payload.timestamp : undefined,
                    },
                    { maskPlates },
                  ),
                };
              });
            }
          } catch {
            // ignore non-JSON frames
          }
        };
    } catch {
      ws = null;
    }

    return () => {
      active = false;
      if (timerId !== null) window.clearTimeout(timerId);
      if (ws) ws.close();
    };
  }, [loadPriorityEvents, maskPlates]);

  // Release all UI-owned preview stream subscriptions cleanly when navigating away
  useEffect(() => {
    const coord = coordinatorRef.current;
    return () => {
      const toRelease = coord.releaseAll();
      if (canManageStreams && toRelease.length > 0) {
        void api
          .releaseWallStreams(
            toRelease.map((p) => ({
              camera_inventory_id: p.cameraInventoryId,
              profile: p.profile,
            })),
          )
          .catch(() => {
            // Backend 30s idle auto-stop remains the final safety net.
          });
      }
    };
  }, [canManageStreams]);

  const camerasById = useMemo(() => {
    const map = new Map<string, WallCameraItem>();
    for (const c of cameras) map.set(c.id, c);
    return map;
  }, [cameras]);

  // Compute deterministic stream allocation across tiles respecting max_active_preview_streams
  const allocation = useMemo(() => {
    const candidates: StreamAllocationCandidate[] = [];
    for (const tile of layout.tiles) {
      if (!tile.cameraInventoryId) continue;
      const cam = camerasById.get(tile.cameraInventoryId);
      if (!cam) continue;
      const effectiveProfile: StreamProfileName =
        tile.preferredProfile === 'main' && cam.has_main_profile
          ? 'main'
          : cam.has_substream_profile
            ? 'substream'
            : cam.has_main_profile
              ? 'main'
              : 'substream';
      candidates.push({
        cameraInventoryId: cam.id,
        profile: effectiveProfile,
        consumerId: `wall:${tile.tileId}`,
        priority: focusedTileId === tile.tileId ? 'focus' : 'wall',
        previewAvailable: cam.preview_available,
        userActivated: Boolean(activatedCameras[cam.id]),
        userPaused: Boolean(pausedCameras[cam.id]),
        connectionState: cam.connection_state,
      });
    }
    return computeStreamAllocationPlan(
      candidates,
      capacity?.max_active_preview_streams ?? 4,
    );
  }, [layout.tiles, camerasById, focusedTileId, activatedCameras, pausedCameras, capacity]);

  // Activate or pause a camera stream using F03 StreamSessionManager via coordinator
  const handleActivateStream = async (cam: WallCameraItem, tile: WallTileConfig) => {
    if (!canManageStreams) {
      setWallError('Viewer role cannot start new backend RTSP sessions; viewing already-active previews is supported.');
      return;
    }
    const profile: StreamProfileName =
      tile.preferredProfile === 'main' && cam.has_main_profile
        ? 'main'
        : cam.has_substream_profile
          ? 'substream'
          : 'main';

    const sub = coordinatorRef.current.subscribe(`wall:${tile.tileId}`, cam.id, profile);
    if (!sub.granted) {
      setWallError(
        `Stream capacity limit reached (${coordinatorRef.current.activeSessionCount()}/${coordinatorRef.current.getMaxStreams()}). Pause another camera tile first.`,
      );
      return;
    }
    setWallError('');
    setStreamErrors((prev) => ({ ...prev, [cam.id]: '' }));
    setPausedCameras((prev) => ({ ...prev, [cam.id]: false }));
    setActivatedCameras((prev) => ({ ...prev, [cam.id]: true }));
    if (sub.needsBackendStart) {
      try {
        await api.startCameraPreview(cam.id, profile);
        setStreamCacheKeys((prev) => ({ ...prev, [cam.id]: Date.now() }));
        const cap = await api.wallStreamsStatus();
        setCapacity(cap);
      } catch (cause) {
        coordinatorRef.current.unsubscribe(`wall:${tile.tileId}`, cam.id, profile);
        setActivatedCameras((prev) => ({ ...prev, [cam.id]: false }));
        const msg = cause instanceof Error ? cause.message : 'Could not open RTSP preview.';
        setStreamErrors((prev) => ({ ...prev, [cam.id]: msg }));
      }
    } else {
      setStreamCacheKeys((prev) => ({ ...prev, [cam.id]: Date.now() }));
    }
  };

  const handlePauseStream = async (cam: WallCameraItem, tile: WallTileConfig) => {
    const profile: StreamProfileName =
      tile.preferredProfile === 'main' && cam.has_main_profile
        ? 'main'
        : cam.has_substream_profile
          ? 'substream'
          : 'main';
    setPausedCameras((prev) => ({ ...prev, [cam.id]: true }));
    setActivatedCameras((prev) => ({ ...prev, [cam.id]: false }));
    const unsub = coordinatorRef.current.unsubscribe(`wall:${tile.tileId}`, cam.id, profile);
    if (canManageStreams && unsub.needsBackendStop) {
      try {
        await api.releaseWallStreams([{ camera_inventory_id: cam.id, profile }]);
        setCapacity(await api.wallStreamsStatus());
      } catch {
        // non-fatal; backend idle timer cleans up
      }
    }
  };

  const handleSwitchProfile = async (cam: WallCameraItem, tile: WallTileConfig, nextProfile: StreamProfileName) => {
    if (tile.preferredProfile === nextProfile) return;
    const wasActive = Boolean(activatedCameras[cam.id]);
    if (wasActive) {
      await handlePauseStream(cam, tile);
    }
    const updated = assignCameraToTile(layout, tile.tileId, cam.id, nextProfile);
    setLayout(updated);
    if (wasActive) {
      const nextTile = updated.tiles.find((t) => t.tileId === tile.tileId);
      if (nextTile) {
        await handleActivateStream(cam, nextTile);
      }
    }
  };

  const handleRemoveTileCamera = async (tile: WallTileConfig) => {
    if (tile.cameraInventoryId) {
      const cam = camerasById.get(tile.cameraInventoryId);
      if (cam && activatedCameras[cam.id]) {
        await handlePauseStream(cam, tile);
      }
    }
    setLayout((prev) => removeTileCamera(prev, tile.tileId));
    if (focusedTileId === tile.tileId) setFocusedTileId(null);
  };

  // Drag-resize handlers (keeps React tile key stable — zero stream restarts!)
  const startDragResize = (tile: WallTileConfig, e: ReactPointerEvent<HTMLButtonElement>) => {
    e.preventDefault();
    dragResizeRef.current = {
      tileId: tile.tileId,
      startX: e.clientX,
      startY: e.clientY,
      startCol: tile.colSpan,
      startRow: tile.rowSpan,
    };

    const onMove = (ev: PointerEvent) => {
      const drag = dragResizeRef.current;
      if (!drag) return;
      const rect = gridRef.current?.getBoundingClientRect();
      const colWidth = rect ? Math.max(140, rect.width / layout.columns) : 260;
      const rowHeight = 220;
      const deltaCols = Math.round((ev.clientX - drag.startX) / colWidth);
      const deltaRows = Math.round((ev.clientY - drag.startY) / rowHeight);
      const nextCol = Math.max(1, Math.min(layout.columns, drag.startCol + deltaCols));
      const nextRow = Math.max(1, Math.min(MAX_ROW_SPAN, drag.startRow + deltaRows));
      setLayout((prev) => resizeTile(prev, drag.tileId, nextCol, nextRow));
    };

    const onUp = () => {
      dragResizeRef.current = null;
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };

    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  };

  const handlePresetChange = (preset: LayoutPresetKey) => {
    setFocusedTileId(null);
    const customN = clampTileCount(Number(customCountInput) || 6);
    setLayout((prev) => applyPresetToLayout(prev, preset, preset === 'custom' ? customN : undefined));
  };

  const handleSaveLayout = () => {
    const label = saveName.trim() || layout.name;
    const nextSaved = savePersonalLayout(
      typeof window !== 'undefined' ? window.localStorage : null,
      userId,
      label,
      layout,
    );
    setSavedLayouts(nextSaved);
    setSaveName('');
    setWallNotice(`Saved personal layout "${label}".`);
  };

  const handleRestoreLayout = (entry: SavedWallLayoutEntry) => {
    const activeIds = new Set(cameras.map((c) => c.id));
    const { layout: reconciled, missingCameraIds } = reconcileLayoutWithInventory(
      entry.layout,
      activeIds,
    );
    setLayout(reconciled);
    setFocusedTileId(null);
    setShowLayoutMenu(false);
    if (missingCameraIds.length > 0) {
      setWallNotice(
        `Restored "${entry.name}". ${missingCameraIds.length} archived or removed camera slot(s) were cleared safely.`,
      );
    } else {
      setWallNotice(`Restored personal layout "${entry.name}".`);
    }
  };

  // Drop a priority alert (live camera OR critical analyzed video) directly onto any wall cube
  const handleDropPriorityOnTile = useCallback(
    async (tileId: string, payload: PriorityDragPayload) => {
      const targetIdx = layout.tiles.findIndex((t) => t.tileId === tileId);
      const cubeLabel = targetIdx >= 0 ? `Cube ${targetIdx + 1}` : 'wall cube';
      const existingTile = targetIdx >= 0 ? layout.tiles[targetIdx] : null;

      // Case 1: Linked to a registered F01 camera -> assign live camera without disturbing other tiles
      if (payload.cameraInventoryId && camerasById.has(payload.cameraInventoryId)) {
        const cam = camerasById.get(payload.cameraInventoryId)!;
        if (existingTile?.cameraInventoryId && existingTile.cameraInventoryId !== cam.id) {
          const oldCam = camerasById.get(existingTile.cameraInventoryId);
          if (oldCam && activatedCameras[oldCam.id]) {
            await handlePauseStream(oldCam, existingTile);
          }
        }
        setLayout((prev) =>
          assignCameraToTile(prev, tileId, cam.id, cam.preferred_monitoring_profile ?? 'substream'),
        );
        setWallNotice(`Assigned camera "${cam.code} · ${cam.name}" to ${cubeLabel}.`);
        notify(`Assigned "${cam.name}" to ${cubeLabel}.`, 'success', { durationMs: 2200 });
        return;
      }

      // Case 2: Linked to a critical analyzed video -> pin directly into the target cube
      if (payload.jobId) {
        if (existingTile?.cameraInventoryId) {
          const oldCam = camerasById.get(existingTile.cameraInventoryId);
          if (oldCam && activatedCameras[oldCam.id]) {
            await handlePauseStream(oldCam, existingTile);
          }
        }
        setLayout((prev) =>
          assignVideoToTile(prev, tileId, {
            jobId: payload.jobId!,
            title: payload.title,
            eventId: payload.eventId,
            seekSeconds: payload.seekSeconds,
            severity: payload.severity,
          }),
        );
        setPinnedVideosPaused((prev) => ({ ...prev, [tileId]: false }));
        setWallNotice(`Assigned critical video "${payload.title}" to ${cubeLabel}.`);
        notify(`Assigned critical video to ${cubeLabel}.`, 'success', { durationMs: 2200 });
        return;
      }

      setWallNotice('This alert has no linked camera or video; opening Event Inspector.');
      void openEventInspector(payload.eventId);
    },
    [layout.tiles, camerasById, activatedCameras],
  );

  // Focus a camera or pin a critical video from a Priority Event card
  const handleFocusFromPriority = (card: PriorityEventCardItem) => {
    if (card.camera_inventory_id && camerasById.has(card.camera_inventory_id)) {
      const cam = camerasById.get(card.camera_inventory_id);
      const pref = cam?.preferred_monitoring_profile ?? 'substream';
      const { layout: nextLayout, targetTileId } = addCameraToFirstOpenTile(
        layout,
        card.camera_inventory_id,
        pref,
      );
      setLayout(nextLayout);
      setFocusedTileId(targetTileId);
      setWallNotice(
        `Focused ${card.camera_code ?? card.camera_name ?? 'camera'} from priority item "${card.title}".`,
      );
      return;
    }
    if (card.job_id) {
      const { layout: nextLayout, targetTileId } = addVideoToFirstOpenTile(layout, {
        jobId: card.job_id,
        title: card.title,
        eventId: card.event_id,
        seekSeconds: card.start_timestamp_s ?? 0,
        severity: card.severity,
      });
      setLayout(nextLayout);
      setPinnedVideosPaused((prev) => ({ ...prev, [targetTileId]: false }));
      setWallNotice(`Loaded critical video "${card.title}" onto the wall.`);
      return;
    }
    setWallNotice('This event is not linked to a registered camera or video; opening Event Inspector instead.');
    void openEventInspector(card.event_id);
  };

  const openEventInspector = async (eventId: string) => {
    setInspectEventId(eventId);
    setInspectDetail(null);
    setInspectLoading(true);
    setReviewNotes('');
    try {
      setInspectDetail(await api.eventDetail(eventId, { detections_limit: 20, detections_offset: 0 }));
    } catch (cause) {
      setPriorityError(cause instanceof Error ? cause.message : 'Could not load event details.');
    } finally {
      setInspectLoading(false);
    }
  };

  const handleSubmitReview = async () => {
    if (!inspectEventId || !canReviewEvents) return;
    setReviewBusy(true);
    try {
      await api.addEventReview(inspectEventId, {
        action: reviewAction,
        notes: reviewNotes.trim() || undefined,
      });
      setInspectDetail(await api.eventDetail(inspectEventId, { detections_limit: 20, detections_offset: 0 }));
      setReviewNotes('');
      await loadPriorityEvents();
      setWallNotice(`Recorded ${reviewAction} review on event (original AI prediction preserved).`);
    } catch (cause) {
      setPriorityError(cause instanceof Error ? cause.message : 'Review action failed.');
    } finally {
      setReviewBusy(false);
    }
  };

  const visiblePriorityCards = useMemo(
    () => priorityItems.filter((item) => !dismissedEventIds[item.event_id]),
    [priorityItems, dismissedEventIds],
  );

  const visibleTiles = useMemo(() => {
    if (!focusedTileId) return layout.tiles;
    const focused = layout.tiles.find((t) => t.tileId === focusedTileId);
    return focused ? [focused] : layout.tiles;
  }, [layout.tiles, focusedTileId]);

  const populatedVisibleTiles = useMemo(
    () =>
      visibleTiles.filter(
        (t) =>
          Boolean(t.cameraInventoryId && camerasById.has(t.cameraInventoryId)) ||
          Boolean(t.pinnedVideo?.jobId),
      ),
    [visibleTiles, camerasById],
  );

  const openEmptyTiles = useMemo(
    () =>
      layout.tiles.filter(
        (t) =>
          !(t.cameraInventoryId && camerasById.has(t.cameraInventoryId)) &&
          !t.pinnedVideo?.jobId,
      ),
    [layout.tiles, camerasById],
  );

  const seamlessCamInputs = useMemo(
    () =>
      populatedVisibleTiles.map((tile) => {
        const mediaKey = tile.cameraInventoryId
          ? tile.cameraInventoryId
          : tile.pinnedVideo
            ? `video:${tile.pinnedVideo.jobId}`
            : '';
        const runtimeRatio = mediaKey ? detectedCamRatios[mediaKey] : undefined;
        return {
          id: tile.tileId,
          aspectRatio: runtimeRatio ?? null,
          emphasis: tile.colSpan >= 2 ? 1.6 : 1,
        };
      }),
    [populatedVisibleTiles, detectedCamRatios],
  );

  const seamlessWallLayout = useMemo(
    () =>
      computeSeamlessWallRows(seamlessCamInputs, wallWidth, {
        desiredTiles: populatedVisibleTiles.length || 1,
        preferredColumns: focusedTileId ? 1 : layout.columns,
        availableHeight: viewportBudgetH,
        gapPx: 0,
      }),
    [seamlessCamInputs, wallWidth, populatedVisibleTiles.length, focusedTileId, layout.columns, viewportBudgetH],
  );

  const seamlessCamRects = useMemo(
    () => flattenSeamlessRowsToRects(seamlessWallLayout, 0),
    [seamlessWallLayout],
  );

  const fullscreenCamMosaic = useMemo(
    () =>
      wallFullscreen
        ? fullscreenFitMode === 'fill'
          ? computeFullscreenCoverageLayout(seamlessCamInputs, viewportSize.width, viewportSize.height)
          : computeFullscreenUncroppedLayout(seamlessCamInputs, viewportSize.width, viewportSize.height)
        : null,
    [wallFullscreen, fullscreenFitMode, seamlessCamInputs, viewportSize.width, viewportSize.height],
  );

  const fullscreenCamTilesById = useMemo(() => {
    const map = new Map<string, FullscreenMosaicTile>();
    if (fullscreenCamMosaic) {
      for (const t of fullscreenCamMosaic.tiles) map.set(t.id, t);
    }
    return map;
  }, [fullscreenCamMosaic]);

  const activeCount = allocation.activeSessionKeys.length;
  const maxStreams = capacity?.max_active_preview_streams ?? 4;
  const hasPlayingPinnedVideo = useMemo(
    () =>
      populatedVisibleTiles.some(
        (t) => Boolean(t.pinnedVideo?.jobId) && !pinnedVideosPaused[t.tileId],
      ),
    [populatedVisibleTiles, pinnedVideosPaused],
  );

  const handleToggleAllWallPlayback = useCallback(async () => {
    const pinnedTiles = populatedVisibleTiles.filter((t) => Boolean(t.pinnedVideo?.jobId));
    if (activeCount > 0 || hasPlayingPinnedVideo) {
      for (const tile of populatedVisibleTiles) {
        const cam = tile.cameraInventoryId ? camerasById.get(tile.cameraInventoryId) : null;
        if (cam && activatedCameras[cam.id]) {
          await handlePauseStream(cam, tile);
        }
      }
      if (pinnedTiles.length > 0) {
        setPinnedVideosPaused((prev) => {
          const next = { ...prev };
          for (const t of pinnedTiles) next[t.tileId] = true;
          return next;
        });
      }
      notify('Paused all live monitoring streams and videos', 'info', { durationMs: 1600 });
      return;
    }
    let started = 0;
    if (pinnedTiles.length > 0) {
      setPinnedVideosPaused((prev) => {
        const next = { ...prev };
        for (const t of pinnedTiles) next[t.tileId] = false;
        return next;
      });
      started += pinnedTiles.length;
    }
    if (canManageStreams) {
      let camStarted = 0;
      for (const tile of populatedVisibleTiles) {
        if (camStarted >= maxStreams) break;
        const cam = tile.cameraInventoryId ? camerasById.get(tile.cameraInventoryId) : null;
        if (cam && cam.preview_available) {
          await handleActivateStream(cam, tile);
          camStarted += 1;
        }
      }
      started += camStarted;
    }
    if (started > 0) {
      notify(`Resumed ${started} live monitoring stream(s)/video(s)`, 'info', { durationMs: 1600 });
    }
  }, [activeCount, hasPlayingPinnedVideo, populatedVisibleTiles, camerasById, activatedCameras, canManageStreams, maxStreams]);

  // Keyboard shortcuts on Live Camera Wall:
  // Space / P: Play All / Pause All (works in both Normal View and Full-Screen!)
  // Z (Full-Screen): Full Frame / Fill Zoom, I: Contextual Overlay toggle
  const camPlayActionRef = useRef(handleToggleAllWallPlayback);
  camPlayActionRef.current = handleToggleAllWallPlayback;

  useEffect(() => {
    if (inspectEventId) return;
    const onKeyDown = (e: KeyboardEvent) => {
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
      if (e.key === ' ' || lower === 'p') {
        // Don't hijack Space when a focused button/link intends to click itself in normal view
        if (!wallFullscreen && e.key === ' ' && e.target instanceof HTMLButtonElement) {
          return;
        }
        if (populatedVisibleTiles.length > 0) {
          e.preventDefault();
          void camPlayActionRef.current();
        }
      } else if (wallFullscreen && lower === 'z') {
        e.preventDefault();
        setFullscreenFitMode((c) => {
          const next = c === 'fit' ? 'fill' : 'fit';
          notify(
            next === 'fit' ? 'Full Frame mode (0% crop, entire stream visible)' : 'Zoom to Fill screen mode',
            'info',
            { durationMs: 1800 },
          );
          return next;
        });
      } else if (wallFullscreen && lower === 'i') {
        e.preventDefault();
        toggleWallContextOverlay();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [wallFullscreen, inspectEventId, toggleWallContextOverlay, populatedVisibleTiles.length]);

  type WallTab = 'wall' | 'live' | 'layouts';
  const activeWallTab: WallTab = showLayoutMenu ? 'layouts' : 'wall';
  const wallTabs: SubTab<WallTab>[] = [
    { id: 'wall', label: 'Multi-Camera Wall', icon: LayoutGrid, badge: layout.tiles.length },
    { id: 'live', label: 'Single-Camera AI', icon: Radio },
    { id: 'layouts', label: 'Saved Layouts', icon: Save, badge: savedLayouts.length },
  ];

  return (
    <div className="view f04-wall-page">
      <SecondaryHeader<WallTab>
        tabs={wallTabs}
        activeTab={activeWallTab}
        onTabChange={(next) => {
          if (next === 'live') {
            onNavigate('live');
            return;
          }
          setShowLayoutMenu(next === 'layouts');
        }}
        actions={
          <>
            <StatusBadge tone={activeCount >= maxStreams ? 'warn' : 'good'}>
              Streams: {activeCount}/{maxStreams}
            </StatusBadge>
            <button
              type="button"
              className={`btn btn-sm ${activeCount > 0 || hasPlayingPinnedVideo ? 'btn-secondary' : 'btn-primary'}`}
              disabled={populatedVisibleTiles.length === 0}
              onClick={() => void handleToggleAllWallPlayback()}
              title="Play or pause all active wall streams and videos (Shortcut: Space or P)"
            >
              {activeCount > 0 || hasPlayingPinnedVideo ? <Pause size={14} /> : <Play size={14} />}
              {activeCount > 0 || hasPlayingPinnedVideo ? 'Pause All' : 'Play All'}
            </button>
            <button
              type="button"
              className={`btn btn-sm ${contextOverlayEnabled ? 'btn-primary' : 'btn-secondary'}`}
              aria-pressed={contextOverlayEnabled}
              onClick={toggleWallContextOverlay}
              title="Toggle real-time Contextual Video Information Overlay on live camera feeds"
            >
              <MessageSquareText size={14} />
              {contextOverlayEnabled ? 'Context: On' : 'Context: Off'}
            </button>
            <button
              type="button"
              className={`btn btn-sm ${editMode ? 'btn-primary' : 'btn-secondary'}`}
              aria-pressed={editMode}
              onClick={() => {
                setEditMode((v) => {
                  const next = !v;
                  if (!next) setSelectedEditTileId(null);
                  return next;
                });
              }}
              title={
                editMode
                  ? 'Exit Edit Mode and return to seamless borderless live wall (Esc)'
                  : 'Show tile borders, camera assignment, layout presets, and resize/reorder controls'
              }
            >
              {editMode ? <Check size={14} /> : <Pencil size={14} />}
              {editMode ? 'Done Editing' : 'Edit Layout'}
            </button>
            {onToggleWallFullscreen ? (
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={onToggleWallFullscreen}
                title="Hide sidebar & topbars so live streams fill the entire screen with zero black space (Shortcut: F)"
              >
                <Maximize2 size={14} /> Full Screen (F)
              </button>
            ) : null}
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              aria-expanded={layout.sidebarOpen}
              aria-controls="f04-priority-sidebar"
              onClick={() => setLayout((prev) => ({ ...prev, sidebarOpen: !prev.sidebarOpen }))}
            >
              {layout.sidebarOpen ? <PanelRightClose size={14} /> : <PanelRightOpen size={14} />}
              Priority ({visiblePriorityCards.length})
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              aria-label="Refresh cameras and priority feed"
              onClick={() => {
                void loadCamerasAndCapacity();
                void loadPriorityEvents();
              }}
            >
              <RefreshCw size={14} className={loadingCameras ? 'spin' : ''} /> Refresh
            </button>
          </>
        }
      />

      {!wallFullscreen && wallNotice ? <Notice kind="success">{wallNotice}</Notice> : null}
      {!wallFullscreen && wallError ? <Notice kind="error">{wallError}</Notice> : null}

      {/* Top Workspace Control Bar — Visible in Edit Mode to maximize seamless live wall space */}
      {!wallFullscreen && editMode ? (
      <div className="panel f04-toolbar">
        <div className="f04-toolbar-group">
          <select
            aria-label="Filter by site"
            value={siteFilter}
            onChange={(e) => setSiteFilter(e.target.value)}
          >
            <option value="">All sites</option>
            {sites.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name} ({s.code})
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by area"
            value={areaFilter}
            onChange={(e) => setAreaFilter(e.target.value)}
            disabled={!siteFilter}
          >
            <option value="">All areas</option>
            {areas.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by zone"
            value={zoneFilter}
            onChange={(e) => setZoneFilter(e.target.value)}
            disabled={!siteFilter}
          >
            <option value="">All zones</option>
            {zones.map((z) => (
              <option key={z.id} value={z.id}>
                {z.name}
              </option>
            ))}
          </select>
        </div>

        <div className="f04-toolbar-group" role="group" aria-label="Wall layout presets">
          {(['1', '4', '6', '9'] as LayoutPresetKey[]).map((preset) => (
            <button
              key={preset}
              type="button"
              className={`button button-sm ${layout.preset === preset ? 'button-primary' : 'button-secondary'}`}
              onClick={() => handlePresetChange(preset)}
            >
              <LayoutGrid size={13} /> {preset}
            </button>
          ))}
          <div className="f04-custom-count">
            <input
              type="number"
              aria-label="Custom logical tile count"
              min={1}
              max={MAX_LOGICAL_TILES}
              value={customCountInput}
              onChange={(e) => setCustomCountInput(e.target.value)}
            />
            <button
              type="button"
              className={`button button-sm ${layout.preset === 'custom' ? 'button-primary' : 'button-secondary'}`}
              onClick={() => handlePresetChange('custom')}
            >
              Custom
            </button>
          </div>
        </div>
      </div>
      ) : null}

      {/* Personal Layout Save / Restore Drawer */}
      {!wallFullscreen && showLayoutMenu ? (
        <div className="panel f04-saved-layouts">
          <div className="f04-toolbar-group">
            <input
              value={saveName}
              onChange={(e) => setSaveName(e.target.value)}
              placeholder="Name this personal layout (e.g. Gate + Dock)"
              maxLength={80}
            />
            <button type="button" className="button button-primary" onClick={handleSaveLayout}>
              <Save size={13} /> Save current layout
            </button>
            <span className="f03-muted">
              Saved locally for your account on this browser.
            </span>
          </div>
          {savedLayouts.length > 0 ? (
            <div className="f04-saved-list">
              {savedLayouts.map((entry) => (
                <div key={entry.id} className="f04-saved-chip">
                  <button
                    type="button"
                    className="text-button"
                    onClick={() => handleRestoreLayout(entry)}
                  >
                    {entry.name} ({entry.layout.tiles.length} tiles)
                  </button>
                  <button
                    type="button"
                    className="icon-button"
                    aria-label={`Delete layout ${entry.name}`}
                    onClick={() =>
                      setSavedLayouts(
                        deletePersonalLayout(
                          typeof window !== 'undefined' ? window.localStorage : null,
                          userId,
                          entry.id,
                        ),
                      )
                    }
                  >
                    <Trash2 size={12} />
                  </button>
                </div>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Main Split Workspace: Camera Wall + Collapsible Priority Sidebar */}
      <div className={`f04-workspace ${!wallFullscreen && layout.sidebarOpen ? 'has-sidebar' : 'sidebar-collapsed'}`}>
        <section className="f04-wall-column" aria-label="Multi-camera wall">
          {!wallFullscreen && focusedTileId ? (
            <div className="f04-focus-bar">
              <span>Focus Mode — enlarged view active</span>
              <button
                type="button"
                className="button button-secondary"
                onClick={() => setFocusedTileId(null)}
              >
                <Minimize2 size={13} /> Exit Focus ({layout.tiles.length} tiles)
              </button>
            </div>
          ) : null}

          <div ref={wallStageRef} className={`swall-stage ${wallFullscreen ? 'is-fullscreen' : editMode ? 'is-edit-mode' : 'is-frameless'}`}>
            {loadingCameras && cameras.length === 0 && populatedVisibleTiles.length === 0 ? (
              <LoadingIndicator label="Loading camera inventory and connection states" />
            ) : !editMode ? (
              populatedVisibleTiles.length === 0 ? (
                <div className="f04-drop-empty-wrap">
                  <div className="f04-drop-empty-header">
                    <span>
                      {visiblePriorityCards.length > 0
                        ? 'Drag any critical video from Priority Alerts into a wall cube below, or auto-fill registered cameras.'
                        : cameras.length > 0
                          ? `${cameras.length} camera(s) available in inventory. Auto-fill the wall or enter Edit Layout.`
                          : 'Drag critical videos from Priority Alerts into any cube below, or register live cameras in Sites & Cameras.'}
                    </span>
                    <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                      {cameras.length > 0 ? (
                        <button
                          type="button"
                          className="button button-primary button-sm"
                          onClick={handleAutoFillCameras}
                        >
                          <LayoutGrid size={14} /> Auto-Fill Wall ({Math.min(cameras.length, layout.tiles.length)})
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="button button-secondary button-sm"
                          onClick={() => onNavigate('sites')}
                        >
                          <Settings2 size={14} /> Sites &amp; Cameras
                        </button>
                      )}
                      <button
                        type="button"
                        className="button button-secondary button-sm"
                        onClick={() => setEditMode(true)}
                      >
                        <Pencil size={14} /> Edit Layout
                      </button>
                    </div>
                  </div>
                  <div
                    className="f04-drop-empty-grid"
                    style={{ gridTemplateColumns: `repeat(${layout.columns}, minmax(0, 1fr))` }}
                  >
                    {layout.tiles.map((tile, idx) => {
                      const isHovered = dragOverTileId === tile.tileId;
                      return (
                        <div
                          key={tile.tileId}
                          className={`f04-drop-empty-cube ${draggingPriority ? 'is-drop-ready' : ''} ${isHovered ? 'is-drag-over' : ''}`}
                          onDragOver={(e: DragEvent<HTMLDivElement>) => {
                            e.preventDefault();
                            e.dataTransfer.dropEffect = 'copy';
                            if (dragOverTileId !== tile.tileId) setDragOverTileId(tile.tileId);
                          }}
                          onDragLeave={() => {
                            if (dragOverTileId === tile.tileId) setDragOverTileId(null);
                          }}
                          onDrop={(e: DragEvent<HTMLDivElement>) => {
                            e.preventDefault();
                            setDragOverTileId(null);
                            const payload = readPriorityItemDrag(e.dataTransfer, draggingPriority);
                            setDraggingPriority(null);
                            if (payload) {
                              void handleDropPriorityOnTile(tile.tileId, payload);
                            }
                          }}
                        >
                          <Film size={22} />
                          <strong>Cube {idx + 1}</strong>
                          <span>
                            {isHovered
                              ? `Release to drop into Cube ${idx + 1}`
                              : draggingPriority
                                ? 'Drop critical video here'
                                : 'Drag critical video or camera here'}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                </div>
              ) : (
                <>
                  {draggingPriority && openEmptyTiles.length > 0 && !wallFullscreen ? (
                    <div className="swall-open-drop-bar" role="region" aria-label="Available empty wall cubes">
                      <span className="swall-open-drop-label">Drop into open cube:</span>
                      {openEmptyTiles.map((emptyTile) => {
                        const cubeIdx = layout.tiles.findIndex((t) => t.tileId === emptyTile.tileId) + 1;
                        const isHovered = dragOverTileId === emptyTile.tileId;
                        return (
                          <div
                            key={emptyTile.tileId}
                            className={`swall-open-drop-chip ${isHovered ? 'is-drag-over' : ''}`}
                            onDragOver={(e: DragEvent<HTMLDivElement>) => {
                              e.preventDefault();
                              e.dataTransfer.dropEffect = 'copy';
                              if (dragOverTileId !== emptyTile.tileId) setDragOverTileId(emptyTile.tileId);
                            }}
                            onDragLeave={() => {
                              if (dragOverTileId === emptyTile.tileId) setDragOverTileId(null);
                            }}
                            onDrop={(e: DragEvent<HTMLDivElement>) => {
                              e.preventDefault();
                              setDragOverTileId(null);
                              const payload = readPriorityItemDrag(e.dataTransfer, draggingPriority);
                              setDraggingPriority(null);
                              if (payload) {
                                void handleDropPriorityOnTile(emptyTile.tileId, payload);
                              }
                            }}
                          >
                            + Cube {cubeIdx}
                          </div>
                        );
                      })}
                    </div>
                  ) : null}
                <section
                  className={wallFullscreen ? 'swall-canvas is-fullscreen-canvas' : 'swall-canvas'}
                  style={wallFullscreen ? undefined : { height: `${Math.max(180, seamlessWallLayout.totalHeightPx)}px` }}
                  aria-label={
                    wallFullscreen
                      ? 'Full-screen zero-black-space live camera wall'
                      : 'Seamless live multi-camera wall'
                  }
                >
                  {/* Top-Edge Hover-Reveal HUD in Full-Screen Mode (0px obstruction at rest) */}
                  {wallFullscreen ? (
                    <div className="swall-fs-hud-zone">
                      <div className="swall-fs-hud">
                        {(canManageStreams || populatedVisibleTiles.some((t) => Boolean(t.pinnedVideo?.jobId))) ? (
                          <button
                            type="button"
                            className="button button-primary va-btn-xs"
                            onClick={() => void handleToggleAllWallPlayback()}
                            title="Shortcut: Space or P"
                          >
                            {(activeCount > 0 || hasPlayingPinnedVideo) ? <Pause size={12} /> : <Play size={12} />}
                            {(activeCount > 0 || hasPlayingPinnedVideo) ? 'Pause All (Space)' : 'Play All (Space)'}
                          </button>
                        ) : null}
                        <button
                          type="button"
                          className={`button va-btn-xs ${contextOverlayEnabled ? 'button-primary' : 'button-secondary'}`}
                          onClick={toggleWallContextOverlay}
                          title="Toggle live Contextual Video Information Overlay (Shortcut: I)"
                        >
                          <MessageSquareText size={12} /> {contextOverlayEnabled ? 'Context: On' : 'Context: Off'}
                        </button>
                        <button
                          type="button"
                          className="button button-secondary va-btn-xs"
                          onClick={() => setFullscreenFitMode((c) => (c === 'fit' ? 'fill' : 'fit'))}
                          title="Switch between Full Frame (no crop) and Fill Zoom (Shortcut: Z)"
                        >
                          {fullscreenFitMode === 'fit' ? 'Full Frame (Z)' : 'Fill Zoom (Z)'}
                        </button>
                        {focusedTileId ? (
                          <button
                            type="button"
                            className="button button-secondary va-btn-xs"
                            onClick={() => setFocusedTileId(null)}
                          >
                            <Minimize2 size={12} /> Exit Focus
                          </button>
                        ) : null}
                        {onToggleWallFullscreen ? (
                          <button
                            type="button"
                            className="button button-secondary va-btn-xs"
                            onClick={onToggleWallFullscreen}
                          >
                            <Minimize2 size={12} /> Exit Full Screen (F)
                          </button>
                        ) : null}
                      </div>
                    </div>
                  ) : null}

                  {populatedVisibleTiles.map((tile) => {
                    const cubeIdx = layout.tiles.findIndex((t) => t.tileId === tile.tileId) + 1;
                    const cam = tile.cameraInventoryId ? camerasById.get(tile.cameraInventoryId) ?? null : null;
                    const pinned = !cam ? (tile.pinnedVideo ?? null) : null;
                    if (!cam && !pinned) return null;

                    const displayState: TileDisplayStreamState = cam
                      ? allocation.tileStates[`wall:${tile.tileId}`] ?? 'READY_IDLE'
                      : 'STREAMING';
                    const activeProfile: StreamProfileName = cam
                      ? tile.preferredProfile === 'main' && cam.has_main_profile
                        ? 'main'
                        : cam.has_substream_profile
                          ? 'substream'
                          : 'main'
                      : 'substream';
                    const fsTile = wallFullscreen ? fullscreenCamTilesById.get(tile.tileId) || null : null;
                    const rect = !wallFullscreen ? seamlessCamRects.get(tile.tileId) || null : null;
                    const isHovered = dragOverTileId === tile.tileId;
                    const tileW = fsTile ? fsTile.widthPx : rect ? rect.widthPx : 420;
                    const tileH = fsTile ? fsTile.heightPx : rect ? rect.heightPx : 260;

                    return (
                      <div
                        key={tile.tileId}
                        className={`swall-tile swall-abs-tile f04-tile-frameless ${fsTile ? 'swall-fs-tile' : ''} ${focusedTileId === tile.tileId ? 'is-focused' : ''} ${draggingPriority ? 'is-drop-ready' : ''} ${isHovered ? 'is-drag-over' : ''}`}
                        style={
                          fsTile
                            ? {
                                left: `${fsTile.leftPct}%`,
                                top: `${fsTile.topPct}%`,
                                width: `${fsTile.widthPct}%`,
                                height: `${fsTile.heightPct}%`,
                              }
                            : rect
                              ? {
                                  left: `${rect.leftPx}px`,
                                  top: `${rect.topPx}px`,
                                  width: `${rect.widthPx}px`,
                                  height: `${rect.heightPx}px`,
                                }
                              : undefined
                        }
                        onDragOver={(e: DragEvent<HTMLDivElement>) => {
                          e.preventDefault();
                          e.dataTransfer.dropEffect = 'copy';
                          if (dragOverTileId !== tile.tileId) setDragOverTileId(tile.tileId);
                        }}
                        onDragLeave={() => {
                          if (dragOverTileId === tile.tileId) setDragOverTileId(null);
                        }}
                        onDrop={(e: DragEvent<HTMLDivElement>) => {
                          e.preventDefault();
                          setDragOverTileId(null);
                          const payload = readPriorityItemDrag(e.dataTransfer, draggingPriority);
                          setDraggingPriority(null);
                          if (payload) {
                            void handleDropPriorityOnTile(tile.tileId, payload);
                          }
                        }}
                      >
                        {pinned ? (
                          <PinnedPriorityVideoPlayer
                            pinned={pinned}
                            mediaClassName={
                              fsTile
                                ? `swall-fs-media ${fullscreenFitMode === 'fill' ? 'is-cover' : 'is-contain'}`
                                : 'swall-media'
                            }
                            contextOverlayEnabled={contextOverlayEnabled}
                            stageWidth={tileW}
                            stageHeight={tileH}
                            compact={focusedTileId !== tile.tileId}
                            videoMode={pinnedVideoModes[tile.tileId] ?? 'analyzed'}
                            paused={Boolean(pinnedVideosPaused[tile.tileId])}
                            onClick={() =>
                              setFocusedTileId((cur) => (cur === tile.tileId ? null : tile.tileId))
                            }
                            onDimensions={handleStreamDimensions}
                          />
                        ) : cam && displayState === 'STREAMING' ? (
                          <>
                            <img
                              className={
                                fsTile
                                  ? `swall-fs-media ${fullscreenFitMode === 'fill' ? 'is-cover' : 'is-contain'}`
                                  : 'swall-media'
                              }
                              src={api.cameraPreviewUrl(cam.id, activeProfile, streamCacheKeys[cam.id] || 1)}
                              alt={`Live preview for ${cam.name}`}
                              onClick={() =>
                                setFocusedTileId((cur) => (cur === tile.tileId ? null : tile.tileId))
                              }
                              onLoad={(e) => {
                                const img = e.currentTarget;
                                if (img.naturalWidth > 0 && img.naturalHeight > 0) {
                                  handleStreamDimensions(cam.id, img.naturalWidth, img.naturalHeight);
                                }
                              }}
                              onError={() =>
                                setStreamErrors((prev) => ({
                                  ...prev,
                                  [cam.id]: 'Stream interrupted or preview session closed.',
                                }))
                              }
                            />
                            {(() => {
                              const camCtx =
                                (cam.runtime_camera_id ? liveContextByCam[cam.runtime_camera_id] : null) ??
                                liveContextByCam[cam.id] ??
                                null;
                              if (!contextOverlayEnabled || !camCtx) return null;
                              const ratio = detectedCamRatios[cam.id] ?? (16 / 9);
                              return (
                                <ContextualVideoOverlay
                                  enabled={true}
                                  feed={toLiveContextualFeedResponse(camCtx, maskPlates)}
                                  currentTime={camCtx.latestElapsedSec}
                                  videoWidth={camCtx.frameWidth || Math.round(ratio * 1000)}
                                  videoHeight={camCtx.frameHeight || 1000}
                                  stageWidth={tileW}
                                  stageHeight={tileH}
                                  bottomClearancePx={10}
                                  compact={focusedTileId !== tile.tileId}
                                />
                              );
                            })()}
                          </>
                        ) : cam ? (
                          <div className="f04-frameless-idle">
                            <VideoOff size={20} />
                            <strong>{cam.name}</strong>
                            <span>{streamErrors[cam.id] || tileStateLabel(displayState)}</span>
                            {cam.preview_available && canManageStreams ? (
                              <button
                                type="button"
                                className="button button-primary button-sm"
                                onClick={() => void handleActivateStream(cam, tile)}
                              >
                                <Play size={13} /> Start Preview
                              </button>
                            ) : null}
                          </div>
                        ) : null}

                        {pinned && pinnedVideosPaused[tile.tileId] && !draggingPriority ? (
                          <div className="f04-cube-paused-pill" aria-label="Video paused">
                            <Pause size={11} /> Paused
                          </div>
                        ) : null}

                        {!draggingPriority && (pinned || (cam && (displayState === 'STREAMING' || (cam.preview_available && canManageStreams)))) ? (
                          <div
                            className="f04-cube-playbar"
                            onClick={(ev) => ev.stopPropagation()}
                          >
                            {pinned ? (
                              <>
                                <button
                                  type="button"
                                  className="f04-cube-playbtn"
                                  title={pinnedVideosPaused[tile.tileId] ? 'Play video' : 'Pause video'}
                                  aria-label={pinnedVideosPaused[tile.tileId] ? `Play ${pinned.title}` : `Pause ${pinned.title}`}
                                  onClick={() =>
                                    setPinnedVideosPaused((prev) => ({
                                      ...prev,
                                      [tile.tileId]: !prev[tile.tileId],
                                    }))
                                  }
                                >
                                  {pinnedVideosPaused[tile.tileId] ? <Play size={13} /> : <Pause size={13} />}
                                  <span>{pinnedVideosPaused[tile.tileId] ? 'Play' : 'Pause'}</span>
                                </button>
                                <button
                                  type="button"
                                  className="f04-cube-playbtn is-icon"
                                  title="Toggle Analyzed / Original video"
                                  aria-label="Toggle Analyzed or Original view"
                                  onClick={() =>
                                    setPinnedVideoModes((prev) => ({
                                      ...prev,
                                      [tile.tileId]: prev[tile.tileId] === 'original' ? 'analyzed' : 'original',
                                    }))
                                  }
                                >
                                  <Layers size={12} />
                                </button>
                                <button
                                  type="button"
                                  className="f04-cube-playbtn is-icon"
                                  title="Remove video from cube"
                                  aria-label={`Remove ${pinned.title} from cube`}
                                  onClick={() => void handleRemoveTileCamera(tile)}
                                >
                                  <X size={12} />
                                </button>
                              </>
                            ) : cam && displayState === 'STREAMING' ? (
                              <button
                                type="button"
                                className="f04-cube-playbtn"
                                title={`Pause ${cam.name}`}
                                aria-label={`Pause live stream for ${cam.name}`}
                                onClick={() => void handlePauseStream(cam, tile)}
                              >
                                <Pause size={13} />
                                <span>Pause</span>
                              </button>
                            ) : cam && cam.preview_available && canManageStreams ? (
                              <button
                                type="button"
                                className="f04-cube-playbtn"
                                title={`Play ${cam.name}`}
                                aria-label={`Play live stream for ${cam.name}`}
                                onClick={() => void handleActivateStream(cam, tile)}
                              >
                                <Play size={13} />
                                <span>Play</span>
                              </button>
                            ) : null}
                          </div>
                        ) : null}

                        {draggingPriority ? (
                          <div className={`wall-drop-overlay ${isHovered ? 'is-active' : ''}`} aria-hidden="true">
                            <span className="wall-drop-pill">
                              <Film size={14} />
                              {isHovered ? `Drop to replace Cube ${cubeIdx}` : `Cube ${cubeIdx}`}
                            </span>
                          </div>
                        ) : null}
                      </div>
                    );
                  })}
                </section>
                </>
              )
            ) : (
              <div
                ref={gridRef}
                className="f04-grid is-edit-mode"
                style={{
                  gridTemplateColumns: focusedTileId
                    ? 'minmax(0, 1fr)'
                    : `repeat(${layout.columns}, minmax(0, 1fr))`,
                }}
              >
                {visibleTiles.map((tile) => {
                  const tileIdx = layout.tiles.findIndex((t) => t.tileId === tile.tileId);
                  const cam = tile.cameraInventoryId ? camerasById.get(tile.cameraInventoryId) ?? null : null;
                  const pinned = !cam ? (tile.pinnedVideo ?? null) : null;
                  const displayState: TileDisplayStreamState = cam
                    ? allocation.tileStates[`wall:${tile.tileId}`] ?? 'READY_IDLE'
                    : pinned
                      ? 'STREAMING'
                      : 'NOT_CONFIGURED';
                  const activeProfile: StreamProfileName = cam
                    ? tile.preferredProfile === 'main' && cam.has_main_profile
                      ? 'main'
                      : cam.has_substream_profile
                        ? 'substream'
                        : 'main'
                    : 'substream';
                  const isHovered = dragOverTileId === tile.tileId;

                  return (
                    <article
                      key={tile.tileId}
                      className={`panel f04-tile is-edit-mode ${selectedEditTileId === tile.tileId ? 'is-selected' : ''} ${focusedTileId === tile.tileId ? 'is-focused' : ''} ${draggingPriority ? 'is-drop-ready' : ''} ${isHovered ? 'is-drag-over' : ''}`}
                      onClick={() => setSelectedEditTileId(tile.tileId)}
                      onDragOver={(e: DragEvent<HTMLElement>) => {
                        e.preventDefault();
                        e.dataTransfer.dropEffect = 'copy';
                        if (dragOverTileId !== tile.tileId) setDragOverTileId(tile.tileId);
                      }}
                      onDragLeave={() => {
                        if (dragOverTileId === tile.tileId) setDragOverTileId(null);
                      }}
                      onDrop={(e: DragEvent<HTMLElement>) => {
                        e.preventDefault();
                        setDragOverTileId(null);
                        const payload = readPriorityItemDrag(e.dataTransfer, draggingPriority);
                        setDraggingPriority(null);
                        if (payload) {
                          void handleDropPriorityOnTile(tile.tileId, payload);
                        }
                      }}
                      style={
                        focusedTileId
                          ? undefined
                          : {
                              gridColumn: `span ${Math.min(tile.colSpan, layout.columns)}`,
                              gridRow: `span ${tile.rowSpan}`,
                            }
                      }
                    >
                    {isHovered ? (
                      <div className="wall-drop-overlay is-active" aria-hidden="true">
                        <span className="wall-drop-pill">
                          <Film size={14} />
                          {cam || pinned ? `Drop to replace Cube ${tileIdx + 1}` : `Drop into Cube ${tileIdx + 1}`}
                        </span>
                      </div>
                    ) : null}
                    <header className="f04-tile-header">
                      <div className="f04-tile-title">
                        <strong>
                          {cam
                            ? `${cam.code} · ${cam.name}`
                            : pinned
                              ? pinned.title
                              : `Empty Cube #${tileIdx + 1}`}
                        </strong>
                        {cam ? (
                          <span className="f03-muted">
                            {[cam.site_name, cam.area_name, cam.zone_name].filter(Boolean).join(' › ')}
                          </span>
                        ) : pinned ? (
                          <span className="f03-muted">
                            Critical Priority Video · {formatDistinctVideoCode(pinned.jobId)}
                          </span>
                        ) : null}
                      </div>
                      <div className="f04-tile-badges">
                        {cam?.is_test_source ? <StatusBadge tone="warn">TEST SOURCE</StatusBadge> : null}
                        {cam ? (
                          <StatusBadge tone={displayState === 'STREAMING' ? 'good' : connectionTone(cam.connection_state)}>
                            {displayState === 'STREAMING'
                              ? `Live (${activeProfile})`
                              : labelFor(connectionLabels, cam.connection_state)}
                          </StatusBadge>
                        ) : pinned ? (
                          <StatusBadge tone={severityTone(pinned.severity || 'critical')}>
                            {(pinned.severity || 'CRITICAL').toUpperCase()}
                          </StatusBadge>
                        ) : null}
                      </div>
                    </header>

                    <div className="f04-tile-body">
                      {pinned ? (
                        <div className="f04-stream-box">
                          <PinnedPriorityVideoPlayer
                            pinned={pinned}
                            mediaClassName="swall-media"
                            contextOverlayEnabled={contextOverlayEnabled}
                            stageWidth={420}
                            stageHeight={240}
                            compact={true}
                            videoMode={pinnedVideoModes[tile.tileId] ?? 'analyzed'}
                            paused={Boolean(pinnedVideosPaused[tile.tileId])}
                            onDimensions={handleStreamDimensions}
                          />
                        </div>
                      ) : !cam ? (
                        <div className="f04-empty-tile">
                          <Camera size={22} />
                          <p>Drop a critical video or select a camera</p>
                          <select
                            aria-label={`Assign camera to slot ${tileIdx + 1}`}
                            value=""
                            onChange={(e) => {
                              const cid = e.target.value;
                              if (!cid) return;
                              const picked = camerasById.get(cid);
                              setLayout((prev) =>
                                assignCameraToTile(
                                  prev,
                                  tile.tileId,
                                  cid,
                                  picked?.preferred_monitoring_profile ?? 'substream',
                                ),
                              );
                            }}
                          >
                            <option value="">Choose camera…</option>
                            {cameras.map((opt) => (
                              <option key={opt.id} value={opt.id}>
                                {opt.code} · {opt.name} [{labelFor(connectionLabels, opt.connection_state)}]
                              </option>
                            ))}
                          </select>
                          {cameras.length === 0 ? (
                            <button
                              type="button"
                              className="button button-secondary"
                              onClick={() => onNavigate('sites')}
                            >
                              <Settings2 size={13} /> Register in Sites &amp; Cameras
                            </button>
                          ) : null}
                        </div>
                      ) : displayState === 'STREAMING' ? (
                        <div className="f04-stream-box">
                          <img
                            src={api.cameraPreviewUrl(cam.id, activeProfile, streamCacheKeys[cam.id] || 1)}
                            alt={`Live preview for ${cam.name}`}
                            onLoad={(e) => {
                              const img = e.currentTarget;
                              if (img.naturalWidth > 0 && img.naturalHeight > 0) {
                                handleStreamDimensions(cam.id, img.naturalWidth, img.naturalHeight);
                              }
                            }}
                            onError={() =>
                              setStreamErrors((prev) => ({
                                ...prev,
                                [cam.id]: 'Stream interrupted or preview session closed.',
                              }))
                            }
                          />
                        </div>
                      ) : (
                        <div className="f04-state-box">
                          <VideoOff size={22} />
                          <strong>{tileStateLabel(displayState)}</strong>
                          <p className="f03-muted">
                            {streamErrors[cam.id] ||
                              cam.last_error_message ||
                              (displayState === 'PAUSED_RESOURCE_LIMIT'
                                ? `Active stream limit (${maxStreams}) reached to protect CPU resources. Pause another preview to open this camera.`
                                : displayState === 'NOT_CONFIGURED'
                                  ? 'No RTSP/ONVIF stream is configured yet for this inventory camera.'
                                  : displayState === 'READY_IDLE'
                                    ? 'Streams open on demand to conserve CPU. Click Start Preview when needed.'
                                    : `Device state: ${cam.connection_state}`)}
                          </p>
                          <div className="f04-tile-state-actions">
                            {cam.preview_available && canManageStreams ? (
                              <button
                                type="button"
                                className="button button-primary"
                                onClick={() => void handleActivateStream(cam, tile)}
                              >
                                <Play size={13} /> Start Preview
                              </button>
                            ) : null}
                            {!cam.configured ? (
                              <button
                                type="button"
                                className="button button-secondary"
                                onClick={() => onNavigate('sites')}
                              >
                                <Settings2 size={13} /> Configure in Sites &amp; Cameras
                              </button>
                            ) : null}
                          </div>
                        </div>
                      )}
                    </div>

                    <footer className="f04-tile-footer">
                      <div className="f04-tile-controls">
                        {pinned ? (
                          <>
                            <button
                              type="button"
                              className="icon-button"
                              title={pinnedVideosPaused[tile.tileId] ? 'Play video' : 'Pause video'}
                              aria-label={pinnedVideosPaused[tile.tileId] ? 'Play pinned video' : 'Pause pinned video'}
                              onClick={() =>
                                setPinnedVideosPaused((prev) => ({
                                  ...prev,
                                  [tile.tileId]: !prev[tile.tileId],
                                }))
                              }
                            >
                              {pinnedVideosPaused[tile.tileId] ? <Play size={13} /> : <Pause size={13} />}
                            </button>
                            <button
                              type="button"
                              className="icon-button"
                              title="Switch between Analyzed & Original video"
                              aria-label="Toggle Analyzed or Original view"
                              onClick={() =>
                                setPinnedVideoModes((prev) => ({
                                  ...prev,
                                  [tile.tileId]: prev[tile.tileId] === 'original' ? 'analyzed' : 'original',
                                }))
                              }
                            >
                              <Layers size={13} />
                            </button>
                          </>
                        ) : cam && displayState === 'STREAMING' ? (
                          <button
                            type="button"
                            className="icon-button"
                            title="Pause preview"
                            aria-label={`Pause preview for ${cam.code}`}
                            onClick={() => void handlePauseStream(cam, tile)}
                          >
                            <Pause size={13} />
                          </button>
                        ) : cam && cam.preview_available && canManageStreams ? (
                          <button
                            type="button"
                            className="icon-button"
                            title="Start preview"
                            aria-label={`Start preview for ${cam.code}`}
                            onClick={() => void handleActivateStream(cam, tile)}
                          >
                            <Play size={13} />
                          </button>
                        ) : null}

                        {cam && cam.has_main_profile && cam.has_substream_profile ? (
                          <select
                            aria-label={`Stream profile for ${cam.code}`}
                            value={activeProfile}
                            onChange={(e) =>
                              void handleSwitchProfile(cam, tile, e.target.value as StreamProfileName)
                            }
                          >
                            <option value="substream">Sub</option>
                            <option value="main">Main</option>
                          </select>
                        ) : null}

                        <button
                          type="button"
                          className="icon-button"
                          title={focusedTileId === tile.tileId ? 'Exit focus' : 'Focus tile'}
                          aria-label={focusedTileId === tile.tileId ? 'Exit focus' : `Focus ${cam?.code ?? 'tile'}`}
                          onClick={() =>
                            setFocusedTileId((cur) => (cur === tile.tileId ? null : tile.tileId))
                          }
                        >
                          {focusedTileId === tile.tileId ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
                        </button>

                        {!focusedTileId ? (
                          <>
                            <button
                              type="button"
                              className="icon-button"
                              title="Move left"
                              aria-label="Move tile earlier"
                              disabled={tileIdx <= 0}
                              onClick={() => setLayout((prev) => reorderTiles(prev, tileIdx, tileIdx - 1))}
                            >
                              <ArrowLeft size={12} />
                            </button>
                            <button
                              type="button"
                              className="icon-button"
                              title="Move right"
                              aria-label="Move tile later"
                              disabled={tileIdx < 0 || tileIdx >= layout.tiles.length - 1}
                              onClick={() => setLayout((prev) => reorderTiles(prev, tileIdx, tileIdx + 1))}
                            >
                              <ArrowRight size={12} />
                            </button>
                            <button
                              type="button"
                              className="icon-button"
                              title="Wider tile"
                              aria-label="Increase tile width"
                              disabled={tile.colSpan >= layout.columns}
                              onClick={() =>
                                setLayout((prev) => resizeTile(prev, tile.tileId, tile.colSpan + 1, tile.rowSpan))
                              }
                            >
                              W+
                            </button>
                            <button
                              type="button"
                              className="icon-button"
                              title="Narrower tile"
                              aria-label="Decrease tile width"
                              disabled={tile.colSpan <= 1}
                              onClick={() =>
                                setLayout((prev) => resizeTile(prev, tile.tileId, tile.colSpan - 1, tile.rowSpan))
                              }
                            >
                              W-
                            </button>
                            <button
                              type="button"
                              className="icon-button"
                              title="Taller tile"
                              aria-label="Increase tile height"
                              disabled={tile.rowSpan >= MAX_ROW_SPAN}
                              onClick={() =>
                                setLayout((prev) => resizeTile(prev, tile.tileId, tile.colSpan, tile.rowSpan + 1))
                              }
                            >
                              H+
                            </button>
                            <button
                              type="button"
                              className="icon-button"
                              title="Shorter tile"
                              aria-label="Decrease tile height"
                              disabled={tile.rowSpan <= 1}
                              onClick={() =>
                                setLayout((prev) => resizeTile(prev, tile.tileId, tile.colSpan, tile.rowSpan - 1))
                              }
                            >
                              H-
                            </button>
                          </>
                        ) : null}

                        {cam || pinned ? (
                          <button
                            type="button"
                            className="icon-button"
                            title={cam ? 'Remove camera from slot' : 'Remove pinned video from cube'}
                            aria-label={cam ? `Remove ${cam.code} from wall` : 'Remove pinned video'}
                            onClick={() => void handleRemoveTileCamera(tile)}
                          >
                            <X size={13} />
                          </button>
                        ) : null}
                      </div>

                      {!focusedTileId ? (
                        <button
                          type="button"
                          className="f04-resize-handle"
                          title="Drag to resize tile"
                          aria-label={`Drag resize handle for slot ${tileIdx + 1}`}
                          onPointerDown={(e) => startDragResize(tile, e)}
                        >
                          ⤡
                        </button>
                      ) : null}
                    </footer>
                  </article>
                );
              })}
            </div>
            )}
          </div>
        </section>

        {/* Collapsible Right-Side AI-Priority Monitoring Sidebar */}
        {!wallFullscreen && layout.sidebarOpen ? (
          <aside
            id="f04-priority-sidebar"
            className="panel f04-priority-sidebar"
            aria-label="Priority monitoring recommendations"
          >
            <div className="f04-sidebar-header">
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', width: '100%', gap: 8 }}>
                <h2>
                  <ShieldAlert size={15} /> Priority Alerts
                </h2>
                <InfoHint
                  title="About priority alerts"
                  text={priorityDisclaimer}
                />
              </div>
            </div>

            <div className="f04-sidebar-filters">
              <select
                aria-label="Filter priority severity"
                value={prioritySeverity}
                onChange={(e) => setPrioritySeverity(e.target.value)}
              >
                <option value="">All severities</option>
                <option value="critical">Critical</option>
                <option value="high">High</option>
                <option value="medium">Medium</option>
                <option value="low">Low</option>
              </select>
              <label className="f04-check-inline">
                <input
                  type="checkbox"
                  checked={includeClosed}
                  onChange={(e) => setIncludeClosed(e.target.checked)}
                />
                Include closed/rejected
              </label>
              {Object.keys(dismissedEventIds).length > 0 ? (
                <button
                  type="button"
                  className="text-button"
                  onClick={() => setDismissedEventIds({})}
                >
                  Restore dismissed ({Object.keys(dismissedEventIds).length})
                </button>
              ) : null}
            </div>

            {priorityError ? <Notice kind="error">{priorityError}</Notice> : null}

            <div className="f04-priority-scroll">
              {priorityLoading && visiblePriorityCards.length === 0 ? (
                <LoadingIndicator label="Ranking priority events" />
              ) : visiblePriorityCards.length === 0 ? (
                <EmptyState
                  icon={AlertTriangle}
                  title="No active priority events"
                  description="Actionable monitoring events within the active time window appear here with transparent ranking reasons."
                />
              ) : (
                visiblePriorityCards.map((card) => {
                  const thumbUrl = resolvePriorityCardThumbnailUrl(card, {
                    evidenceContentUrl: (id) => api.evidenceContentUrl(id),
                    analysisThumbnailUrl: (id, variant) => api.analysisThumbnailUrl(id, variant),
                  });
                  const showThumbBg = Boolean(thumbUrl && !failedPriorityThumbs[card.event_id]);
                  const canDragCard = Boolean(card.camera_inventory_id || card.job_id);
                  const isBeingDragged = draggingPriority?.eventId === card.event_id;
                  const pinnedCubeIdx = layout.tiles.findIndex(
                    (t) =>
                      (card.camera_inventory_id && t.cameraInventoryId === card.camera_inventory_id) ||
                      (card.job_id &&
                        t.pinnedVideo?.jobId === card.job_id &&
                        (!t.pinnedVideo.eventId || t.pinnedVideo.eventId === card.event_id)),
                  );

                  return (
                    <article
                      key={card.event_id}
                      draggable={canDragCard}
                      onDragStart={(e: DragEvent<HTMLElement>) => {
                        if (!canDragCard) return;
                        const payload: PriorityDragPayload = {
                          eventId: card.event_id,
                          title: card.title,
                          severity: card.severity,
                          cameraInventoryId: card.camera_inventory_id,
                          jobId: card.job_id,
                          seekSeconds: card.start_timestamp_s ?? 0,
                        };
                        writePriorityItemDrag(e.dataTransfer, payload);
                        setDraggingPriority(payload);
                      }}
                      onDragEnd={() => {
                        setDraggingPriority(null);
                        setDragOverTileId(null);
                      }}
                      className={`f04-priority-card ${showThumbBg ? 'has-thumb' : ''} ${canDragCard ? 'is-draggable' : ''} ${isBeingDragged ? 'is-dragging' : ''} ${pinnedCubeIdx >= 0 ? 'is-on-wall' : ''}`}
                      style={showThumbBg ? { background: deterministicVideoBackdrop(card.job_id || card.event_id) } : undefined}
                      title={canDragCard ? 'Drag onto any Multi-Video Wall cube to assign immediately' : undefined}
                    >
                      {showThumbBg && thumbUrl ? (
                        <>
                          <img
                            className="wall-thumb-bg"
                            src={thumbUrl}
                            alt=""
                            loading="lazy"
                            decoding="async"
                            onError={() =>
                              setFailedPriorityThumbs((prev) => ({ ...prev, [card.event_id]: true }))
                            }
                          />
                          <div className="wall-thumb-scrim" aria-hidden="true" />
                        </>
                      ) : null}

                      <div className="wall-thumb-content">
                        <div className="f04-priority-top">
                          {canDragCard ? (
                            <span className="wall-drag-grip" aria-hidden="true" title="Drag onto wall cube">
                              <GripVertical size={13} />
                            </span>
                          ) : null}
                          <StatusBadge tone={severityTone(card.severity)}>
                            {card.severity.toUpperCase()}
                          </StatusBadge>
                          <StatusBadge tone={card.provenance_status === 'HUMAN_VERIFIED' ? 'good' : 'warn'}>
                            {card.provenance_status ?? 'MODEL_PROPOSED'}
                          </StatusBadge>
                          <span className="f04-score-pill" title="Operator-attention ranking score (not danger probability)">
                            Rank {card.attention_score}
                          </span>
                          <span className="wall-distinct-badge" title={`Unique reference ${card.job_id || card.event_id}`}>
                            {formatDistinctVideoCode(card.job_id || card.event_id)}
                          </span>
                          {pinnedCubeIdx >= 0 ? (
                            <span className="aw-box-badge">Cube {pinnedCubeIdx + 1}</span>
                          ) : null}
                          <span className="f03-muted">{card.age_label}</span>
                        </div>

                        <strong>{card.title}</strong>

                        <div className="f03-muted">
                          {[card.site_name, card.area_name, card.zone_name, card.camera_code ?? card.camera_name]
                            .filter(Boolean)
                            .join(' · ') || (card.job_id ? 'Critical analyzed video · Drag to wall cube' : 'Unassigned source')}
                          {card.grouped_count > 1 ? ` · +${card.grouped_count - 1} related` : ''}
                        </div>

                        <ul className="f04-reasons">
                          {card.ranking_reasons.slice(0, 3).map((reason, idx) => (
                            <li key={idx}>{reason}</li>
                          ))}
                        </ul>

                        <div className="f04-priority-actions">
                          {card.camera_inventory_id || card.job_id ? (
                            <button
                              type="button"
                              className="button button-primary"
                              onClick={() => handleFocusFromPriority(card)}
                            >
                              <Focus size={12} /> {card.camera_inventory_id ? 'Focus Camera' : 'Add to Wall'}
                            </button>
                          ) : null}
                          <button
                            type="button"
                            className="button button-secondary"
                            onClick={() => void openEventInspector(card.event_id)}
                          >
                            <Eye size={12} /> Inspect
                          </button>
                          <button
                            type="button"
                            className="icon-button"
                            title="Dismiss from sidebar panel only (does not delete or modify event)"
                            aria-label={`Dismiss ${card.title} from panel`}
                            onClick={() => {
                              setDismissedEventIds((prev) => ({ ...prev, [card.event_id]: true }));
                              notify(`Dismissed "${card.title}" from the Priority panel.`, 'info', {
                                actionLabel: 'Undo',
                                onAction: () => {
                                  setDismissedEventIds((prev) => {
                                    const next = { ...prev };
                                    delete next[card.event_id];
                                    return next;
                                  });
                                },
                              });
                            }}
                          >
                            <X size={12} />
                          </button>
                        </div>
                      </div>
                    </article>
                  );
                })
              )}
            </div>
          </aside>
        ) : null}
      </div>

      {/* F02 Event & Evidence Inspector Modal */}
      {inspectEventId ? (
        <Modal
          open
          onClose={() => {
            setInspectEventId(null);
            setInspectDetail(null);
          }}
          title={inspectDetail?.title ?? 'Event & Evidence'}
          description="Review event details, attached evidence, and human verification."
          size="large"
          footer={
            <div className="f04-toolbar-group">
              <button
                type="button"
                className="button button-secondary"
                onClick={() => {
                  setInspectEventId(null);
                  onNavigate('events');
                }}
              >
                <ExternalLink size={13} /> Open full Events view
              </button>
              <button
                type="button"
                className="button button-secondary"
                onClick={() => {
                  setInspectEventId(null);
                  setInspectDetail(null);
                }}
              >
                Close
              </button>
            </div>
          }
        >
          {inspectLoading || !inspectDetail ? (
            <LoadingIndicator label="Loading event details and evidence" />
          ) : (
            <div className="f03-section">
              <div className="f03-kv">
                <StatusBadge tone={severityTone(inspectDetail.severity ?? 'informational')}>
                  {inspectDetail.severity ?? 'informational'}
                </StatusBadge>
                <StatusBadge tone="warn">
                  {inspectDetail.provenance_status ?? 'MODEL_PROPOSED'}
                </StatusBadge>
                <span>Status: <strong>{inspectDetail.status}</strong></span>
                <span>Confidence: <strong>{inspectDetail.confidence != null ? `${Math.round(inspectDetail.confidence * 100)}%` : '—'}</strong></span>
                <span>Timestamp quality: <strong>{inspectDetail.timestamp_quality ?? 'UNKNOWN'}</strong></span>
              </div>

              {(inspectDetail.evidence_assets?.length ?? 0) > 0 ? (
                <div className="f03-cred-box">
                  <strong>Linked Evidence Files</strong>
                  {inspectDetail.evidence_assets?.map((asset) => (
                    <div key={asset.id} className="f03-inline">
                      <span>{asset.asset_type} · <code>{asset.logical_uri}</code></span>
                      <a
                        href={api.evidenceContentUrl(asset.id)}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-button"
                      >
                        Open evidence <ChevronRight size={12} />
                      </a>
                    </div>
                  ))}
                </div>
              ) : (
                <Notice kind="info">No media evidence assets are attached to this event yet.</Notice>
              )}

              {canReviewEvents ? (
                <div className="f03-cred-box">
                  <strong>Append-only Human Review (preserves original AI proposal)</strong>
                  <div className="f03-inline">
                    <select
                      aria-label="Review action"
                      value={reviewAction}
                      onChange={(e) => setReviewAction(e.target.value as typeof reviewAction)}
                    >
                      <option value="ACKNOWLEDGE">Acknowledge</option>
                      <option value="CONFIRM">Confirm (Human Verified)</option>
                      <option value="REJECT">Reject (False Alarm)</option>
                      <option value="MARK_UNCERTAIN">Mark Uncertain</option>
                      <option value="CLOSE">Close</option>
                    </select>
                    <input
                      value={reviewNotes}
                      onChange={(e) => setReviewNotes(e.target.value)}
                      placeholder="Optional operator review notes"
                    />
                    <button
                      type="button"
                      className="button button-primary"
                      disabled={reviewBusy}
                      onClick={() => void handleSubmitReview()}
                    >
                      <Check size={13} /> Submit Review
                    </button>
                  </div>
                </div>
              ) : (
                <Notice kind="info">Viewer role has read-only event inspection access.</Notice>
              )}
            </div>
          )}
        </Modal>
      ) : null}
    </div>
  );
}
