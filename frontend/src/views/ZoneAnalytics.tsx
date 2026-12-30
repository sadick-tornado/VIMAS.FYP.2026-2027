import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
} from 'react';

import {
  Activity,
  Archive,
  ArrowLeftRight,
  Bell,
  Camera,
  CheckCircle2,
  ExternalLink,
  Pentagon,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Slash,
  Square,
  Trash2,
  Undo2,
  Video,
  VideoOff,
} from 'lucide-react';

import {
  api,
  asList,
  type Analysis,
  type AnalyticsEventItem,
  type AnalyticsMetaResponse,
  type AnalyticsRegionRecord,
  type AnalyticsSummaryResponse,
  type CameraAnalyticsStatusResponse,
  type SiteAreaRecord,
  type SiteRecord,
  type SiteZoneRecord,
  type User,
  type WallCameraItem,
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
import { InfoHint, TechnicalDetails } from '../components/Disclosure';
import { useConfirm } from '../components/ConfirmDialog';
import { useUnsavedGuard } from '../components/UnsavedChanges';
import { playAudioCue } from '../services/audioFeedback';
import { SHORTCUT_SAVE_EVENT } from '../services/shortcuts';
import {
  computeContainRect,
  computeLineDirectionVector,
  displayToNormalized,
  normalizedToDisplay,
  nudgeVertex,
  swapLineEndpoints,
  validateDraftGeometry,
  type GeometryKind,
  type NormalizedPoint,
} from '../services/zoneGeometry';

interface ZoneAnalyticsProps {
  user: User | null;
  onNavigate: (page: PageKey) => void;
}

type BadgeTone = 'neutral' | 'good' | 'warn' | 'bad' | 'blue';

function statusMeta(state: string): { label: string; tone: BadgeTone } {
  switch (state) {
    case 'evaluating':
      return { label: 'Evaluating live observations', tone: 'good' };
    case 'stale_observations':
      return { label: 'Stale observations', tone: 'warn' };
    case 'no_observations':
    case 'no_current_observations':
      return { label: 'No current observations', tone: 'neutral' };
    case 'configured_disabled':
    case 'disabled':
      return { label: 'Configured (disabled)', tone: 'neutral' };
    case 'unavailable_camera_not_connected':
      return { label: 'Unavailable (camera not connected)', tone: 'warn' };
    case 'not_configured':
      return { label: 'No analytics regions configured', tone: 'neutral' };
    default:
      return { label: state.replace(/_/g, ' '), tone: 'neutral' };
  }
}

function eventTypeLabel(et: string): string {
  switch (et) {
    case 'zone_entry':
      return 'Zone entry';
    case 'zone_exit':
      return 'Zone exit';
    case 'line_crossing':
      return 'Line crossing';
    case 'dwell_threshold':
      return 'Dwell threshold';
    case 'occupancy_threshold':
      return 'Occupancy threshold';
    default:
      return et.replace(/_/g, ' ');
  }
}

function severityTone(sev: string): BadgeTone {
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

interface DraftState {
  editingId: string | null;
  expectedConfigVersion: number | null;
  name: string;
  description: string;
  geometryType: GeometryKind;
  points: NormalizedPoint[];
  sideALabel: string;
  sideBLabel: string;
  areaId: string;
  siteZoneId: string;
  enabled: boolean;
  enabledRules: string[];
  eligibleClasses: string[];
  lineDirection: 'A_TO_B' | 'B_TO_A' | 'BOTH';
  anchorPolicy: 'bottom_center' | 'centroid';
  dwellThresholdSeconds: number;
  occupancyThreshold: string;
  minConfidence: number;
  cooldownSeconds: number;
  debounceObservations: number;
  maxContinuityGapSeconds: number;
  staleTimeoutSeconds: number;
  severity: string;
}

function defaultDraft(geometryType: GeometryKind, areaId = '', siteZoneId = ''): DraftState {
  return {
    editingId: null,
    expectedConfigVersion: null,
    name: geometryType === 'POLYGON' ? 'New Analytics Zone' : 'New Virtual Line',
    description: '',
    geometryType,
    points: [],
    sideALabel: 'Side A',
    sideBLabel: 'Side B',
    areaId,
    siteZoneId,
    enabled: true,
    enabledRules: geometryType === 'POLYGON' ? ['occupancy', 'entry', 'exit'] : ['line_crossing'],
    eligibleClasses: ['person'],
    lineDirection: 'BOTH',
    anchorPolicy: 'bottom_center',
    dwellThresholdSeconds: 10,
    occupancyThreshold: '',
    minConfidence: 0.25,
    cooldownSeconds: 5,
    debounceObservations: 2,
    maxContinuityGapSeconds: 5,
    staleTimeoutSeconds: 10,
    severity: 'medium',
  };
}

function draftFromRegion(reg: AnalyticsRegionRecord): DraftState {
  const cfg = reg.rule_config;
  return {
    editingId: reg.id,
    expectedConfigVersion: reg.config_version,
    name: reg.name,
    description: reg.description || '',
    geometryType: reg.geometry_type,
    points: (reg.geometry.points || []).map((p) => [p[0], p[1]]),
    sideALabel: reg.geometry.side_a_label || 'Side A',
    sideBLabel: reg.geometry.side_b_label || 'Side B',
    areaId: reg.area_id || '',
    siteZoneId: reg.site_zone_id || '',
    enabled: reg.enabled,
    enabledRules: [...(cfg.enabled_rules || [])],
    eligibleClasses: [...(cfg.eligible_classes || [])],
    lineDirection: cfg.line_direction || 'BOTH',
    anchorPolicy: cfg.anchor_policy || 'bottom_center',
    dwellThresholdSeconds: cfg.dwell_threshold_seconds ?? 10,
    occupancyThreshold: cfg.occupancy_threshold !== null && cfg.occupancy_threshold !== undefined ? String(cfg.occupancy_threshold) : '',
    minConfidence: cfg.min_confidence ?? 0.25,
    cooldownSeconds: cfg.cooldown_seconds ?? 5,
    debounceObservations: cfg.debounce_observations ?? 2,
    maxContinuityGapSeconds: cfg.max_continuity_gap_seconds ?? 5,
    staleTimeoutSeconds: cfg.stale_timeout_seconds ?? 10,
    severity: cfg.severity || 'medium',
  };
}

export default function ZoneAnalytics({ user, onNavigate }: ZoneAnalyticsProps) {
  const canManage = user?.role !== 'viewer';

  const confirm = useConfirm();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [meta, setMeta] = useState<AnalyticsMetaResponse | null>(null);
  const [sites, setSites] = useState<SiteRecord[]>([]);
  const [areas, setAreas] = useState<SiteAreaRecord[]>([]);
  const [zones, setZones] = useState<SiteZoneRecord[]>([]);
  const [cameras, setCameras] = useState<WallCameraItem[]>([]);
  const [jobs, setJobs] = useState<Analysis[]>([]);

  const [siteFilter, setSiteFilter] = useState('');
  const [areaFilter, setAreaFilter] = useState('');
  const [zoneFilter, setZoneFilter] = useState('');
  const [selectedCameraId, setSelectedCameraId] = useState('');
  const [showArchived, setShowArchived] = useState(false);

  const [regions, setRegions] = useState<AnalyticsRegionRecord[]>([]);
  const [cameraStatus, setCameraStatus] = useState<CameraAnalyticsStatusResponse | null>(null);
  const [summary, setSummary] = useState<AnalyticsSummaryResponse | null>(null);
  const [events, setEvents] = useState<AnalyticsEventItem[]>([]);

  // Editor state
  const [draft, setDraft] = useState<DraftState | null>(null);
  const [undoStack, setUndoStack] = useState<NormalizedPoint[][]>([]);
  const [selectedVertexIdx, setSelectedVertexIdx] = useState<number | null>(null);
  const [isDirty, setIsDirty] = useState(false);
  const [saving, setSaving] = useState(false);

  useUnsavedGuard(isDirty, 'Zone & Rule Editor');

  // Bounded preview state (on-demand only, released cleanly on unmount / camera change)
  const [previewActive, setPreviewActive] = useState(false);
  const [previewCacheKey, setPreviewCacheKey] = useState<number>(Date.now());
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const activePreviewCamRef = useRef<string | null>(null);

  // Canvas viewport & genuine media natural aspect dimensions
  const stageRef = useRef<HTMLDivElement | null>(null);
  const [stageSize, setStageSize] = useState<{ w: number; h: number }>({ w: 640, h: 360 });
  const [imageSize, setImageSize] = useState<{ w: number; h: number }>({ w: 16, h: 9 });

  // Recorded job evaluation selector
  const [selectedJobId, setSelectedJobId] = useState('');
  const [evaluatingJob, setEvaluatingJob] = useState(false);

  const selectedCamera = useMemo(
    () => cameras.find((c) => c.id === selectedCameraId) || null,
    [cameras, selectedCameraId],
  );

  // Measure canvas stage container for exact letterbox coordinate mapping
  useEffect(() => {
    const el = stageRef.current;
    if (!el) return;
    const update = () => {
      const rect = el.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        setStageSize({ w: rect.width, h: rect.height });
      }
    };
    update();
    if (typeof ResizeObserver !== 'undefined') {
      const obs = new ResizeObserver(update);
      obs.observe(el);
      return () => obs.disconnect();
    }
    window.addEventListener('resize', update);
    return () => window.removeEventListener('resize', update);
  }, []);

  // Safe stream release helper (preserves F03/F04 global 4-stream limit)
  const releaseActivePreview = useCallback(async (camId: string | null) => {
    if (!camId) return;
    try {
      await api.releaseWallStreams([{ camera_inventory_id: camId, profile: 'substream' }]);
    } catch {
      // Ignore best-effort cleanup errors when viewer or idle timeout already handled it
    }
  }, []);

  // Release preview cleanly on unmount
  useEffect(() => {
    return () => {
      const camId = activePreviewCamRef.current;
      activePreviewCamRef.current = null;
      if (camId) {
        void releaseActivePreview(camId);
      }
    };
  }, [releaseActivePreview]);

  // Initial load: metadata, F01 hierarchy, F04 wall cameras, recent completed video jobs
  const loadBaseData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [metaRes, sitesRes, camsRes, histRes] = await Promise.all([
        api.analyticsMeta(),
        api.sites({ status: 'ACTIVE', limit: 200 }),
        api.wallCameras({ status: 'ACTIVE', limit: 200 }),
        api.analysisHistory(50).catch(() => ({ items: [] as Analysis[], total: 0 })),
      ]);
      setMeta(metaRes);
      setSites(sitesRes.items || []);
      setCameras(camsRes.items || []);
      const completedJobs = asList<Analysis>(histRes, 'items').filter((j) => j.state === 'completed');
      setJobs(completedJobs);
      if (completedJobs.length > 0 && !selectedJobId) {
        setSelectedJobId(String(completedJobs[0].id));
      }
      if ((camsRes.items || []).length > 0) {
        setSelectedCameraId((prev) => prev || camsRes.items[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load Zone Analytics data.');
    } finally {
      setLoading(false);
    }
  }, [selectedJobId]);

  useEffect(() => {
    void loadBaseData();
  }, [loadBaseData]);

  // Load areas & zones when site filter or selected camera's site changes
  const activeSiteId = siteFilter || selectedCamera?.site_id || '';
  useEffect(() => {
    if (!activeSiteId) {
      setAreas([]);
      setZones([]);
      return;
    }
    let cancelled = false;
    Promise.all([
      api.siteAreas({ site_id: activeSiteId, status: 'ACTIVE', limit: 200 }),
      api.siteZones({ site_id: activeSiteId, status: 'ACTIVE', limit: 200 }),
    ])
      .then(([aRes, zRes]) => {
        if (!cancelled) {
          setAreas(aRes.items || []);
          setZones(zRes.items || []);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setAreas([]);
          setZones([]);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [activeSiteId]);

  // Filtered cameras list
  const filteredCameras = useMemo(() => {
    return cameras.filter((c) => {
      if (siteFilter && c.site_id !== siteFilter) return false;
      if (areaFilter && c.area_id !== areaFilter) return false;
      if (zoneFilter && c.zone_id !== zoneFilter) return false;
      return true;
    });
  }, [cameras, siteFilter, areaFilter, zoneFilter]);

  // Refresh camera regions, truthful live status, summary, and recent F05 events
  const refreshAnalytics = useCallback(async () => {
    if (!selectedCameraId) {
      setRegions([]);
      setCameraStatus(null);
      setEvents([]);
      return;
    }
    try {
      const [regRes, statusRes, sumRes, evRes] = await Promise.all([
        api.analyticsRegions({
          camera_inventory_id: selectedCameraId,
          status: showArchived ? 'ALL' : 'ACTIVE',
          limit: 100,
        }),
        api.cameraAnalyticsStatus(selectedCameraId, 24),
        api.analyticsSummary({
          site_id: siteFilter || undefined,
          area_id: areaFilter || undefined,
          zone_id: zoneFilter || undefined,
          camera_inventory_id: selectedCameraId,
          window_hours: 24,
        }),
        api.analyticsEvents({
          camera_inventory_id: selectedCameraId,
          window_hours: 168,
          limit: 30,
        }),
      ]);
      setRegions(regRes.items || []);
      setCameraStatus(statusRes);
      setSummary(sumRes);
      setEvents(evRes.items || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not refresh camera analytics.');
    }
  }, [selectedCameraId, showArchived, siteFilter, areaFilter, zoneFilter]);

  useEffect(() => {
    void refreshAnalytics();
  }, [refreshAnalytics]);

  // Switch selected camera with unsaved-changes confirmation + preview cleanup
  const handleSelectCamera = async (nextCamId: string) => {
    if (nextCamId === selectedCameraId) return;
    if (isDirty) {
      const ok = await confirm({
        title: 'Discard unsaved zone changes?',
        message: 'You have unsaved geometry or rule edits on the current camera. Switching cameras will discard them.',
        confirmLabel: 'Discard Changes',
        cancelLabel: 'Keep Editing',
        tone: 'warn',
      });
      if (!ok) return;
    }
    if (activePreviewCamRef.current) {
      void releaseActivePreview(activePreviewCamRef.current);
      activePreviewCamRef.current = null;
    }
    setPreviewActive(false);
    setPreviewError(null);
    setDraft(null);
    setUndoStack([]);
    setSelectedVertexIdx(null);
    setIsDirty(false);
    setSelectedCameraId(nextCamId);
  };

  // On-demand camera preview toggle reusing F03 StreamSessionManager
  const handleTogglePreview = async () => {
    if (!selectedCamera) return;
    if (previewActive) {
      setPreviewActive(false);
      const prevCam = activePreviewCamRef.current;
      activePreviewCamRef.current = null;
      await releaseActivePreview(prevCam);
      return;
    }
    if (!selectedCamera.preview_available) {
      setPreviewError(
        `Live preview is unavailable for ${selectedCamera.name} (connection state: ${selectedCamera.connection_state}). Configure RTSP/ONVIF in Sites & Cameras first.`,
      );
      return;
    }
    setPreviewLoading(true);
    setPreviewError(null);
    try {
      await api.startCameraPreview(selectedCamera.id, 'substream');
      activePreviewCamRef.current = selectedCamera.id;
      setPreviewCacheKey(Date.now());
      setPreviewActive(true);
    } catch (err) {
      setPreviewError(err instanceof Error ? err.message : 'Could not start bounded camera preview.');
    } finally {
      setPreviewLoading(false);
    }
  };

  // Start new polygon or virtual line draft
  const startNewRegion = async (geometryType: GeometryKind) => {
    if (!selectedCamera) return;
    if (isDirty) {
      const ok = await confirm({
        title: 'Discard unsaved zone changes?',
        message: 'Starting a new region will replace your current unsaved geometry and rule edits.',
        confirmLabel: 'Discard Changes',
        cancelLabel: 'Keep Editing',
        tone: 'warn',
      });
      if (!ok) return;
    }
    setDraft(defaultDraft(geometryType, selectedCamera.area_id || '', selectedCamera.zone_id || ''));
    setUndoStack([]);
    setSelectedVertexIdx(null);
    setIsDirty(true);
    setNotice(null);
    setError(null);
  };

  const openEditRegion = async (reg: AnalyticsRegionRecord) => {
    setZoneTab('workspace');
    if (isDirty) {
      const ok = await confirm({
        title: 'Discard unsaved zone changes?',
        message: `Loading "${reg.name}" into the editor will discard your current unsaved changes.`,
        confirmLabel: 'Discard Changes',
        cancelLabel: 'Keep Editing',
        tone: 'warn',
      });
      if (!ok) return;
    }
    setDraft(draftFromRegion(reg));
    setUndoStack([]);
    setSelectedVertexIdx(null);
    setIsDirty(false);
    setNotice(null);
    setError(null);
  };

  const cancelDraft = async () => {
    if (isDirty) {
      const ok = await confirm({
        title: 'Discard unsaved zone changes?',
        message: 'Closing the editor now will discard your unsaved geometry and rule changes.',
        confirmLabel: 'Discard Changes',
        cancelLabel: 'Keep Editing',
        tone: 'warn',
      });
      if (!ok) return;
    }
    setDraft(null);
    setUndoStack([]);
    setSelectedVertexIdx(null);
    setIsDirty(false);
  };

  const pushPoints = (nextPoints: NormalizedPoint[]) => {
    setDraft((prev) => {
      if (!prev) return prev;
      setUndoStack((stk) => [...stk.slice(-24), prev.points]);
      return { ...prev, points: nextPoints };
    });
    setIsDirty(true);
  };

  const handleUndo = () => {
    if (undoStack.length === 0 || !draft) return;
    const prevPoints = undoStack[undoStack.length - 1];
    setUndoStack((stk) => stk.slice(0, -1));
    setDraft({ ...draft, points: prevPoints });
    setSelectedVertexIdx(null);
    setIsDirty(true);
  };

  // Click on canvas to append vertex (respecting object-fit: contain letterboxing)
  const handleStageClick = (ev: ReactMouseEvent<SVGSVGElement>) => {
    if (!draft || !canManage) return;
    const rect = ev.currentTarget.getBoundingClientRect();
    const localX = ev.clientX - rect.left;
    const localY = ev.clientY - rect.top;
    const pt = displayToNormalized(localX, localY, rect.width, rect.height, imageSize.w, imageSize.h);

    if (draft.geometryType === 'LINE') {
      if (draft.points.length >= 2) {
        // Replace Point B when 2 points already exist
        pushPoints([draft.points[0], pt]);
        setSelectedVertexIdx(1);
      } else {
        pushPoints([...draft.points, pt]);
        setSelectedVertexIdx(draft.points.length);
      }
      return;
    }
    if (draft.points.length >= 64) {
      setError('Maximum 64 vertices reached.');
      return;
    }
    pushPoints([...draft.points, pt]);
    setSelectedVertexIdx(draft.points.length);
  };

  // Keyboard accessibility for nudging / deleting selected vertex
  const handleStageKeyDown = (ev: ReactKeyboardEvent<HTMLDivElement>) => {
    if (!draft || !canManage || selectedVertexIdx === null) return;
    const step = ev.shiftKey ? 0.05 : 0.01;
    if (ev.key === 'ArrowLeft') {
      ev.preventDefault();
      pushPoints(nudgeVertex(draft.points, selectedVertexIdx, -step, 0));
    } else if (ev.key === 'ArrowRight') {
      ev.preventDefault();
      pushPoints(nudgeVertex(draft.points, selectedVertexIdx, step, 0));
    } else if (ev.key === 'ArrowUp') {
      ev.preventDefault();
      pushPoints(nudgeVertex(draft.points, selectedVertexIdx, 0, -step));
    } else if (ev.key === 'ArrowDown') {
      ev.preventDefault();
      pushPoints(nudgeVertex(draft.points, selectedVertexIdx, 0, step));
    } else if (ev.key === 'Delete' || ev.key === 'Backspace') {
      ev.preventDefault();
      const next = draft.points.filter((_, i) => i !== selectedVertexIdx);
      pushPoints(next);
      setSelectedVertexIdx(next.length > 0 ? Math.min(selectedVertexIdx, next.length - 1) : null);
    }
  };

  const draftValidation = useMemo(() => {
    if (!draft) return { valid: false, error: null };
    return validateDraftGeometry(draft.geometryType, draft.points);
  }, [draft]);

  const handleSaveDraft = async () => {
    if (!draft || !selectedCamera || !canManage) return;
    if (!draftValidation.valid) {
      setError(draftValidation.error || 'Geometry is invalid.');
      return;
    }
    if (!draft.name.trim()) {
      setError('Region name is required.');
      return;
    }
    if (draft.enabledRules.length === 0) {
      setError('Select at least one analytics rule.');
      return;
    }

    setSaving(true);
    setError(null);
    setNotice(null);

    const geometryPayload: Record<string, unknown> =
      draft.geometryType === 'LINE'
        ? {
            points: draft.points,
            side_a_label: draft.sideALabel.trim() || 'Side A',
            side_b_label: draft.sideBLabel.trim() || 'Side B',
          }
        : {
            points: draft.points,
          };

    const occVal = draft.occupancyThreshold.trim();
    const rulePayload: Record<string, unknown> = {
      enabled_rules: draft.enabledRules,
      eligible_classes: draft.eligibleClasses,
      line_direction: draft.lineDirection,
      anchor_policy: draft.anchorPolicy,
      dwell_threshold_seconds: Number(draft.dwellThresholdSeconds) || 10,
      occupancy_threshold: occVal ? Number(occVal) : null,
      min_confidence: Number(draft.minConfidence),
      cooldown_seconds: Number(draft.cooldownSeconds),
      debounce_observations: Number(draft.debounceObservations),
      max_continuity_gap_seconds: Number(draft.maxContinuityGapSeconds),
      stale_timeout_seconds: Number(draft.staleTimeoutSeconds),
      severity: draft.severity,
    };

    try {
      if (draft.editingId) {
        const updated = await api.updateAnalyticsRegion(draft.editingId, {
          expected_config_version: draft.expectedConfigVersion ?? undefined,
          area_id: draft.areaId || null,
          site_zone_id: draft.siteZoneId || null,
          name: draft.name.trim(),
          description: draft.description.trim() || null,
          geometry: geometryPayload,
          rule_config: rulePayload,
          enabled: draft.enabled,
        });
        setNotice(`Updated "${updated.name}" (config version v${updated.config_version}).`);
      } else {
        const created = await api.createAnalyticsRegion({
          camera_inventory_id: selectedCamera.id,
          area_id: draft.areaId || null,
          site_zone_id: draft.siteZoneId || null,
          name: draft.name.trim(),
          description: draft.description.trim() || null,
          geometry_type: draft.geometryType,
          geometry: geometryPayload,
          rule_config: rulePayload,
          enabled: draft.enabled,
        });
        setNotice(`Created "${created.name}" on ${selectedCamera.name}.`);
      }
      setDraft(null);
      setUndoStack([]);
      setSelectedVertexIdx(null);
      setIsDirty(false);
      playAudioCue('taskComplete');
      await refreshAnalytics();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save analytics region.');
    } finally {
      setSaving(false);
    }
  };

  const handleSaveDraftRef = useRef(handleSaveDraft);
  handleSaveDraftRef.current = handleSaveDraft;

  // Support Ctrl+S desktop shortcut while editing a zone or line draft
  useEffect(() => {
    const onShortcutSave = () => {
      if (draft && !saving) {
        void handleSaveDraftRef.current();
      }
    };
    window.addEventListener(SHORTCUT_SAVE_EVENT, onShortcutSave);
    return () => window.removeEventListener(SHORTCUT_SAVE_EVENT, onShortcutSave);
  }, [draft, saving]);

  const handleToggleRegionEnabled = async (reg: AnalyticsRegionRecord) => {
    if (!canManage) return;
    setError(null);
    try {
      await api.updateAnalyticsRegion(reg.id, {
        expected_config_version: reg.config_version,
        enabled: !reg.enabled,
      });
      setNotice(`${reg.enabled ? 'Disabled' : 'Enabled'} "${reg.name}".`);
      await refreshAnalytics();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not update region state.');
    }
  };

  const handleArchiveRestore = async (reg: AnalyticsRegionRecord) => {
    if (!canManage) return;
    setError(null);
    try {
      if (reg.status === 'ACTIVE') {
        await api.archiveAnalyticsRegion(reg.id);
        setNotice(`Archived "${reg.name}". Historical monitoring events remain intact.`);
      } else {
        await api.restoreAnalyticsRegion(reg.id);
        setNotice(`Restored "${reg.name}" (remains disabled until explicitly enabled).`);
      }
      await refreshAnalytics();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not update region archive status.');
    }
  };

  const handleEvaluateJob = async () => {
    if (!selectedCamera || !selectedJobId || !canManage) return;
    setEvaluatingJob(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.evaluateJobAnalytics(selectedJobId, selectedCamera.id);
      setNotice(
        `Evaluated ${res.observations_evaluated} recorded observation(s) across ${res.evaluated_regions} region(s) with zero extra AI inference: ${res.events_created} new event(s) derived.`,
      );
      await refreshAnalytics();
      if (res.events_created > 0) {
        setZoneTab('events');
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not evaluate recorded analysis job.');
    } finally {
      setEvaluatingJob(false);
    }
  };

  // Compute SVG display points for saved regions and active draft
  const containRect = useMemo(
    () => computeContainRect(stageSize.w, stageSize.h, imageSize.w, imageSize.h),
    [stageSize, imageSize],
  );

  const toPx = useCallback(
    (pt: NormalizedPoint) =>
      normalizedToDisplay(pt, stageSize.w, stageSize.h, imageSize.w, imageSize.h),
    [stageSize, imageSize],
  );

  const [zoneTab, setZoneTab] = useState<'workspace' | 'status' | 'events'>('workspace');

  const overallBadge = statusMeta(cameraStatus?.overall_status || 'not_configured');
  const availableClasses = meta?.classes || ['person', 'car', 'fire', 'smoke'];

  const zoneTabs: SubTab<'workspace' | 'status' | 'events'>[] = [
    { id: 'workspace', label: 'Canvas & Zones', icon: Pentagon, badge: regions.length },
    { id: 'status', label: 'Status & Testing', icon: Activity, badge: cameraStatus?.enabled_regions ?? 0 },
    { id: 'events', label: 'Zone Events', icon: Bell, badge: events.length },
  ];

  const zoneHeaderActions = (
    <>
      <button type="button" className="btn btn-secondary btn-sm" onClick={() => void refreshAnalytics()}>
        <RefreshCw size={14} /> Refresh
      </button>
      <InfoHint
        title="About zone coordinates"
        text={
          meta?.coordinate_frame_note ||
          'Regions are drawn relative to each camera image. Movement direction is image-relative and does not represent calibrated real-world distance.'
        }
      />
    </>
  );

  if (loading) {
    return (
      <div className="view f05-page">
        <SecondaryHeader
          tabs={zoneTabs}
          activeTab={zoneTab}
          onTabChange={setZoneTab}
          actions={zoneHeaderActions}
        />
        <LoadingIndicator label="Loading sites, camera inventory, and model classes..." />
      </div>
    );
  }

  return (
    <div className="view f05-page">
      <SecondaryHeader
        tabs={zoneTabs}
        activeTab={zoneTab}
        onTabChange={setZoneTab}
        actions={zoneHeaderActions}
      />

      {notice ? <Notice kind="success">{notice}</Notice> : null}
      {error ? <Notice kind="error">{error}</Notice> : null}

      {/* Scope & Camera Selector */}
      <div className="panel f05-filter-bar">
        <label className="f05-field">
          <span>Site</span>
          <select
            value={siteFilter}
            onChange={(e) => {
              setSiteFilter(e.target.value);
              setAreaFilter('');
              setZoneFilter('');
            }}
          >
            <option value="">All sites</option>
            {sites.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name} ({s.code})
              </option>
            ))}
          </select>
        </label>

        <label className="f05-field">
          <span>Area</span>
          <select
            value={areaFilter}
            onChange={(e) => setAreaFilter(e.target.value)}
            disabled={!activeSiteId}
          >
            <option value="">All areas</option>
            {areas.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </select>
        </label>

        <label className="f05-field">
          <span>Site Zone</span>
          <select
            value={zoneFilter}
            onChange={(e) => setZoneFilter(e.target.value)}
            disabled={!activeSiteId}
          >
            <option value="">All zones</option>
            {zones.map((z) => (
              <option key={z.id} value={z.id}>
                {z.name}
              </option>
            ))}
          </select>
        </label>

        <label className="f05-field f05-field-grow">
          <span>Camera</span>
          <select
            value={selectedCameraId}
            onChange={(e) => handleSelectCamera(e.target.value)}
          >
            {filteredCameras.length === 0 ? (
              <option value="">No active cameras match filter</option>
            ) : (
              filteredCameras.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name} ({c.code}) · {c.site_name || 'Site'} [{c.connection_state}]
                </option>
              ))
            )}
          </select>
        </label>
      </div>

      {!selectedCamera ? (
        <EmptyState
          icon={Camera}
          title="Select or register a camera first"
          description="Register an active camera in Sites & Cameras before drawing camera-relative polygons or virtual lines."
          action={
            <button type="button" className="btn btn-primary" onClick={() => onNavigate('sites')}>
              Open Sites &amp; Cameras
            </button>
          }
        />
      ) : (
        <>
          {/* Truthful Live Status Summary Strip (Status & Evaluation tab) */}
          {zoneTab === 'status' ? (
            <>
              <div className="f05-kpi-grid">
                <div className="panel f05-kpi-card">
                  <span className="f05-kpi-label">Analytics state</span>
                  <div className="f05-kpi-value-row">
                    <StatusBadge tone={overallBadge.tone}>{overallBadge.label}</StatusBadge>
                  </div>
                  <small className="f05-muted">
                    Camera link: {cameraStatus?.connection_state || selectedCamera.connection_state}
                  </small>
                </div>

                <div className="panel f05-kpi-card">
                  <span className="f05-kpi-label">Configured / Enabled</span>
                  <strong className="f05-kpi-number">
                    {cameraStatus?.configured_regions ?? 0} / {cameraStatus?.enabled_regions ?? 0}
                  </strong>
                  <small className="f05-muted">Active regions on {selectedCamera.code}</small>
                </div>

                <div className="panel f05-kpi-card">
                  <span className="f05-kpi-label">Evaluating Occupancy</span>
                  <strong className="f05-kpi-number">
                    {summary && summary.evaluating_occupancy_sum !== null
                      ? summary.evaluating_occupancy_sum
                      : 'N/A'}
                  </strong>
                  <small className="f05-muted">
                    {summary && summary.evaluating_regions > 0
                      ? `${summary.evaluating_regions} evaluating region(s)`
                      : 'No live evaluating observations'}
                  </small>
                </div>

                <div className="panel f05-kpi-card">
                  <span className="f05-kpi-label">Zone Events (24h)</span>
                  <strong className="f05-kpi-number">
                    {Object.values(cameraStatus?.event_counts_by_type || {}).reduce((a, b) => a + b, 0)}
                  </strong>
                  <small className="f05-muted">AI-detected until reviewed</small>
                </div>
              </div>

              {canManage ? (
                <TechnicalDetails summary="Advanced: Test zones on a completed video recording">
                  <section className="panel f05-job-eval-box">
                    <div className="f05-job-eval-title">
                      <Video size={15} /> Evaluate Completed Video Job
                    </div>
                    <p className="f05-muted">
                      Tests enabled zones over saved video tracks without re-running detection models.
                    </p>
                    <div className="f05-job-eval-row">
                      <select
                        value={selectedJobId}
                        onChange={(e) => setSelectedJobId(e.target.value)}
                        disabled={jobs.length === 0}
                      >
                        {jobs.length === 0 ? (
                          <option value="">No completed video jobs available</option>
                        ) : (
                          jobs.map((j) => (
                            <option key={String(j.id)} value={String(j.id)}>
                              {String(j.source_filename || j.filename || j.id)}
                            </option>
                          ))
                        )}
                      </select>
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        onClick={() => void handleEvaluateJob()}
                        disabled={!selectedJobId || evaluatingJob || regions.filter((r) => r.enabled && r.status === 'ACTIVE').length === 0}
                      >
                        <Plus size={14} /> {evaluatingJob ? 'Evaluating...' : 'Evaluate'}
                      </button>
                    </div>
                  </section>
                </TechnicalDetails>
              ) : null}
            </>
          ) : null}

          {/* Main Workspace Grid: Interactive Canvas + Config/Region Panel */}
          {zoneTab === 'workspace' ? (
          <div className="f05-workspace-grid">
            {/* Left: Camera Stage & SVG Overlay Editor */}
            <section className="panel f05-stage-panel">
              <div className="f05-panel-header">
                <div>
                  <h3>Camera Geometry Canvas · {selectedCamera.name}</h3>
                  <p className="f05-muted">
                    Normalized [0.0, 1.0] camera-image coordinates.{' '}
                    {draft
                      ? 'Click on the frame to place vertices. Select a vertex and use Arrow keys to nudge or Delete to remove.'
                      : 'Choose New Polygon or New Virtual Line to draw on this camera.'}
                  </p>
                </div>
                <div className="f05-btn-group">
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => void handleTogglePreview()}
                    disabled={previewLoading}
                  >
                    {previewActive ? <Square size={14} /> : <Play size={14} />}
                    {previewLoading
                      ? 'Starting...'
                      : previewActive
                        ? 'Stop preview'
                        : 'Load live preview'}
                  </button>
                  {canManage && !draft ? (
                    <>
                      <button
                        type="button"
                        className="btn btn-primary"
                        onClick={() => startNewRegion('POLYGON')}
                      >
                        <Pentagon size={14} /> New polygon
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary"
                        onClick={() => startNewRegion('LINE')}
                      >
                        <Slash size={14} /> New line
                      </button>
                    </>
                  ) : null}
                </div>
              </div>

              {previewError ? <Notice kind="info">{previewError}</Notice> : null}

              <div
                ref={stageRef}
                className="f05-stage"
                tabIndex={0}
                onKeyDown={handleStageKeyDown}
                aria-label="Camera analytics geometry canvas"
              >
                {previewActive ? (
                  <img
                    className="f05-stage-media"
                    src={api.cameraPreviewUrl(selectedCamera.id, 'substream', previewCacheKey)}
                    alt={`Live substream preview of ${selectedCamera.name}`}
                    onLoad={(e) => {
                      const img = e.currentTarget;
                      if (img.naturalWidth > 0 && img.naturalHeight > 0) {
                        setImageSize({ w: img.naturalWidth, h: img.naturalHeight });
                      }
                    }}
                    onError={() => {
                      setPreviewError(
                        'Live preview frame could not be loaded. Verify the camera RTSP stream or global 4-stream capacity.',
                      );
                    }}
                  />
                ) : (
                  <div className="f05-stage-placeholder">
                    <VideoOff size={28} />
                    <strong>Reference frame not active</strong>
                    <span>
                      {selectedCamera.preview_available
                        ? 'Click "Load live preview" to open an on-demand bounded substream (respects global 4-stream cap) or draw in normalized [0–1] reference space.'
                        : 'Camera stream is not connected. You can inspect or pre-configure normalized [0–1] coordinates, and calibrate against a live frame once connected.'}
                    </span>
                  </div>
                )}

                {/* Aspect-ratio-aware SVG overlay */}
                <svg
                  className={`f05-svg-overlay ${draft && canManage ? 'f05-svg-drawing' : ''}`}
                  width={stageSize.w}
                  height={stageSize.h}
                  viewBox={`0 0 ${stageSize.w} ${stageSize.h}`}
                  onClick={handleStageClick}
                >
                  {/* Reference normalized frame border */}
                  <rect
                    x={containRect.offsetX}
                    y={containRect.offsetY}
                    width={containRect.renderedWidth}
                    height={containRect.renderedHeight}
                    className="f05-frame-bounds"
                  />

                  {/* Existing saved regions (skip the one being edited) */}
                  {regions
                    .filter((r) => r.status === 'ACTIVE' && r.id !== draft?.editingId)
                    .map((reg) => {
                      const pts = (reg.geometry.points || []).map((p) => toPx([p[0], p[1]]));
                      if (reg.geometry_type === 'POLYGON' && pts.length >= 3) {
                        const polyStr = pts.map((p) => `${p.x},${p.y}`).join(' ');
                        const cx = pts.reduce((a, p) => a + p.x, 0) / pts.length;
                        const cy = pts.reduce((a, p) => a + p.y, 0) / pts.length;
                        return (
                          <g key={reg.id} className={reg.enabled ? 'f05-saved-poly' : 'f05-saved-disabled'}>
                            <polygon points={polyStr} />
                            <text x={cx} y={cy} textAnchor="middle" className="f05-svg-label">
                              {reg.name}
                            </text>
                          </g>
                        );
                      }
                      if (reg.geometry_type === 'LINE' && pts.length === 2) {
                        const vec = computeLineDirectionVector(
                          reg.geometry.points[0],
                          reg.geometry.points[1],
                        );
                        const midPx = toPx(vec.mid);
                        const tipPx = toPx([
                          Math.max(0, Math.min(1, vec.mid[0] + vec.normal[0] * 0.06)),
                          Math.max(0, Math.min(1, vec.mid[1] + vec.normal[1] * 0.06)),
                        ]);
                        return (
                          <g key={reg.id} className={reg.enabled ? 'f05-saved-line' : 'f05-saved-disabled'}>
                            <line x1={pts[0].x} y1={pts[0].y} x2={pts[1].x} y2={pts[1].y} />
                            <line
                              x1={midPx.x}
                              y1={midPx.y}
                              x2={tipPx.x}
                              y2={tipPx.y}
                              className="f05-dir-arrow"
                            />
                            <text x={midPx.x} y={midPx.y - 8} textAnchor="middle" className="f05-svg-label">
                              {reg.name} ({reg.rule_config.line_direction})
                            </text>
                          </g>
                        );
                      }
                      return null;
                    })}

                  {/* Active Draft Geometry */}
                  {draft && draft.points.length > 0 ? (() => {
                    const dpts = draft.points.map((p) => toPx(p));
                    return (
                      <g className={draftValidation.valid ? 'f05-draft-valid' : 'f05-draft-invalid'}>
                        {draft.geometryType === 'POLYGON' && dpts.length >= 3 ? (
                          <polygon points={dpts.map((p) => `${p.x},${p.y}`).join(' ')} />
                        ) : null}
                        {dpts.length >= 2 ? (
                          <polyline
                            points={dpts.map((p) => `${p.x},${p.y}`).join(' ')}
                            fill="none"
                          />
                        ) : null}
                        {draft.geometryType === 'LINE' && draft.points.length === 2 ? (() => {
                          const vec = computeLineDirectionVector(draft.points[0], draft.points[1]);
                          const midPx = toPx(vec.mid);
                          const tipPx = toPx([
                            Math.max(0, Math.min(1, vec.mid[0] + vec.normal[0] * 0.07)),
                            Math.max(0, Math.min(1, vec.mid[1] + vec.normal[1] * 0.07)),
                          ]);
                          return (
                            <g>
                              <line x1={midPx.x} y1={midPx.y} x2={tipPx.x} y2={tipPx.y} className="f05-dir-arrow" />
                              <text x={tipPx.x} y={tipPx.y - 6} textAnchor="middle" className="f05-svg-label">
                                {draft.sideALabel} → {draft.sideBLabel}
                              </text>
                            </g>
                          );
                        })() : null}
                        {dpts.map((p, idx) => (
                          <g
                            key={`v-${idx}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              setSelectedVertexIdx(idx);
                            }}
                            style={{ cursor: 'pointer' }}
                          >
                            <circle
                              cx={p.x}
                              cy={p.y}
                              r={selectedVertexIdx === idx ? 7 : 5}
                              className={selectedVertexIdx === idx ? 'f05-vertex-selected' : 'f05-vertex'}
                            />
                            <text x={p.x + 8} y={p.y - 6} className="f05-svg-label">
                              {draft.geometryType === 'LINE' ? (idx === 0 ? 'A' : 'B') : idx + 1}
                            </text>
                          </g>
                        ))}
                      </g>
                    );
                  })() : null}
                </svg>
              </div>

              {/* Draft Canvas Toolbar */}
              {draft ? (
                <div className="f05-draft-bar">
                  <div className="f05-btn-group">
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={handleUndo}
                      disabled={undoStack.length === 0}
                    >
                      <Undo2 size={14} /> Undo
                    </button>
                    {draft.geometryType === 'LINE' && draft.points.length === 2 ? (
                      <button
                        type="button"
                        className="btn btn-secondary"
                        onClick={() => pushPoints(swapLineEndpoints(draft.points))}
                      >
                        <ArrowLeftRight size={14} /> Swap A ↔ B
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={() => {
                        pushPoints([]);
                        setSelectedVertexIdx(null);
                      }}
                      disabled={draft.points.length === 0}
                    >
                      <Trash2 size={14} /> Clear points
                    </button>
                    {selectedVertexIdx !== null && draft.points[selectedVertexIdx] ? (
                      <button
                        type="button"
                        className="btn btn-secondary"
                        onClick={() => {
                          const next = draft.points.filter((_, i) => i !== selectedVertexIdx);
                          pushPoints(next);
                          setSelectedVertexIdx(null);
                        }}
                      >
                        Remove vertex #{selectedVertexIdx + 1}
                      </button>
                    ) : null}
                  </div>
                  <div className="f05-validation-pill">
                    {draftValidation.valid ? (
                      <StatusBadge tone="good">
                        <CheckCircle2 size={12} /> Valid {draft.geometryType.toLowerCase()} ({draft.points.length} pts)
                      </StatusBadge>
                    ) : (
                      <StatusBadge tone="warn">
                        {draftValidation.error || 'Place vertices on the canvas'}
                      </StatusBadge>
                    )}
                  </div>
                </div>
              ) : null}

            </section>

            {/* Right: Either Draft Editor Form OR Configured Regions & Live Snapshots */}
            <aside className="panel f05-side-panel">
              {draft ? (
                <div className="f05-editor-form">
                  <div className="f05-panel-header">
                    <h3>
                      {draft.editingId ? 'Edit' : 'New'}{' '}
                      {draft.geometryType === 'POLYGON' ? 'Analytics Polygon' : 'Virtual Line'}
                    </h3>
                    <button type="button" className="btn btn-secondary" onClick={cancelDraft}>
                      Cancel
                    </button>
                  </div>

                  <label className="f05-field">
                    <span>Region name</span>
                    <input
                      type="text"
                      value={draft.name}
                      maxLength={160}
                      onChange={(e) => {
                        setDraft({ ...draft, name: e.target.value });
                        setIsDirty(true);
                      }}
                    />
                  </label>

                  <label className="f05-field">
                    <span>Description (optional)</span>
                    <input
                      type="text"
                      value={draft.description}
                      maxLength={1000}
                      onChange={(e) => {
                        setDraft({ ...draft, description: e.target.value });
                        setIsDirty(true);
                      }}
                    />
                  </label>

                  <div className="f05-two-col">
                    <label className="f05-field">
                      <span>Linked Area</span>
                      <select
                        value={draft.areaId}
                        onChange={(e) => {
                          setDraft({ ...draft, areaId: e.target.value });
                          setIsDirty(true);
                        }}
                      >
                        <option value="">Camera default</option>
                        {areas.map((a) => (
                          <option key={a.id} value={a.id}>
                            {a.name}
                          </option>
                        ))}
                      </select>
                    </label>

                    <label className="f05-field">
                      <span>Linked Site Zone</span>
                      <select
                        value={draft.siteZoneId}
                        onChange={(e) => {
                          setDraft({ ...draft, siteZoneId: e.target.value });
                          setIsDirty(true);
                        }}
                      >
                        <option value="">Camera default</option>
                        {zones.map((z) => (
                          <option key={z.id} value={z.id}>
                            {z.name}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>

                  {draft.geometryType === 'LINE' ? (
                    <div className="f05-two-col">
                      <label className="f05-field">
                        <span>Side A label</span>
                        <input
                          type="text"
                          value={draft.sideALabel}
                          maxLength={60}
                          onChange={(e) => {
                            setDraft({ ...draft, sideALabel: e.target.value });
                            setIsDirty(true);
                          }}
                        />
                      </label>
                      <label className="f05-field">
                        <span>Side B label</span>
                        <input
                          type="text"
                          value={draft.sideBLabel}
                          maxLength={60}
                          onChange={(e) => {
                            setDraft({ ...draft, sideBLabel: e.target.value });
                            setIsDirty(true);
                          }}
                        />
                      </label>
                    </div>
                  ) : null}

                  {/* Enabled Rules */}
                  <div className="f05-field">
                    <span>Analytics rules</span>
                    <div className="f05-chip-row">
                      {(meta?.supported_rule_types[draft.geometryType] ||
                        (draft.geometryType === 'POLYGON'
                          ? ['occupancy', 'entry', 'exit', 'dwell']
                          : ['line_crossing'])
                      ).map((ruleKey) => {
                        const checked = draft.enabledRules.includes(ruleKey);
                        return (
                          <label key={ruleKey} className={`f05-chip ${checked ? 'active' : ''}`}>
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={(e) => {
                                const next = e.target.checked
                                  ? [...draft.enabledRules, ruleKey]
                                  : draft.enabledRules.filter((r) => r !== ruleKey);
                                setDraft({ ...draft, enabledRules: next });
                                setIsDirty(true);
                              }}
                            />
                            <span>{ruleKey.replace(/_/g, ' ')}</span>
                          </label>
                        );
                      })}
                    </div>
                  </div>

                  {/* Real Model Classes */}
                  <div className="f05-field">
                    <span>Eligible object classes (empty = all supported classes)</span>
                    <div className="f05-chip-row f05-chip-scroll">
                      {availableClasses.slice(0, 24).map((cls) => {
                        const checked = draft.eligibleClasses.includes(cls);
                        return (
                          <label key={cls} className={`f05-chip ${checked ? 'active' : ''}`}>
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={(e) => {
                                const next = e.target.checked
                                  ? [...draft.eligibleClasses, cls]
                                  : draft.eligibleClasses.filter((c) => c !== cls);
                                setDraft({ ...draft, eligibleClasses: next });
                                setIsDirty(true);
                              }}
                            />
                            <span>{cls}</span>
                          </label>
                        );
                      })}
                    </div>
                  </div>

                  {/* Rule Parameters */}
                  <div className="f05-two-col">
                    {draft.geometryType === 'LINE' ? (
                      <label className="f05-field">
                        <span>Crossing direction</span>
                        <select
                          value={draft.lineDirection}
                          onChange={(e) => {
                            setDraft({
                              ...draft,
                              lineDirection: e.target.value as 'A_TO_B' | 'B_TO_A' | 'BOTH',
                            });
                            setIsDirty(true);
                          }}
                        >
                          <option value="BOTH">Both directions</option>
                          <option value="A_TO_B">A → B only</option>
                          <option value="B_TO_A">B → A only</option>
                        </select>
                      </label>
                    ) : (
                      <label className="f05-field">
                        <span>Dwell threshold (s)</span>
                        <input
                          type="number"
                          min={1}
                          max={86400}
                          step={1}
                          value={draft.dwellThresholdSeconds}
                          onChange={(e) => {
                            setDraft({ ...draft, dwellThresholdSeconds: Number(e.target.value) });
                            setIsDirty(true);
                          }}
                        />
                      </label>
                    )}

                    <label className="f05-field">
                      <span>Severity</span>
                      <select
                        value={draft.severity}
                        onChange={(e) => {
                          setDraft({ ...draft, severity: e.target.value });
                          setIsDirty(true);
                        }}
                      >
                        {(meta?.severities || ['informational', 'low', 'medium', 'high', 'critical']).map(
                          (sev) => (
                            <option key={sev} value={sev}>
                              {sev}
                            </option>
                          ),
                        )}
                      </select>
                    </label>
                  </div>

                  <div className="f05-two-col">
                    <label className="f05-field">
                      <span>Min confidence</span>
                      <input
                        type="number"
                        min={0}
                        max={1}
                        step={0.05}
                        value={draft.minConfidence}
                        onChange={(e) => {
                          setDraft({ ...draft, minConfidence: Number(e.target.value) });
                          setIsDirty(true);
                        }}
                      />
                    </label>

                    <label className="f05-field">
                      <span>Cooldown (s)</span>
                      <input
                        type="number"
                        min={0}
                        max={3600}
                        step={1}
                        value={draft.cooldownSeconds}
                        onChange={(e) => {
                          setDraft({ ...draft, cooldownSeconds: Number(e.target.value) });
                          setIsDirty(true);
                        }}
                      />
                    </label>
                  </div>

                  <div className="f05-two-col">
                    <label className="f05-field">
                      <span>Debounce obs</span>
                      <input
                        type="number"
                        min={1}
                        max={15}
                        step={1}
                        value={draft.debounceObservations}
                        onChange={(e) => {
                          setDraft({ ...draft, debounceObservations: Number(e.target.value) });
                          setIsDirty(true);
                        }}
                      />
                    </label>

                    <label className="f05-field">
                      <span>Anchor point</span>
                      <select
                        value={draft.anchorPolicy}
                        onChange={(e) => {
                          setDraft({
                            ...draft,
                            anchorPolicy: e.target.value as 'bottom_center' | 'centroid',
                          });
                          setIsDirty(true);
                        }}
                      >
                        <option value="bottom_center">Bottom center (feet/wheels)</option>
                        <option value="centroid">Bounding box centroid</option>
                      </select>
                    </label>
                  </div>

                  {draft.geometryType === 'POLYGON' ? (
                    <label className="f05-field">
                      <span>Occupancy alert threshold (optional count)</span>
                      <input
                        type="number"
                        min={1}
                        max={500}
                        placeholder="Leave empty for tracking only"
                        value={draft.occupancyThreshold}
                        onChange={(e) => {
                          setDraft({ ...draft, occupancyThreshold: e.target.value });
                          setIsDirty(true);
                        }}
                      />
                    </label>
                  ) : null}

                  <label className="f05-toggle-row">
                    <input
                      type="checkbox"
                      checked={draft.enabled}
                      onChange={(e) => {
                        setDraft({ ...draft, enabled: e.target.checked });
                        setIsDirty(true);
                      }}
                    />
                    <span>Enable analytics evaluation immediately</span>
                  </label>

                  <div className="f05-editor-footer">
                    <button
                      type="button"
                      className="btn btn-primary"
                      onClick={() => void handleSaveDraft()}
                      disabled={saving || !draftValidation.valid}
                    >
                      <Save size={15} /> {saving ? 'Saving...' : 'Save region'}
                    </button>
                  </div>
                </div>
              ) : (
                <div className="f05-regions-list-wrap">
                  <div className="f05-panel-header">
                    <h3>Configured Regions ({regions.length})</h3>
                    <label className="f05-toggle-inline">
                      <input
                        type="checkbox"
                        checked={showArchived}
                        onChange={(e) => setShowArchived(e.target.checked)}
                      />
                      <span>Show archived</span>
                    </label>
                  </div>

                  {regions.length === 0 ? (
                    <EmptyState
                      icon={Pentagon}
                      title="No regions on this camera"
                      description="Draw a polygon zone or virtual tripwire line on the canvas to track occupancy, entry/exit, dwell, or crossings."
                    />
                  ) : (
                    <div className="f05-region-cards">
                      {regions.map((reg) => {
                        const snap = cameraStatus?.regions.find((s) => s.region_id === reg.id);
                        const st = statusMeta(
                          reg.status === 'ARCHIVED'
                            ? 'disabled'
                            : snap?.evaluation_state || (reg.enabled ? 'no_observations' : 'disabled'),
                        );
                        return (
                          <div key={reg.id} className="f05-region-card">
                            <div className="f05-region-card-top">
                              <div>
                                <strong>{reg.name}</strong>
                                <span className="f05-muted f05-small-meta">
                                  {reg.geometry_type} · v{reg.config_version} ·{' '}
                                  {reg.rule_config.enabled_rules.join(', ')}
                                </span>
                              </div>
                              <StatusBadge tone={st.tone}>{st.label}</StatusBadge>
                            </div>

                            <div className="f05-region-stats">
                              <span>
                                Classes:{' '}
                                {reg.rule_config.eligible_classes.length > 0
                                  ? reg.rule_config.eligible_classes.join(', ')
                                  : 'All'}
                              </span>
                              {reg.geometry_type === 'POLYGON' ? (
                                <span>
                                  Occupancy:{' '}
                                  <strong>
                                    {snap?.occupancy_available && snap.current_occupancy !== null
                                      ? snap.current_occupancy
                                      : 'Unavailable'}
                                  </strong>
                                </span>
                              ) : (
                                <span>Direction: {reg.rule_config.line_direction}</span>
                              )}
                            </div>

                            {canManage ? (
                              <div className="f05-region-actions">
                                {reg.status === 'ACTIVE' ? (
                                  <>
                                    <button
                                      type="button"
                                      className="btn btn-secondary btn-sm"
                                      onClick={() => openEditRegion(reg)}
                                    >
                                      Edit
                                    </button>
                                    <button
                                      type="button"
                                      className="btn btn-secondary btn-sm"
                                      onClick={() => void handleToggleRegionEnabled(reg)}
                                    >
                                      {reg.enabled ? 'Disable' : 'Enable'}
                                    </button>
                                  </>
                                ) : null}
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-sm"
                                  onClick={() => void handleArchiveRestore(reg)}
                                >
                                  {reg.status === 'ACTIVE' ? (
                                    <>
                                      <Archive size={13} /> Archive
                                    </>
                                  ) : (
                                    <>
                                      <RotateCcw size={13} /> Restore
                                    </>
                                  )}
                                </button>
                              </div>
                            ) : null}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              )}
            </aside>
          </div>
          ) : null}

          {/* Derived F05 Analytics Events Feed */}
          {zoneTab === 'events' ? (
          <section className="panel f05-events-panel">
            <div className="f05-panel-header">
              <div>
                <h3>Recent Zone &amp; Line Events ({events.length})</h3>
                <p className="f05-muted">
                  Generated when tracked objects enter, exit, dwell in, or cross configured regions.
                </p>
              </div>
              <button type="button" className="btn btn-secondary" onClick={() => onNavigate('events')}>
                <ExternalLink size={14} /> Open Events &amp; Reviews
              </button>
            </div>

            {events.length === 0 ? (
              <EmptyState
                icon={Activity}
                title="No derived zone or motion events yet"
                description="When live monitoring or recorded-video evaluation detects validated entries, exits, crossings, dwell thresholds, or occupancy thresholds, they appear here."
              />
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Event</th>
                      <th>Type</th>
                      <th>Region</th>
                      <th>Class</th>
                      <th>Severity</th>
                      <th>Review status</th>
                      <th>Timestamp quality</th>
                      <th>Occurred</th>
                    </tr>
                  </thead>
                  <tbody>
                    {events.map((ev) => (
                      <tr key={ev.id}>
                        <td>
                          <strong>{ev.title}</strong>
                          <div className="f05-muted f05-small-meta">{ev.explanation}</div>
                        </td>
                        <td>
                          <StatusBadge tone="blue">{eventTypeLabel(ev.event_type)}</StatusBadge>
                        </td>
                        <td>
                          {ev.region_name || '—'}
                          {ev.region_config_version ? (
                            <span className="f05-muted"> (v{ev.region_config_version})</span>
                          ) : null}
                        </td>
                        <td>{ev.object_class || '—'}</td>
                        <td>
                          <StatusBadge tone={severityTone(ev.severity)}>{ev.severity}</StatusBadge>
                        </td>
                        <td>
                          <StatusBadge
                            tone={
                              ev.effective_review_status === 'CONFIRMED'
                                ? 'good'
                                : ev.effective_review_status === 'FALSE_POSITIVE'
                                  ? 'bad'
                                  : 'neutral'
                            }
                          >
                            {ev.effective_review_status}
                          </StatusBadge>
                        </td>
                        <td>{ev.timestamp_quality}</td>
                        <td>
                          {ev.occurred_at ? new Date(ev.occurred_at).toLocaleString() : '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
          ) : null}
        </>
      )}
    </div>
  );
}
