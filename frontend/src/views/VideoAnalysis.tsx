import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type DragEvent,
} from 'react';
import { createPortal } from 'react-dom';
import {
  AlertCircle,
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock3,
  Cpu,
  Database,
  Download,
  Eye,
  FileJson,
  FileVideo,
  Film,
  FileSpreadsheet,
  Flame,
  FolderOpen,
  Layers,
  LayoutGrid,
  ListFilter,
  LoaderCircle,
  Maximize2,
  MessageSquareText,
  Minus,
  Move,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  Square,
  Trash2,
  Upload,
  UploadCloud,
  Volume2,
  VolumeX,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';

import {
  api,
  asList,
  type AiContainmentSummary,
  type Analysis,
  type AnalysisDetection,
  type AnalysisFrameResult,
  type BatchUploadFileResult,
  type ContextualFeedResponse,
  type DatasetCatalogueResponse,
  type DatasetVideoItem,
  type HumanReviewAnnotation,
  type HumanReviewEvent,
  type JobObservationsResponse,
  type Model,
  type ProposedTemporalEvent,
  type QueueSnapshotResponse,
  type User,
  type VideoClassification,
} from '../services/api';
import AnalysisVideoWall from './AnalysisVideoWall';
import type { AnalysisWallHandoff } from '../services/analysisWallLayout';
import { ContextualVideoOverlay } from '../components/ContextualVideoOverlay';
import {
  loadContextualOverlayEnabled,
  persistContextualOverlayEnabled,
} from '../services/contextualOverlay';
import {
  EmptyState,
  LoadingIndicator,
  Modal,
  Notice,
  SecondaryHeader,
  StatusBadge,
} from '../components/ui';
import { TechnicalDetails, useUiMode } from '../components/Disclosure';
import { AiProvenanceBanner } from '../components/AiProvenanceBanner';
import { useConfirm } from '../components/ConfirmDialog';
import { playAudioCue } from '../services/audioFeedback';

const ACTIVE_QUEUE_STATUSES = new Set([
  'PENDING',
  'VALIDATING',
  'QUEUED',
  'PROCESSING',
  'CANCELLING',
]);

const TERMINAL_QUEUE_STATUSES = new Set([
  'COMPLETED',
  'FAILED',
  'CANCELLED',
]);

const SAMPLING_OPTIONS: Array<{ value: number; label: string; hint: string }> = [
  { value: 0.5, label: '0.5 FPS', hint: '1 frame every 2.0s (ultra-light CPU)' },
  { value: 1.0, label: '1 FPS', hint: '1 frame every 1.0s' },
  { value: 2.0, label: '2 FPS (Default)', hint: 'Balanced CPU throughput & hazard catch rate' },
  { value: 5.0, label: '5 FPS', hint: 'Higher temporal resolution' },
  { value: 0.0, label: 'Full source FPS', hint: 'Analyse every decoded frame (detailed verification)' },
];

const PLAYBACK_RATES = [0.25, 0.5, 1, 1.5, 2];

const VIDEO_CLASSIFICATIONS: Array<{ value: VideoClassification; label: string }> = [
  { value: 'both', label: 'both (Fire + Smoke)' },
  { value: 'fire_only', label: 'fire_only' },
  { value: 'smoke_only', label: 'smoke_only' },
  { value: 'negative', label: 'negative' },
  { value: 'hard_negative', label: 'hard_negative' },
  { value: 'uncertain', label: 'uncertain' },
];

function canonicalStatus(job: Analysis | null | undefined): string {
  const raw = String(job?.status || job?.state || 'QUEUED').trim().toUpperCase();
  if (raw === 'RUNNING') return 'PROCESSING';
  if (raw === 'ERROR') return 'FAILED';
  return raw;
}

function isJobTerminal(job: Analysis | null | undefined): boolean {
  return Boolean(job) && TERMINAL_QUEUE_STATUSES.has(canonicalStatus(job));
}

function statusBadgeTone(status: string): 'good' | 'warn' | 'bad' | 'neutral' {
  const s = status.toUpperCase();
  if (s === 'COMPLETED') return 'good';
  if (s === 'FAILED') return 'bad';
  if (s === 'PROCESSING' || s === 'VALIDATING' || s === 'CANCELLING') return 'warn';
  return 'neutral';
}

function formatPts(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) {
    return '00:00.00';
  }
  const mins = Math.floor(seconds / 60);
  const rem = seconds - mins * 60;
  return `${String(mins).padStart(2, '0')}:${rem.toFixed(2).padStart(5, '0')}`;
}

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function formatSamplingLabel(fps: number | null | undefined): string {
  if (fps === null || fps === undefined || fps <= 0) return 'Full FPS';
  return `${fps} FPS`;
}

function describeAspectRatio(width: number, height: number): string {
  if (width <= 0 || height <= 0) return '';
  const gcd = (a: number, b: number): number => (b === 0 ? a : gcd(b, a % b));
  const g = gcd(Math.round(width), Math.round(height));
  const rw = Math.round(width / g);
  const rh = Math.round(height / g);
  const ratioStr = rw <= 32 && rh <= 32 ? `${rw}:${rh}` : (width / height).toFixed(2);
  const orient = height > width ? 'Portrait' : width > height ? 'Landscape' : 'Square';
  return `${width}×${height} px (${ratioStr} ${orient})`;
}

function computeScaledMediaSize(
  stageW: number,
  stageH: number,
  nativeW: number,
  nativeH: number,
  mode: 'fit' | 'native',
  zoomFactor: number,
): { width: number; height: number; effectivePctOfNative: number } {
  const origW = nativeW > 0 ? nativeW : 640;
  const origH = nativeH > 0 ? nativeH : 360;
  const availW = Math.max(140, stageW - 16);
  const availH = Math.max(140, stageH - 16);

  if (mode === 'native') {
    const w = Math.max(64, Math.round(origW * zoomFactor));
    const h = Math.max(64, Math.round(origH * zoomFactor));
    return {
      width: w,
      height: h,
      effectivePctOfNative: Math.round((w / origW) * 100),
    };
  }

  const fitScale = Math.min(availW / origW, availH / origH);
  const w = Math.max(64, Math.round(origW * fitScale * zoomFactor));
  const h = Math.max(64, Math.round(origH * fitScale * zoomFactor));
  return {
    width: w,
    height: h,
    effectivePctOfNative: Math.round((w / origW) * 100),
  };
}

function triggerJsonDownload(payload: unknown, filename: string): void {
  const blob = new Blob([JSON.stringify(payload, null, 2)], {
    type: 'application/json',
  });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

function formatShortDuration(totalSeconds: number): string {
  const safe = Math.max(0, Math.round(totalSeconds));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  if (mins === 0) return `${secs}s`;
  return `${mins}m ${secs}s`;
}

function formatProgressTiming(
  startedAtMs: number | null,
  progressPct: number,
  nowMs: number,
): { elapsed: string; remaining: string | null } | null {
  if (!startedAtMs || !Number.isFinite(startedAtMs)) return null;
  const elapsedSec = Math.max(0, (nowMs - startedAtMs) / 1000);
  const elapsed = formatShortDuration(elapsedSec);
  if (progressPct >= 3 && progressPct < 100 && elapsedSec >= 1) {
    const remainingSec = (elapsedSec * (100 - progressPct)) / progressPct;
    return { elapsed, remaining: `~${formatShortDuration(remainingSec)}` };
  }
  return { elapsed, remaining: null };
}

export default function VideoAnalysis({
  user,
  pendingWallHandoff,
  onConsumedWallHandoff,
  wallFullscreen = false,
  onToggleWallFullscreen,
  onActiveTabChange,
}: {
  user?: User | null;
  pendingWallHandoff?: AnalysisWallHandoff | null;
  onConsumedWallHandoff?: () => void;
  wallFullscreen?: boolean;
  onToggleWallFullscreen?: () => void;
  onActiveTabChange?: (tab: string) => void;
} = {}) {
  const confirm = useConfirm();
  const { advancedMode } = useUiMode();
  // Registered models & analysis configuration
  const [models, setModels] = useState<Model[]>([]);
  const [selectedModelIds, setSelectedModelIds] = useState<string[]>([]);
  const [samplingFps, setSamplingFps] = useState<number>(2.0);
  const [confidenceOverride, setConfidenceOverride] = useState<string>('0.25');
  const [datasetAvailable, setDatasetAvailable] = useState<boolean>(false);

  // Staged local multi-file uploads
  const [stagedFiles, setStagedFiles] = useState<File[]>([]);
  const [viEnabled, setViEnabled] = useState<boolean>(true);
  const [viOcrModel, setViOcrModel] = useState<'cct-s-v2-global-model' | 'cct-xs-v2-global-model'>('cct-s-v2-global-model');
  const [viAttributesEnabled, setViAttributesEnabled] = useState<boolean>(true);
  const [viMakeModelEnabled, setViMakeModelEnabled] = useState<boolean>(false);
  const [aiProvenance, setAiProvenance] = useState<AiContainmentSummary | null>(null);
  const [dragActive, setDragActive] = useState<boolean>(false);
  const [uploading, setUploading] = useState<boolean>(false);
  const [uploadProgress, setUploadProgress] = useState<number>(0);
  const [uploadStartedAt, setUploadStartedAt] = useState<number | null>(null);
  const [progressNowMs, setProgressNowMs] = useState<number>(() => Date.now());
  const prevActiveJobIdsRef = useRef<Set<string>>(new Set());
  const [lastBatchResults, setLastBatchResults] = useState<BatchUploadFileResult[]>([]);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Phase 5F 87-video dataset catalogue modal
  const [datasetModalOpen, setDatasetModalOpen] = useState<boolean>(false);
  const [catalogue, setCatalogue] = useState<DatasetCatalogueResponse | null>(null);
  const [catalogueLoading, setCatalogueLoading] = useState<boolean>(false);
  const [dsSearch, setDsSearch] = useState<string>('');
  const [dsSourceFilter, setDsSourceFilter] = useState<string>('');
  const [dsCategoryFilter, setDsCategoryFilter] = useState<string>('');
  const [dsNormalizedOnly, setDsNormalizedOnly] = useState<boolean>(false);
  const [selectedClipIds, setSelectedClipIds] = useState<string[]>([]);
  const [importingDataset, setImportingDataset] = useState<boolean>(false);

  // Persistent FIFO queue & history
  const [queueSnapshot, setQueueSnapshot] = useState<QueueSnapshotResponse | null>(null);
  const [historyJobs, setHistoryJobs] = useState<Analysis[]>([]);
  const [selectedJobId, setSelectedJobId] = useState<string>('');
  const [selectedJobDetail, setSelectedJobDetail] = useState<Analysis | null>(null);
  const [frameResults, setFrameResults] = useState<AnalysisFrameResult[]>([]);
  const [loadingInitial, setLoadingInitial] = useState<boolean>(true);
  const [queueActionBusy, setQueueActionBusy] = useState<boolean>(false);

  // Notices & errors
  const [error, setError] = useState<string>('');
  const [notice, setNotice] = useState<string>('');

  // Dual synchronized video playback state
  const origVideoRef = useRef<HTMLVideoElement | null>(null);
  const aiVideoRef = useRef<HTMLVideoElement | null>(null);
  const leftViewportRef = useRef<HTMLDivElement | null>(null);
  const rightViewportRef = useRef<HTMLDivElement | null>(null);
  const modalViewportRef = useRef<HTMLDivElement | null>(null);
  const syncingRef = useRef<boolean>(false);
  const syncingScrollRef = useRef<boolean>(false);
  const panDragRef = useRef<{
    active: boolean;
    startX: number;
    startY: number;
    scrollLeft: number;
    scrollTop: number;
    target: HTMLDivElement | null;
  }>({
    active: false,
    startX: 0,
    startY: 0,
    scrollLeft: 0,
    scrollTop: 0,
    target: null,
  });

  const [isPlaying, setIsPlaying] = useState<boolean>(false);
  const [currentTime, setCurrentTime] = useState<number>(0);
  const [duration, setDuration] = useState<number>(0);
  const [playbackRate, setPlaybackRate] = useState<number>(1);
  const [muted, setMuted] = useState<boolean>(false);
  const [volume, setVolume] = useState<number>(0.85);
  const [sourceMediaError, setSourceMediaError] = useState<string>('');
  const [aiMediaError, setAiMediaError] = useState<string>('');
  const [previewNonce, setPreviewNonce] = useState<number>(0);
  const [expandedPane, setExpandedPane] = useState<'dual' | 'original' | 'analyzed' | null>(null);
  const dualStageRef = useRef<HTMLDivElement | null>(null);
  const modalOverlayHostRef = useRef<HTMLDivElement | null>(null);
  const [modalCurrentTime, setModalCurrentTime] = useState<number>(0);

  // Contextual Video Information Overlay state (persisted Enable/Disable toggle + JSON/JSONL feed)
  const [contextOverlayEnabled, setContextOverlayEnabled] = useState<boolean>(() =>
    loadContextualOverlayEnabled(typeof window !== 'undefined' ? window.localStorage : null, true),
  );
  const [contextFeed, setContextFeed] = useState<ContextualFeedResponse | null>(null);
  const [contextFeedLoading, setContextFeedLoading] = useState<boolean>(false);

  const toggleContextOverlay = useCallback(() => {
    setContextOverlayEnabled((prev) => {
      const next = !prev;
      persistContextualOverlayEnabled(typeof window !== 'undefined' ? window.localStorage : null, next);
      return next;
    });
  }, []);

  const toggleModalTrueFullscreen = useCallback(() => {
    const host = modalOverlayHostRef.current;
    if (!host || typeof document === 'undefined') return;
    if (document.fullscreenElement === host) {
      void document.exitFullscreen().catch(() => {});
    } else if (typeof host.requestFullscreen === 'function') {
      void host.requestFullscreen().catch(() => {});
    }
  }, []);

  // Intrinsic original video dimensions & non-cropping Zoom/Pan state
  const [intrinsicDims, setIntrinsicDims] = useState<{ width: number; height: number }>({
    width: 0,
    height: 0,
  });
  const [paneStageSize, setPaneStageSize] = useState<{ width: number; height: number }>({
    width: 560,
    height: 420,
  });
  const [modalStageSize, setModalStageSize] = useState<{ width: number; height: number }>({
    width: 1100,
    height: 700,
  });
  const [zoomMode, setZoomMode] = useState<'fit' | 'native'>('fit');
  const [zoomFactor, setZoomFactor] = useState<number>(1.0);
  const [modalZoomMode, setModalZoomMode] = useState<'fit' | 'native'>('fit');
  const [modalZoomFactor, setModalZoomFactor] = useState<number>(1.0);

  // Results, timeline & table filters
  type VATab = 'config' | 'queue' | 'player' | 'wall' | 'results';
  const [activeVATab, setActiveVATab] = useState<VATab>('config');

  useEffect(() => {
    if (pendingWallHandoff && pendingWallHandoff.jobIds.length > 0) {
      setActiveVATab('wall');
    }
  }, [pendingWallHandoff]);

  useEffect(() => {
    onActiveTabChange?.(activeVATab);
  }, [activeVATab, onActiveTabChange]);

  const [activeResultsTab, setActiveResultsTab] = useState<
    'events' | 'detections' | 'review' | 'f02' | 'history'
  >('events');
  const [f02Data, setF02Data] = useState<JobObservationsResponse | null>(null);
  const [f02Loading, setF02Loading] = useState<boolean>(false);
  const [classFilter, setClassFilter] = useState<string>('all');
  const [showAllInferencedFrames, setShowAllInferencedFrames] = useState<boolean>(false);
  const [jsonModalOpen, setJsonModalOpen] = useState<boolean>(false);

  // Human review form state (strictly separate from MODEL_PROPOSED predictions)
  const [reviewClassification, setReviewClassification] = useState<VideoClassification | ''>('');
  const [reviewStatus, setReviewStatus] = useState<
    'UNREVIEWED' | 'IN_REVIEW' | 'HUMAN_REVIEWED' | 'HUMAN_VERIFIED' | 'UNCERTAIN'
  >('HUMAN_REVIEWED');
  const [timestampsVerified, setTimestampsVerified] = useState<boolean>(false);
  const [reviewNotes, setReviewNotes] = useState<string>('');
  const [reviewEvents, setReviewEvents] = useState<HumanReviewEvent[]>([]);
  const [newEventClass, setNewEventClass] = useState<'fire' | 'smoke'>('fire');
  const [newEventStart, setNewEventStart] = useState<string>('0.00');
  const [newEventEnd, setNewEventEnd] = useState<string>('2.00');
  const [newEventStatus, setNewEventStatus] = useState<'HUMAN_VERIFIED' | 'UNCERTAIN'>(
    'HUMAN_VERIFIED',
  );
  const [newEventNotes, setNewEventNotes] = useState<string>('');
  const [savingReview, setSavingReview] = useState<boolean>(false);

  // Local preview URL for first staged file when no job is selected
  const stagedPreviewUrl = useMemo(() => {
    if (stagedFiles.length === 0) return null;
    return URL.createObjectURL(stagedFiles[0]);
  }, [stagedFiles]);

  useEffect(() => {
    return () => {
      if (stagedPreviewUrl) URL.revokeObjectURL(stagedPreviewUrl);
    };
  }, [stagedPreviewUrl]);

  const readyModels = useMemo(
    () => models.filter((m) => m.available !== false && m.runtime_ready !== false),
    [models],
  );

  const selectedModels = useMemo(
    () => models.filter((m) => selectedModelIds.includes(String(m.id))),
    [models, selectedModelIds],
  );

  const selectedModelsSummaryLabel = useMemo(() => {
    if (selectedModels.length === 0) return 'Default';
    return selectedModels.map((m) => m.name || String(m.id)).join(' + ');
  }, [selectedModels]);

  const allReadyModelsSelected = useMemo(
    () =>
      readyModels.length > 0 &&
      readyModels.every((m) => selectedModelIds.includes(String(m.id))),
    [readyModels, selectedModelIds],
  );

  // Select ALL runtime-ready models simultaneously by default so General + Fire/Smoke run together
  const applyModelsInventory = useCallback(
    (loadedModels: Model[]) => {
      setModels(loadedModels);
      setSelectedModelIds((prev) => {
        const validPrev = prev.filter((id) => loadedModels.some((m) => String(m.id) === id));
        if (validPrev.length > 0) {
          return validPrev;
        }
        const ready = loadedModels.filter(
          (m) => m.runtime_ready !== false && m.available !== false,
        );
        if (ready.length > 0) {
          const firstWithConf = ready.find((m) => typeof m.confidence === 'number');
          if (firstWithConf && typeof firstWithConf.confidence === 'number') {
            setConfidenceOverride(String(firstWithConf.confidence));
          }
          return ready.map((m) => String(m.id));
        }
        return loadedModels.length > 0 ? [String(loadedModels[0].id)] : [];
      });
    },
    [],
  );

  const refreshQueueAndHistory = useCallback(
    async (preferredJobId?: string) => {
      const [qSnap, hist] = await Promise.all([
        api.analysisQueue(),
        api.analysisHistory(120),
      ]);
      setQueueSnapshot(qSnap);
      const histList = Array.isArray(hist.jobs) ? hist.jobs : [];
      setHistoryJobs(histList);

      setSelectedJobId((current) => {
        if (preferredJobId) return preferredJobId;
        if (
          current &&
          (qSnap.jobs.some((j) => String(j.id) === current) ||
            histList.some((j) => String(j.id) === current))
        ) {
          return current;
        }
        const activeOrFirst =
          (qSnap.active_job_id &&
            qSnap.jobs.find((j) => String(j.id) === String(qSnap.active_job_id))) ||
          qSnap.jobs[0] ||
          histList[0];
        return activeOrFirst ? String(activeOrFirst.id) : '';
      });
    },
    [],
  );

  const loadJobFullDetail = useCallback(async (jobId: string, syncReviewForm = false) => {
    if (!jobId) {
      setSelectedJobDetail(null);
      setFrameResults([]);
      return;
    }
    const full = await api.analysis(jobId, true);
    setSelectedJobDetail(full);
    setFrameResults(Array.isArray(full.results) ? full.results : []);

    if (syncReviewForm) {
      const rev: HumanReviewAnnotation = full.human_review || {};
      setReviewClassification((rev.video_classification as VideoClassification) || '');
      setReviewStatus(rev.review_status || 'HUMAN_REVIEWED');
      setTimestampsVerified(Boolean(rev.timestamps_verified));
      setReviewNotes(rev.notes || '');
      setReviewEvents(Array.isArray(rev.events) ? rev.events : []);
    }
  }, []);

  // Initial bootstrap
  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoadingInitial(true);
      try {
        const [cfg, rawModels] = await Promise.all([
          api.analysisConfig().catch(() => null),
          api.models().catch(() => []),
        ]);
        if (cancelled) return;
        const modelList = cfg?.models?.length ? cfg.models : asList<Model>(rawModels, 'models');
        applyModelsInventory(modelList);
        if (cfg) {
          setSamplingFps(cfg.default_sampling_fps ?? 2.0);
          setDatasetAvailable(Boolean(cfg.phase5f_dataset_available));
          if (cfg.ai_provenance) {
            setAiProvenance(cfg.ai_provenance);
            if (!cfg.ai_provenance.vehicledino_enabled_by_policy) {
              setViMakeModelEnabled(false);
            }
          }
        }
        await refreshQueueAndHistory();
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Could not load Video Analysis workspace.');
        }
      } finally {
        if (!cancelled) setLoadingInitial(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [applyModelsInventory, refreshQueueAndHistory]);

  // Reload selected job detail + human review form whenever user switches selectedJobId
  useEffect(() => {
    if (!selectedJobId) {
      setSelectedJobDetail(null);
      setFrameResults([]);
      return;
    }
    setSourceMediaError('');
    setAiMediaError('');
    setIsPlaying(false);
    setCurrentTime(0);
    setZoomMode('fit');
    setZoomFactor(1.0);
    setIntrinsicDims({ width: 0, height: 0 });
    setPreviewNonce((n) => n + 1);
    void loadJobFullDetail(selectedJobId, true).catch((err) => {
      setError(err instanceof Error ? err.message : 'Failed loading job details.');
    });
  }, [selectedJobId, loadJobFullDetail]);

  // Poll queue & active job progress while any job is active/queued
  const hasActiveQueueWork = useMemo(() => {
    if (!queueSnapshot) return false;
    const c = queueSnapshot.counts;
    return (c.PROCESSING || 0) + (c.QUEUED || 0) + (c.VALIDATING || 0) + (c.PENDING || 0) > 0;
  }, [queueSnapshot]);

  useEffect(() => {
    if (!hasActiveQueueWork && !uploading && (!selectedJobDetail || isJobTerminal(selectedJobDetail))) {
      return;
    }
    const tick = window.setInterval(() => {
      setProgressNowMs(Date.now());
    }, 1000);
    return () => window.clearInterval(tick);
  }, [hasActiveQueueWork, selectedJobDetail, uploading]);

  // Play soft completion chime when an active analysis job finishes
  useEffect(() => {
    const jobs = queueSnapshot?.jobs || [];
    const currentlyActive = new Set<string>();
    let newlyCompleted = false;
    for (const job of jobs) {
      const id = String(job.id);
      const st = canonicalStatus(job);
      if (ACTIVE_QUEUE_STATUSES.has(st)) {
        currentlyActive.add(id);
      } else if (st === 'COMPLETED' && prevActiveJobIdsRef.current.has(id)) {
        newlyCompleted = true;
      }
    }
    prevActiveJobIdsRef.current = currentlyActive;
    if (newlyCompleted) {
      playAudioCue('taskComplete');
    }
  }, [queueSnapshot]);

  useEffect(() => {
    if (!hasActiveQueueWork && (!selectedJobDetail || isJobTerminal(selectedJobDetail))) {
      return;
    }
    const timer = window.setInterval(() => {
      void refreshQueueAndHistory().catch(() => undefined);
      if (selectedJobId) {
        void loadJobFullDetail(selectedJobId, false).catch(() => undefined);
      }
    }, 1500);
    return () => window.clearInterval(timer);
  }, [hasActiveQueueWork, selectedJobDetail, selectedJobId, refreshQueueAndHistory, loadJobFullDetail]);

  // Resolve current selected job object
  const selectedJob: Analysis | null = useMemo(() => {
    if (selectedJobDetail && String(selectedJobDetail.id) === selectedJobId) {
      return selectedJobDetail;
    }
    return (
      queueSnapshot?.jobs.find((j) => String(j.id) === selectedJobId) ||
      historyJobs.find((j) => String(j.id) === selectedJobId) ||
      null
    );
  }, [selectedJobDetail, selectedJobId, queueSnapshot, historyJobs]);

  const selectedStatus = canonicalStatus(selectedJob);
  const selectedTerminal = isJobTerminal(selectedJob);

  // Assess true original video dimensions (from loaded video metadata or backend FFprobe metadata)
  const assessedDims = useMemo(() => {
    if (intrinsicDims.width > 0 && intrinsicDims.height > 0) {
      return intrinsicDims;
    }
    if (
      selectedJob?.resolution_width &&
      selectedJob.resolution_width > 0 &&
      selectedJob?.resolution_height &&
      selectedJob.resolution_height > 0
    ) {
      return {
        width: selectedJob.resolution_width,
        height: selectedJob.resolution_height,
      };
    }
    return { width: 640, height: 360 };
  }, [intrinsicDims, selectedJob]);

  const isPortraitVideo = assessedDims.height > assessedDims.width;

  // Measure actual inline viewport container dimensions via ResizeObserver so Fit never clips
  useEffect(() => {
    const el = leftViewportRef.current || rightViewportRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const update = () => {
      const rect = el.getBoundingClientRect();
      if (rect.width > 40 && rect.height > 40) {
        setPaneStageSize({ width: rect.width, height: rect.height });
      }
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, [selectedJobId, stagedPreviewUrl, isPortraitVideo]);

  // Measure expanded modal stage dimensions via ResizeObserver
  useEffect(() => {
    if (!expandedPane) return;
    setModalZoomMode('fit');
    setModalZoomFactor(1.0);
    setModalCurrentTime(currentTime);
    const timer = window.setTimeout(() => {
      const el = modalViewportRef.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      if (rect.width > 40 && rect.height > 40) {
        setModalStageSize({ width: rect.width, height: rect.height });
      }
    }, 30);
    const el = modalViewportRef.current;
    if (!el || typeof ResizeObserver === 'undefined') {
      return () => window.clearTimeout(timer);
    }
    const ro = new ResizeObserver(() => {
      const rect = el.getBoundingClientRect();
      if (rect.width > 40 && rect.height > 40) {
        setModalStageSize({ width: rect.width, height: rect.height });
      }
    });
    ro.observe(el);
    return () => {
      window.clearTimeout(timer);
      ro.disconnect();
    };
  }, [expandedPane]);

  const inlineMediaSize = useMemo(
    () =>
      computeScaledMediaSize(
        paneStageSize.width,
        paneStageSize.height,
        assessedDims.width,
        assessedDims.height,
        zoomMode,
        zoomFactor,
      ),
    [paneStageSize, assessedDims, zoomMode, zoomFactor],
  );

  const modalMediaSize = useMemo(
    () =>
      computeScaledMediaSize(
        expandedPane === 'dual' ? modalStageSize.width / 2 - 12 : modalStageSize.width,
        modalStageSize.height,
        assessedDims.width,
        assessedDims.height,
        modalZoomMode,
        modalZoomFactor,
      ),
    [expandedPane, modalStageSize, assessedDims, modalZoomMode, modalZoomFactor],
  );

  const syncPaneScroll = useCallback((source: 'left' | 'right') => {
    if (syncingScrollRef.current) return;
    const fromEl = source === 'left' ? leftViewportRef.current : rightViewportRef.current;
    const toEl = source === 'left' ? rightViewportRef.current : leftViewportRef.current;
    if (!fromEl || !toEl) return;
    syncingScrollRef.current = true;
    toEl.scrollLeft = fromEl.scrollLeft;
    toEl.scrollTop = fromEl.scrollTop;
    window.requestAnimationFrame(() => {
      syncingScrollRef.current = false;
    });
  }, []);

  const beginDragPan = useCallback((ev: React.MouseEvent<HTMLDivElement>) => {
    const container = ev.currentTarget;
    if (
      container.scrollWidth <= container.clientWidth + 2 &&
      container.scrollHeight <= container.clientHeight + 2
    ) {
      return;
    }
    panDragRef.current = {
      active: true,
      startX: ev.clientX,
      startY: ev.clientY,
      scrollLeft: container.scrollLeft,
      scrollTop: container.scrollTop,
      target: container,
    };
  }, []);

  const moveDragPan = useCallback((ev: React.MouseEvent<HTMLDivElement>) => {
    const st = panDragRef.current;
    if (!st.active || !st.target) return;
    ev.preventDefault();
    st.target.scrollLeft = st.scrollLeft - (ev.clientX - st.startX);
    st.target.scrollTop = st.scrollTop - (ev.clientY - st.startY);
  }, []);

  const endDragPan = useCallback(() => {
    panDragRef.current.active = false;
    panDragRef.current.target = null;
  }, []);

  const adjustInlineZoom = useCallback((delta: number) => {
    setZoomFactor((prev) => {
      const next = Math.round((prev + delta) * 100) / 100;
      return Math.max(0.25, Math.min(3.0, next));
    });
  }, []);

  const adjustModalZoom = useCallback((delta: number) => {
    setModalZoomFactor((prev) => {
      const next = Math.round((prev + delta) * 100) / 100;
      return Math.max(0.25, Math.min(3.0, next));
    });
  }, []);
  const effectiveDuration = useMemo(() => {
    if (duration > 0) return duration;
    if (selectedJob?.video_duration_s && selectedJob.video_duration_s > 0) {
      return selectedJob.video_duration_s;
    }
    const lastFrameTs = frameResults.length
      ? frameResults[frameResults.length - 1].source_timestamp ??
        frameResults[frameResults.length - 1].timestamp_seconds
      : 0;
    return lastFrameTs > 0 ? lastFrameTs : 0;
  }, [duration, selectedJob, frameResults]);

  // -------------------------------------------------------------------------
  // Dual Synchronized Video Playback Controller
  // -------------------------------------------------------------------------

  const seekBothVideos = useCallback((targetSeconds: number) => {
    const clamped = Math.max(0, targetSeconds);
    syncingRef.current = true;
    if (origVideoRef.current) {
      try {
        origVideoRef.current.currentTime = clamped;
      } catch {
        // Ignore before metadata ready
      }
    }
    if (aiVideoRef.current) {
      try {
        aiVideoRef.current.currentTime = clamped;
      } catch {
        // Ignore before metadata ready
      }
    }
    setCurrentTime(clamped);
    window.setTimeout(() => {
      syncingRef.current = false;
    }, 60);
  }, []);

  // Pending seek timestamp applied when navigating from Queue/Results into Dual Player Stage
  const pendingSeekRef = useRef<number | null>(null);

  const openJobInPlayer = useCallback(
    (jobId: string, targetSeconds?: number) => {
      setSelectedJobId(jobId);
      setActiveVATab('player');
      if (typeof targetSeconds === 'number' && Number.isFinite(targetSeconds)) {
        pendingSeekRef.current = Math.max(0, targetSeconds);
        seekBothVideos(targetSeconds);
      } else {
        pendingSeekRef.current = null;
      }
      if (typeof window !== 'undefined') {
        window.scrollTo({ top: 0, behavior: 'smooth' });
      }
    },
    [seekBothVideos],
  );

  const jumpToTimestampInPlayer = useCallback(
    (targetSeconds: number) => {
      const clamped = Math.max(0, targetSeconds);
      pendingSeekRef.current = clamped;
      setActiveVATab('player');
      seekBothVideos(clamped);
      if (typeof window !== 'undefined') {
        window.scrollTo({ top: 0, behavior: 'smooth' });
      }
    },
    [seekBothVideos],
  );

  useEffect(() => {
    if (activeVATab !== 'player' || pendingSeekRef.current === null) return;
    const target = pendingSeekRef.current;
    const id = window.setTimeout(() => {
      if (origVideoRef.current || aiVideoRef.current) {
        seekBothVideos(target);
      }
    }, 80);
    return () => window.clearTimeout(id);
  }, [activeVATab, selectedJobId, seekBothVideos]);

  const togglePlayBoth = useCallback(async () => {
    const orig = origVideoRef.current;
    const ai = aiVideoRef.current;
    if (!orig && !ai) return;

    if (isPlaying) {
      orig?.pause();
      ai?.pause();
      setIsPlaying(false);
      return;
    }

    // Align timestamps tightly before starting dual playback
    if (orig && ai && Math.abs(orig.currentTime - ai.currentTime) > 0.05) {
      ai.currentTime = orig.currentTime;
    }
    try {
      await Promise.all([
        orig ? orig.play().catch(() => undefined) : Promise.resolve(),
        ai ? ai.play().catch(() => undefined) : Promise.resolve(),
      ]);
      setIsPlaying(true);
    } catch {
      setIsPlaying(false);
    }
  }, [isPlaying]);

  const stepFrames = useCallback(
    (deltaFrames: number) => {
      origVideoRef.current?.pause();
      aiVideoRef.current?.pause();
      setIsPlaying(false);
      const fps = selectedJob?.source_fps && selectedJob.source_fps > 0 ? selectedJob.source_fps : 25;
      const base = origVideoRef.current?.currentTime ?? aiVideoRef.current?.currentTime ?? currentTime;
      const maxDur = effectiveDuration > 0 ? effectiveDuration : base + 10;
      const nextT = Math.max(0, Math.min(maxDur, base + deltaFrames / fps));
      seekBothVideos(nextT);
    },
    [selectedJob, currentTime, effectiveDuration, seekBothVideos],
  );

  const handleRateChange = useCallback((nextRate: number) => {
    setPlaybackRate(nextRate);
    if (origVideoRef.current) origVideoRef.current.playbackRate = nextRate;
    if (aiVideoRef.current) aiVideoRef.current.playbackRate = nextRate;
  }, []);

  const handleVolumeChange = useCallback((nextVolume: number, nextMuted: boolean) => {
    setVolume(nextVolume);
    setMuted(nextMuted);
    if (origVideoRef.current) {
      origVideoRef.current.volume = nextVolume;
      origVideoRef.current.muted = nextMuted;
    }
    // Keep right-hand AI player muted to prevent double-audio echo while original audio plays
    if (aiVideoRef.current) {
      aiVideoRef.current.muted = true;
    }
  }, []);

  const handlePrimaryTimeUpdate = useCallback(() => {
    const orig = origVideoRef.current;
    const ai = aiVideoRef.current;
    const leader = orig || ai;
    if (!leader) return;

    const t = leader.currentTime;
    setCurrentTime(t);
    if (leader.duration && Number.isFinite(leader.duration)) {
      setDuration(leader.duration);
    }

    // Prevent playback drift between left (Original) and right (AI Analyzed) videos
    if (!syncingRef.current && orig && ai && ai.readyState >= 2) {
      const drift = Math.abs(ai.currentTime - orig.currentTime);
      if (drift > 0.12) {
        syncingRef.current = true;
        ai.currentTime = orig.currentTime;
        window.setTimeout(() => {
          syncingRef.current = false;
        }, 50);
      }
    }
  }, []);

  const toggleDualFullscreen = useCallback(() => {
    setExpandedPane('dual');
  }, []);

  // -------------------------------------------------------------------------
  // Multi-File Upload & Phase 5F Dataset Import Handlers
  // -------------------------------------------------------------------------

  const handleToggleModel = (model: Model) => {
    const idStr = String(model.id);
    setSelectedModelIds((prev) => {
      const exists = prev.includes(idStr);
      if (exists) {
        if (prev.length <= 1) {
          return prev; // Keep at least 1 model selected
        }
        return prev.filter((item) => item !== idStr);
      }
      return [...prev, idStr];
    });
    if (typeof model.confidence === 'number') {
      setConfidenceOverride(String(model.confidence));
    }
  };

  const handleSelectAllReadyModels = () => {
    const ids = readyModels.map((m) => String(m.id));
    if (ids.length > 0) {
      setSelectedModelIds(ids);
    }
  };

  const stageIncomingFiles = (incoming: FileList | File[] | null) => {
    if (!incoming) return;
    const arr = Array.from(incoming);
    if (arr.length === 0) return;
    setStagedFiles((prev) => {
      const existingKeys = new Set(prev.map((f) => `${f.name}-${f.size}-${f.lastModified}`));
      const additions = arr.filter((f) => !existingKeys.has(`${f.name}-${f.size}-${f.lastModified}`));
      return [...prev, ...additions];
    });
  };

  const handleDropFiles = (ev: DragEvent<HTMLDivElement>) => {
    ev.preventDefault();
    setDragActive(false);
    stageIncomingFiles(ev.dataTransfer.files);
  };

  const handleEnqueueStagedFiles = async () => {
    if (stagedFiles.length === 0 || uploading) return;
    setUploading(true);
    setUploadProgress(0);
    setUploadStartedAt(Date.now());
    setProgressNowMs(Date.now());
    setError('');
    setNotice('');
    setLastBatchResults([]);

    const parsedConf = Number(confidenceOverride);
    const validConf =
      Number.isFinite(parsedConf) && parsedConf >= 0.01 && parsedConf <= 1.0 ? parsedConf : null;

    try {
      const resp = await api.uploadAnalysisBatch(
        stagedFiles,
        {
          modelIds: selectedModelIds.length > 0 ? selectedModelIds : undefined,
          samplingFps,
          confidence: validConf,
          autoStart: true,
          enableVehicleIntelligence: viEnabled,
          vehicleOcrModel: viOcrModel,
          enableVehicleAttributes: viAttributesEnabled,
          enableVehicleMakeModel: viMakeModelEnabled,
        },
        (pct) => setUploadProgress(pct),
      );
      setLastBatchResults(resp.file_results || []);
      setStagedFiles([]);
      if (fileInputRef.current) fileInputRef.current.value = '';

      const firstCreatedId = resp.jobs?.[0]?.id ? String(resp.jobs[0].id) : undefined;
      await refreshQueueAndHistory(firstCreatedId);
      if (resp.accepted_count > 0) {
        setActiveVATab('queue');
      }
      setNotice(
        `Batch upload processed: ${resp.accepted_count} video(s) queued` +
          (resp.rejected_count > 0 ? `, ${resp.rejected_count} rejected by validation.` : '.'),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Batch video upload failed.');
    } finally {
      setUploading(false);
      setUploadStartedAt(null);
    }
  };

  const loadDatasetCatalogue = useCallback(async () => {
    setCatalogueLoading(true);
    try {
      const res = await api.datasetCatalogue({
        search: dsSearch,
        datasetSource: dsSourceFilter,
        category: dsCategoryFilter,
        normalizedOnly: dsNormalizedOnly,
      });
      setCatalogue(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load validation dataset catalogue.');
    } finally {
      setCatalogueLoading(false);
    }
  }, [dsSearch, dsSourceFilter, dsCategoryFilter, dsNormalizedOnly]);

  useEffect(() => {
    if (datasetModalOpen) {
      void loadDatasetCatalogue();
    }
  }, [datasetModalOpen, loadDatasetCatalogue]);

  const handleImportSelectedDatasetVideos = async () => {
    if (selectedClipIds.length === 0 || importingDataset) return;
    setImportingDataset(true);
    setError('');
    setNotice('');

    const parsedConf = Number(confidenceOverride);
    const validConf =
      Number.isFinite(parsedConf) && parsedConf >= 0.01 && parsedConf <= 1.0 ? parsedConf : null;

    try {
      const resp = await api.importDatasetVideos({
        selectors: selectedClipIds,
        model_ids: selectedModelIds.length > 0 ? selectedModelIds : undefined,
        sampling_fps: samplingFps,
        confidence: validConf,
        auto_start: true,
      });
      setLastBatchResults(resp.file_results || []);
      setDatasetModalOpen(false);
      setSelectedClipIds([]);
      const firstId = resp.jobs?.[0]?.id ? String(resp.jobs[0].id) : undefined;
      await refreshQueueAndHistory(firstId);
      if (resp.accepted_count > 0) {
        setActiveVATab('queue');
      }
      setNotice(
        `Imported ${resp.accepted_count} validated dataset video(s) into the persistent queue.`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Dataset import failed.');
    } finally {
      setImportingDataset(false);
    }
  };

  // -------------------------------------------------------------------------
  // Queue Control Actions
  // -------------------------------------------------------------------------

  const runQueueAction = async (fn: () => Promise<unknown>, successMsg?: string) => {
    if (queueActionBusy) return;
    setQueueActionBusy(true);
    setError('');
    try {
      await fn();
      await refreshQueueAndHistory();
      if (selectedJobId) {
        await loadJobFullDetail(selectedJobId, false);
      }
      if (successMsg) setNotice(successMsg);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Queue operation failed.');
    } finally {
      setQueueActionBusy(false);
    }
  };

  // -------------------------------------------------------------------------
  // Human Review & Phase 5F Export Actions
  // -------------------------------------------------------------------------

  const promoteProposedEventToReview = (
    ev: ProposedTemporalEvent,
    decision: 'HUMAN_VERIFIED' | 'REJECTED' | 'UNCERTAIN',
  ) => {
    const cls = ev.class_name === 'smoke' ? 'smoke' : 'fire';
    setReviewEvents((prev) => {
      const filtered = prev.filter((item) => item.source_proposed_event_id !== ev.event_id);
      return [
        ...filtered,
        {
          event_id: `rev__${ev.event_id}`,
          class_name: cls,
          start_seconds: ev.start_seconds,
          end_seconds: Math.max(ev.end_seconds, Number((ev.start_seconds + 0.25).toFixed(4))),
          review_status: decision,
          provenance: 'human_review_of_model_proposal',
          source_proposed_event_id: ev.event_id,
          confidence: 'high',
          notes:
            decision === 'REJECTED'
              ? 'Rejected false model proposal'
              : decision === 'UNCERTAIN'
                ? 'Marked uncertain during review'
                : 'Confirmed proposed event',
        },
      ];
    });
    setActiveVATab('results');
    setActiveResultsTab('review');
    setNotice(
      `Staged ${decision} annotation for ${ev.class_name} (${formatPts(ev.start_seconds)}–${formatPts(ev.end_seconds)}). Click "Save Human Review" to persist.`,
    );
  };

  const handleAddManualReviewEvent = () => {
    const s = Number(newEventStart);
    const e = Number(newEventEnd);
    if (!Number.isFinite(s) || !Number.isFinite(e) || s < 0 || e <= s) {
      setError('Manual event End timestamp must be greater than Start timestamp.');
      return;
    }
    setError('');
    setReviewEvents((prev) => [
      ...prev,
      {
        event_id: `manual__${newEventClass}__${Date.now()}`,
        class_name: newEventClass,
        start_seconds: Number(s.toFixed(4)),
        end_seconds: Number(e.toFixed(4)),
        review_status: newEventStatus,
        provenance: 'human_manual_annotation',
        confidence: 'high',
        notes: newEventNotes.trim() || 'Manual reviewer event',
      },
    ]);
    setNewEventNotes('');
  };

  const handleSaveHumanReview = async () => {
    if (!selectedJob || savingReview) return;
    setSavingReview(true);
    setError('');
    setNotice('');
    try {
      await api.saveHumanReview(selectedJob.id, {
        video_classification: reviewClassification || null,
        review_status: reviewStatus,
        timestamps_verified: timestampsVerified,
        notes: reviewNotes.trim() || null,
        events: reviewEvents,
      });
      await loadJobFullDetail(String(selectedJob.id), true);
      await refreshQueueAndHistory(String(selectedJob.id));
      try {
        const obs = await api.jobObservations(selectedJob.id);
        setF02Data(obs);
      } catch {
        // ignore if job observations not yet indexed
      }
      setNotice('Human review saved (kept strictly separate from AI detections and logged in review history).');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save human review.');
    } finally {
      setSavingReview(false);
    }
  };

  const handleExportStandardJson = async () => {
    if (!selectedJob) return;
    try {
      const payload = await api.analysisExport(selectedJob.id);
      const stem = (selectedJob.source_filename || `job-${selectedJob.id}`).replace(/\.[^.]+$/, '');
      triggerJsonDownload(payload, `${stem}-analysis.json`);
      setNotice('Exported VIMAS analysis JSON.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Export failed.');
    }
  };

  const handleExportPhase5fJson = async () => {
    if (!selectedJob) return;
    try {
      const payload = await api.analysisPhase5fExport(selectedJob.id);
      const stem = (selectedJob.source_filename || `job-${selectedJob.id}`).replace(/\.[^.]+$/, '');
      triggerJsonDownload(payload, `${stem}-phase5f.json`);
      setNotice('Exported temporal validation JSON.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Temporal validation export failed.');
    }
  };

  const loadF02ForSelectedJob = useCallback(async (jid: string) => {
    if (!jid) {
      setF02Data(null);
      return;
    }
    setF02Loading(true);
    try {
      const obs = await api.jobObservations(jid);
      setF02Data(obs);
    } catch {
      setF02Data(null);
    } finally {
      setF02Loading(false);
    }
  }, []);

  useEffect(() => {
    if (selectedJobId && (activeResultsTab === 'f02' || isJobTerminal(selectedJob))) {
      void loadF02ForSelectedJob(selectedJobId);
    } else if (!selectedJobId) {
      setF02Data(null);
    }
  }, [selectedJobId, activeResultsTab, selectedJob?.state, loadF02ForSelectedJob]);

  // Load human-readable time-synchronized Contextual Video Information Overlay from JSON/JSONL artifact
  useEffect(() => {
    if (!selectedJobId || !contextOverlayEnabled) {
      if (!selectedJobId) setContextFeed(null);
      return;
    }
    let cancelled = false;
    setContextFeedLoading(true);
    void api
      .analysisContextualFeed(selectedJobId)
      .then((res) => {
        if (!cancelled) setContextFeed(res);
      })
      .catch(() => {
        if (!cancelled) setContextFeed(null);
      })
      .finally(() => {
        if (!cancelled) setContextFeedLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedJobId, selectedJob?.state, contextOverlayEnabled]);

  const handleExportF02 = async (format: 'json' | 'jsonl') => {
    if (!selectedJob) return;
    try {
      const { blob, filename } = await api.downloadF02Export({
        format,
        job_id: String(selectedJob.id),
      });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
      setNotice(`Exported versioned ${format.toUpperCase()} evidence package (${filename}).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : `${format.toUpperCase()} evidence export failed.`);
    }
  };

  // -------------------------------------------------------------------------
  // Derived Timeline & Detections Data
  // -------------------------------------------------------------------------

  const flattenedDetections = useMemo(() => {
    const rows: Array<{
      key: string;
      frame: number;
      timestamp: number;
      inferenceStatus: string;
      detection: AnalysisDetection | null;
    }> = [];

    for (const fr of frameResults) {
      const ts = fr.source_timestamp ?? fr.timestamp_seconds ?? 0;
      const infStatus = fr.inference_status || 'analysed';
      const dets = Array.isArray(fr.detections) ? fr.detections : [];
      if (dets.length === 0) {
        if (showAllInferencedFrames && classFilter === 'all') {
          rows.push({
            key: `f-${fr.frame}-empty`,
            frame: fr.source_frame_index ?? fr.frame,
            timestamp: ts,
            inferenceStatus: infStatus,
            detection: null,
          });
        }
        continue;
      }
      dets.forEach((d, idx) => {
        const cname = String(d.class_name || 'object').toLowerCase();
        if (classFilter !== 'all' && cname !== classFilter) return;
        rows.push({
          key: `f-${fr.frame}-${idx}`,
          frame: fr.source_frame_index ?? fr.frame,
          timestamp: ts,
          inferenceStatus: infStatus,
          detection: d,
        });
      });
    }
    return rows;
  }, [frameResults, showAllInferencedFrames, classFilter]);

  const observedClasses = useMemo(() => {
    const set = new Set<string>();
    for (const fr of frameResults) {
      for (const d of fr.detections || []) {
        if (d.class_name) set.add(String(d.class_name).toLowerCase());
      }
    }
    return Array.from(set).sort();
  }, [frameResults]);

  const proposed = selectedJob?.proposed_events || {};
  const fireEvents = proposed.fire_events || [];
  const smokeEvents = proposed.smoke_events || [];
  const combinedEvents = proposed.combined_events || [];
  const generalEvents = proposed.general_events || [];
  const uncertainIntervals = proposed.uncertain_intervals || [];
  const negativePeriods = proposed.negative_periods || [];

  return (
    <div className="view analysis-workspace">
      <SecondaryHeader<VATab>
        tabs={[
          { id: 'config', label: 'Setup & Upload', icon: UploadCloud },
          { id: 'queue', label: 'Batch Queue', icon: ListFilter, badge: queueSnapshot?.jobs.length || undefined },
          { id: 'player', label: 'Dual Player Stage', icon: Film },
          { id: 'wall', label: 'Multi-Video Wall', icon: LayoutGrid },
          { id: 'results', label: 'Results & Review', icon: FileSpreadsheet, badge: selectedJob ? 'Active' : undefined },
        ]}
        activeTab={activeVATab}
        onTabChange={setActiveVATab}
        actions={
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
            {datasetAvailable && (
              <button
                type="button"
                className="button button-secondary button-sm"
                onClick={() => setDatasetModalOpen(true)}
              >
                <Database size={14} />
                Import Phase 5F (87)
              </button>
            )}
            <button
              type="button"
              className="button button-secondary button-sm"
              onClick={() =>
                void runQueueAction(async () => {
                  const rawModels = await api.models();
                  applyModelsInventory(asList<Model>(rawModels, 'models'));
                  const qSnap = await api.analysisQueue();
                  setQueueSnapshot(qSnap);
                })
              }
              disabled={queueActionBusy || loadingInitial}
            >
              <RefreshCw size={14} className={queueActionBusy ? 'spin' : ''} />
              Refresh
            </button>
          </div>
        }
      />

      <AiProvenanceBanner
        scope="fire_smoke_and_anpr"
        provenance={aiProvenance}
        vehicledinoEnabled={Boolean(aiProvenance?.vehicledino_enabled_by_policy)}
      />

      {error && <Notice kind="error">{error}</Notice>}
      {notice && <Notice kind="success">{notice}</Notice>}

      {/* TAB 1: MODEL CONFIG & UPLOAD QUEUE */}
      {activeVATab === 'config' && (
        <div className="va-top-grid">
        <section className="panel va-config-panel">
          <div className="panel-heading">
            <div>
              <h2>Detection Models</h2>
              <p>
                Choose which AI models to run on uploaded videos. Use <b>Select All Models</b> to detect people, vehicles, and fire/smoke together.
              </p>
            </div>
            <span className="panel-heading-icon">
              <Cpu size={18} />
            </span>
          </div>

          {!loadingInitial && models.length > 0 && (
            <div className="va-multimodel-bar">
              <div className="va-multimodel-title">
                <span>
                  Active selection: <b>{selectedModelsSummaryLabel}</b> ({selectedModelIds.length} of{' '}
                  {models.length})
                </span>
              </div>
              <div className="va-multimodel-presets">
                <button
                  type="button"
                  className={`button va-btn-xs ${
                    allReadyModelsSelected ? 'button-primary' : 'button-secondary'
                  }`}
                  onClick={handleSelectAllReadyModels}
                  disabled={readyModels.length === 0}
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
                    onClick={() => {
                      const gen = readyModels.filter((m) => m.role !== 'fire_smoke');
                      if (gen.length > 0) setSelectedModelIds([String(gen[0].id)]);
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
                    onClick={() => {
                      const fs = readyModels.filter((m) => m.role === 'fire_smoke');
                      if (fs.length > 0) setSelectedModelIds([String(fs[0].id)]);
                    }}
                  >
                    <Flame size={12} />
                    Fire &amp; Smoke Only
                  </button>
                )}
              </div>
            </div>
          )}

          {loadingInitial ? (
            <LoadingIndicator label="Loading registered models" />
          ) : models.length === 0 ? (
            <EmptyState
              icon={Cpu}
              title="No registered models"
              description="Register General YOLO or Fire/Smoke YOLO26n ONNX in Rules & Zones."
            />
          ) : (
            <div className="va-model-cards">
              {models.map((m) => {
                const idStr = String(m.id);
                const isSelected = selectedModelIds.includes(idStr);
                const isFireSmoke = m.role === 'fire_smoke';
                const fmt = String(
                  m.model_format || (String(m.weights_path || '').endsWith('.onnx') ? 'onnx' : 'pt'),
                ).toUpperCase();
                const classesArr = Array.isArray(m.class_names)
                  ? m.class_names
                  : m.class_names && typeof m.class_names === 'object'
                    ? Object.values(m.class_names)
                    : [];
                const classesText =
                  classesArr.length <= 4 && classesArr.length > 0
                    ? classesArr.join(', ')
                    : `${classesArr.length} COCO classes`;
                const ready = m.available !== false && m.runtime_ready !== false;

                return (
                  <button
                    type="button"
                    key={idStr}
                    disabled={!ready}
                    className={`va-model-card ${isSelected ? 'is-selected' : ''} ${
                      isFireSmoke ? 'is-fire-smoke' : 'is-general'
                    }`}
                    onClick={() => handleToggleModel(m)}
                  >
                    <div className="va-model-card-head">
                      <span className="va-model-role-tag">
                        <span className={`va-model-check ${isSelected ? 'is-checked' : ''}`}>
                          {isSelected ? <Check size={11} /> : null}
                        </span>
                        {isFireSmoke ? <Flame size={13} /> : <Layers size={13} />}
                        {isFireSmoke ? 'Fire & Smoke Role' : 'General Role'}
                      </span>
                      <StatusBadge tone={ready ? (isSelected ? 'good' : 'blue') : 'warn'}>
                        {ready
                          ? isSelected
                            ? 'Selected'
                            : 'Analysis Ready'
                          : m.available === false
                            ? 'Weights Missing'
                            : 'Runtime Missing'}
                      </StatusBadge>
                    </div>
                    <b className="va-model-name">{m.name || `Model ${idStr}`}</b>
                    <div className="va-model-meta">
                      <span>
                        {fmt} · {m.precision || 'FP32'} · {m.image_size || 640}×{m.image_size || 640}
                      </span>
                      <span>Task: {m.task || 'object detection'}</span>
                      <span>Classes: {classesText}</span>
                      {m.sha256 && <code>SHA-256: {String(m.sha256).slice(0, 16)}…</code>}
                    </div>
                  </button>
                );
              })}
            </div>
          )}

          <div className="vi-inline-config-bar">
            <div className="vi-inline-config-header">
              <strong>Vehicle Intelligence &amp; ANPR (FastALPR + OpenVINO)</strong>
              <label className="bulk-checkbox">
                <input
                  type="checkbox"
                  checked={viEnabled}
                  onChange={(e) => setViEnabled(e.target.checked)}
                />
                <span>Enable on detected vehicle frames</span>
              </label>
            </div>
            {viEnabled ? (
              <div className="bulk-toggles-row" style={{ marginTop: 0 }}>
                <label className="bulk-checkbox">
                  <input
                    type="checkbox"
                    checked={viAttributesEnabled}
                    onChange={(e) => setViAttributesEnabled(e.target.checked)}
                  />
                  <span>Colour &amp; Type (OpenVINO ~4ms)</span>
                </label>
                <label
                  className="bulk-checkbox"
                  title={
                    aiProvenance?.vehicledino_enabled_by_policy
                      ? 'Experimental VehicleDINO make/model estimation'
                      : aiProvenance?.vehicledino_disabled_notice ||
                        'Disabled by Phase 0 AI containment (ENABLE_EXPERIMENTAL_VEHICLEDINO=false)'
                  }
                >
                  <input
                    type="checkbox"
                    checked={Boolean(aiProvenance?.vehicledino_enabled_by_policy) && viMakeModelEnabled}
                    disabled={!aiProvenance?.vehicledino_enabled_by_policy}
                    onChange={(e) => setViMakeModelEnabled(e.target.checked)}
                  />
                  <span>
                    Make &amp; Model{' '}
                    {aiProvenance?.vehicledino_enabled_by_policy
                      ? '(Experimental VehicleDINO · ~7.8s/crop)'
                      : '(Disabled by Phase 0 Containment)'}
                  </span>
                </label>
                <label className="bulk-checkbox">
                  <span>OCR:</span>
                  <select
                    value={viOcrModel}
                    onChange={(e) =>
                      setViOcrModel(
                        e.target.value as 'cct-s-v2-global-model' | 'cct-xs-v2-global-model',
                      )
                    }
                  >
                    <option value="cct-s-v2-global-model">cct-s-v2 (Default)</option>
                    <option value="cct-xs-v2-global-model">cct-xs-v2 (Faster CPU)</option>
                  </select>
                </label>
              </div>
            ) : null}
          </div>

          <TechnicalDetails summary="Advanced sampling & confidence settings">
            <div className="va-sampling-grid">
              <label>
                <span>Frame sampling rate</span>
                <select
                  value={String(samplingFps)}
                  onChange={(ev) => setSamplingFps(Number(ev.target.value))}
                >
                  {SAMPLING_OPTIONS.map((opt) => (
                    <option key={opt.value} value={String(opt.value)}>
                      {opt.label} — {opt.hint}
                    </option>
                  ))}
                </select>
              </label>

              <label>
                <span>Confidence threshold</span>
                <input
                  type="number"
                  min={0.05}
                  max={0.99}
                  step={0.05}
                  value={confidenceOverride}
                  onChange={(ev) => setConfidenceOverride(ev.target.value)}
                />
              </label>
            </div>

            <div className="va-sampling-disclaimer">
              <SlidersHorizontal size={14} />
              <span>
                {samplingFps > 0
                  ? `Analyzing ${samplingFps} frames per second balances CPU speed with continuous tracking across intermediate frames.`
                  : 'Full frame rate selected: every decoded frame will be analyzed.'}
              </span>
            </div>
          </TechnicalDetails>
        </section>

        <section className="panel va-upload-panel">
          <div className="panel-heading">
            <div>
              <h2>Upload Videos</h2>
              <p>
                Drop one or more video files to add them to the processing queue.
              </p>
            </div>
            <span className="panel-heading-icon">
              <Upload size={18} />
            </span>
          </div>

          <div
            className={`va-dropzone ${dragActive ? 'is-drag-active' : ''}`}
            onDragOver={(ev) => {
              ev.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={handleDropFiles}
            onClick={() => fileInputRef.current?.click()}
            role="button"
            tabIndex={0}
            onKeyDown={(ev) => {
              if (ev.key === 'Enter' || ev.key === ' ') {
                ev.preventDefault();
                fileInputRef.current?.click();
              }
            }}
          >
            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept=".mp4,.avi,.mov,.mkv,.webm,.m4v,.mpg,.mpeg,video/*"
              onChange={(ev) => stageIncomingFiles(ev.target.files)}
              hidden
            />
            <Upload size={22} />
            <b>Drop one or multiple video files here, or click to browse</b>
            <span>
              Validated via FFprobe &amp; OpenCV (.mp4, .avi, .mov, .mkv, .webm, .mpg). Invalid files are isolated per-file.
            </span>
          </div>

          {stagedFiles.length > 0 && (
            <div className="va-staged-files">
              <div className="va-staged-header">
                <b>{stagedFiles.length} file(s) staged for queueing</b>
                <button
                  type="button"
                  className="button button-secondary va-btn-xs"
                  onClick={() => setStagedFiles([])}
                  disabled={uploading}
                >
                  Clear list
                </button>
              </div>
              <div className="va-staged-list">
                {stagedFiles.map((file, idx) => (
                  <div className="va-staged-row" key={`${file.name}-${idx}`}>
                    <FileVideo size={14} />
                    <span className="va-staged-name">{file.name}</span>
                    <small>{formatBytes(file.size)}</small>
                    <button
                      type="button"
                      className="icon-button"
                      aria-label={`Remove ${file.name}`}
                      disabled={uploading}
                      onClick={() =>
                        setStagedFiles((prev) => prev.filter((_, i) => i !== idx))
                      }
                    >
                      <X size={13} />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {uploading && (() => {
            const timing = formatProgressTiming(uploadStartedAt, uploadProgress, progressNowMs);
            return (
              <div className="va-upload-progress">
                <div className="va-upload-progress-head">
                  <span>Streaming &amp; validating upload batch…</span>
                  <b>{uploadProgress}%</b>
                </div>
                <div className="va-progress-track">
                  <div className="va-progress-fill" style={{ width: `${uploadProgress}%` }} />
                </div>
                {timing && (
                  <div className="va-progress-eta-row">
                    <span className="va-progress-eta-meta">
                      <span>Elapsed: {timing.elapsed}</span>
                      {timing.remaining && <span>Est. remaining: {timing.remaining}</span>}
                    </span>
                  </div>
                )}
              </div>
            );
          })()}

          <div className="va-upload-actions">
            <button
              type="button"
              className="button button-primary"
              disabled={
                stagedFiles.length === 0 ||
                uploading ||
                selectedModels.length === 0 ||
                selectedModels.some((m) => m.runtime_ready === false)
              }
              onClick={() => void handleEnqueueStagedFiles()}
            >
              {uploading ? <LoaderCircle size={15} className="spin" /> : <Play size={15} />}
              Enqueue {stagedFiles.length > 0 ? `${stagedFiles.length} Video(s)` : 'Selected Videos'}
            </button>

            {datasetAvailable && advancedMode && (
              <button
                type="button"
                className="button button-secondary"
                onClick={() => setDatasetModalOpen(true)}
                disabled={uploading}
              >
                <FolderOpen size={15} />
                Browse Benchmark Video Catalogue (87)
              </button>
            )}
          </div>

          {lastBatchResults.length > 0 && (
            <div className="va-batch-validation-summary">
              <b>Last enqueue validation report</b>
              {lastBatchResults.map((res, idx) => (
                <div
                  key={`${res.filename}-${idx}`}
                  className={`va-validation-item ${res.accepted ? 'is-ok' : 'is-err'}`}
                >
                  {res.accepted ? <CheckCircle2 size={13} /> : <AlertCircle size={13} />}
                  <span>{res.filename}</span>
                  <small>
                    {res.accepted
                      ? `Queued (${res.is_normalized ? 'normalized MJPEG processing copy' : res.status})`
                      : res.error || 'Validation failed'}
                  </small>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
      )}

      {/* TAB 2: PERSISTENT FIFO ANALYSIS QUEUE */}
      {activeVATab === 'queue' && (
      <section className="panel va-queue-panel">
        <div className="panel-heading">
          <div>
            <h2>3. Persistent FIFO analysis queue</h2>
            <p>
              Sequential CPU execution (concurrency: {queueSnapshot?.concurrency ?? 1}). Failed jobs are isolated and never halt remaining queued videos.
            </p>
          </div>

          <div className="va-queue-controls">
            <StatusBadge
              tone={
                queueSnapshot?.paused
                  ? 'warn'
                  : queueSnapshot?.worker_state === 'processing'
                    ? 'good'
                    : 'neutral'
              }
            >
              Worker: {(queueSnapshot?.worker_state || 'idle').toUpperCase()}
            </StatusBadge>

            {queueSnapshot?.paused ? (
              <button
                type="button"
                className="button button-primary va-btn-sm"
                disabled={queueActionBusy}
                onClick={() =>
                  void runQueueAction(() => api.resumeAnalysisQueue(), 'Queue resumed.')
                }
              >
                <Play size={14} />
                Resume queue
              </button>
            ) : (
              <>
                <button
                  type="button"
                  className="button button-secondary va-btn-sm"
                  disabled={queueActionBusy}
                  onClick={() =>
                    void runQueueAction(() => api.startAnalysisQueue(), 'Queue started.')
                  }
                >
                  <Play size={14} />
                  Start queue
                </button>
                <button
                  type="button"
                  className="button button-secondary va-btn-sm"
                  disabled={queueActionBusy}
                  onClick={() =>
                    void runQueueAction(() => api.pauseAnalysisQueue(), 'Queue paused.')
                  }
                >
                  <Pause size={14} />
                  Pause queue
                </button>
              </>
            )}

            <button
              type="button"
              className="button button-secondary va-btn-sm"
              disabled={queueActionBusy}
              onClick={() =>
                void runQueueAction(
                  () => api.clearCompletedQueue(),
                  'Cleared finished items from queue view (source videos and history preserved).',
                )
              }
            >
              <Check size={14} />
              Clear completed
            </button>
          </div>
        </div>

        {queueSnapshot && queueSnapshot.batches.length > 0 && (
          <div className="va-batches-strip">
            {queueSnapshot.batches.slice(0, 4).map((b) => (
              <div className="va-batch-chip" key={b.id}>
                <div className="va-batch-chip-top">
                  <b>{b.name || `Batch ${b.id.slice(0, 8)}`}</b>
                  <span>{Math.round(b.overall_progress)}%</span>
                </div>
                <small>
                  {b.total_videos} videos · {b.completed_count} done · {b.processing_count} active ·{' '}
                  {b.queued_count} queued
                  {b.failed_count > 0 ? ` · ${b.failed_count} failed` : ''}
                </small>
                <div className="va-progress-track va-progress-xs">
                  <div
                    className="va-progress-fill"
                    style={{ width: `${Math.min(100, b.overall_progress)}%` }}
                  />
                </div>
              </div>
            ))}
          </div>
        )}

        {!queueSnapshot || queueSnapshot.jobs.length === 0 ? (
          <div className="va-empty-queue-bar">
            <span>
              Queue is currently empty. Upload videos above or inspect any completed job from History below.
            </span>
          </div>
        ) : (
          <div className="va-queue-table-wrap">
            <table className="va-table">
              <thead>
                <tr>
                  <th>Pos</th>
                  <th>Video</th>
                  <th>Model (Snapshotted)</th>
                  <th>Sampling</th>
                  <th>Status</th>
                  <th>Progress</th>
                  <th>Duration</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {queueSnapshot.jobs.map((job) => {
                  const jid = String(job.id);
                  const st = canonicalStatus(job);
                  const isSel = jid === selectedJobId;
                  const active = ACTIVE_QUEUE_STATUSES.has(st);

                  return (
                    <tr
                      key={jid}
                      className={isSel ? 'is-selected-row' : ''}
                      onClick={() => openJobInPlayer(jid)}
                    >
                      <td>
                        {st === 'PROCESSING'
                          ? 'ACTIVE'
                          : job.queue_position
                            ? `#${job.queue_position}`
                            : '—'}
                      </td>
                      <td>
                        <div className="va-queue-video-cell">
                          <b>{job.source_filename || job.id}</b>
                          <small>
                            {job.source_type === 'dataset_import'
                              ? `Dataset: ${job.dataset_source_name || 'phase5f'}${
                                  job.is_normalized_processing_copy ? ' · Normalized MJPEG' : ''
                                }`
                              : 'Uploaded file'}
                          </small>
                          {job.error && <small className="va-inline-err">{job.error}</small>}
                        </div>
                      </td>
                      <td>
                        <div className="va-queue-model-cell">
                          <span>{job.model_name || 'Model'}</span>
                          <small>
                            {job.model_role || 'general'} ·{' '}
                            {(job.model_format || 'pt').toUpperCase()}
                          </small>
                        </div>
                      </td>
                      <td>{formatSamplingLabel(job.sampling_fps)}</td>
                      <td>
                        <StatusBadge tone={statusBadgeTone(st)}>{st}</StatusBadge>
                      </td>
                      <td>
                        <div className="va-queue-prog-cell">
                          <div className="va-progress-track va-progress-sm">
                            <div
                              className="va-progress-fill"
                              style={{ width: `${Math.round(job.progress || 0)}%` }}
                            />
                          </div>
                          <small>
                            {Math.round(job.progress || 0)}%
                            {job.processing_fps ? ` · ${job.processing_fps.toFixed(1)} inf/s` : ''}
                            {active && (() => {
                              const startRaw = job.started_at || job.created_at;
                              const startMs = startRaw ? Date.parse(startRaw) : NaN;
                              const timing = Number.isFinite(startMs)
                                ? formatProgressTiming(startMs, job.progress || 0, progressNowMs)
                                : null;
                              if (!timing) return '';
                              return ` · ${timing.elapsed}${timing.remaining ? ` (ETA ${timing.remaining})` : ''}`;
                            })()}
                          </small>
                        </div>
                      </td>
                      <td>
                        {job.video_duration_s ? `${job.video_duration_s.toFixed(2)}s` : '—'}
                      </td>
                      <td onClick={(ev) => ev.stopPropagation()}>
                        <div className="va-row-actions">
                          <button
                            type="button"
                            className="button button-secondary va-btn-xs"
                            onClick={() => openJobInPlayer(jid)}
                          >
                            Open
                          </button>

                          {active && st !== 'CANCELLING' && (
                            <button
                              type="button"
                              className="button button-secondary va-btn-xs"
                              onClick={() =>
                                void runQueueAction(
                                  () => api.cancelAnalysis(jid),
                                  `Cancellation requested for ${job.source_filename}.`,
                                )
                              }
                            >
                              <Square size={12} />
                              Cancel
                            </button>
                          )}

                          {(st === 'FAILED' || st === 'CANCELLED') && (
                            <button
                              type="button"
                              className="button button-secondary va-btn-xs"
                              onClick={() =>
                                void runQueueAction(
                                  () => api.retryAnalysisJob(jid),
                                  `Re-queued ${job.source_filename}.`,
                                )
                              }
                            >
                              <RotateCcw size={12} />
                              Retry
                            </button>
                          )}

                          {(st === 'PENDING' || st === 'QUEUED') && (
                            <button
                              type="button"
                              className="button button-secondary va-btn-xs"
                              onClick={() =>
                                void runQueueAction(
                                  () => api.removeQueuedJob(jid),
                                  `Removed ${job.source_filename} from queue.`,
                                )
                              }
                            >
                              <Trash2 size={12} />
                              Remove
                            </button>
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
      )}

      {/* TAB 3: DUAL VIDEO PREVIEW PLAYER STAGE */}
      {activeVATab === 'player' && (
      <section className="panel va-dual-player-panel" ref={dualStageRef}>
        <div className="panel-heading">
          <div>
            <h2>
              4. Synchronized dual video preview
              {selectedJob ? ` — ${selectedJob.source_filename}` : ''}
            </h2>
            <p>
              Left: unmodified Original Video (retaining source resolution &amp; audio). Right: separate AI Analyzed Video showing real detections and explicit frame sampling status.
            </p>
          </div>

          {selectedJob && (
            <div className="va-dual-header-actions">
              <StatusBadge tone={statusBadgeTone(selectedStatus)}>{selectedStatus}</StatusBadge>
              <button
                type="button"
                className="button button-secondary va-btn-sm"
                onClick={() => setJsonModalOpen(true)}
              >
                <FileJson size={14} />
                JSON
              </button>
              {selectedTerminal && (
                <>
                  <button
                    type="button"
                    className="button button-secondary va-btn-sm"
                    onClick={() => void handleExportStandardJson()}
                  >
                    <Download size={14} />
                    Export JSON
                  </button>
                  <button
                    type="button"
                    className="button button-primary va-btn-sm"
                    onClick={() => void handleExportPhase5fJson()}
                  >
                    <Download size={14} />
                    Phase 5F JSON
                  </button>
                </>
              )}
              <button
                type="button"
                className={`button va-btn-sm ${
                  contextOverlayEnabled ? 'button-primary' : 'button-secondary'
                }`}
                onClick={toggleContextOverlay}
                aria-pressed={contextOverlayEnabled}
                title="Toggle live contextual video information overlay from JSON/JSONL analysis results"
              >
                <MessageSquareText size={14} />
                {contextOverlayEnabled ? 'Context Overlay: On' : 'Context Overlay: Off'}
              </button>
              <button
                type="button"
                className="button button-secondary va-btn-sm"
                onClick={toggleDualFullscreen}
                title="Fullscreen synchronized dual view"
              >
                <Maximize2 size={14} />
                Fullscreen
              </button>
            </div>
          )}
        </div>

        {!selectedJob && !stagedPreviewUrl ? (
          <EmptyState
            icon={FileVideo}
            title="Select or enqueue a video to begin inspection"
            description="Choose any queued or completed job, or upload new footage to begin analysis."
            action={
              <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', justifyContent: 'center' }}>
                <button
                  type="button"
                  className="button button-primary"
                  onClick={() => setActiveVATab('queue')}
                >
                  Open Batch Queue
                </button>
                <button
                  type="button"
                  className="button button-secondary"
                  onClick={() => setActiveVATab('config')}
                >
                  Upload Video
                </button>
              </div>
            }
          />
        ) : (
          <>
            {/* ASSESSED ORIGINAL DIMENSIONS & NON-CROPPING ZOOM CONTROLS BAR */}
            <div className="va-zoom-toolbar">
              <div className="va-dims-badge">
                <Move size={13} />
                <span>
                  Original dimensions:{' '}
                  <b>{describeAspectRatio(assessedDims.width, assessedDims.height)}</b>
                </span>
                <small>
                  Rendered: {inlineMediaSize.width}×{inlineMediaSize.height}px (
                  {inlineMediaSize.effectivePctOfNative}% of native · 0% cropped)
                </small>
              </div>

              <div className="va-zoom-controls">
                <button
                  type="button"
                  className={`button va-btn-xs ${
                    zoomMode === 'fit' && Math.abs(zoomFactor - 1.0) < 0.01
                      ? 'button-primary'
                      : 'button-secondary'
                  }`}
                  onClick={() => {
                    setZoomMode('fit');
                    setZoomFactor(1.0);
                  }}
                  title="Fit entire original video inside viewport with zero cropping"
                >
                  Fit (Uncropped)
                </button>

                <button
                  type="button"
                  className={`button va-btn-xs ${
                    zoomMode === 'native' && Math.abs(zoomFactor - 1.0) < 0.01
                      ? 'button-primary'
                      : 'button-secondary'
                  }`}
                  onClick={() => {
                    setZoomMode('native');
                    setZoomFactor(1.0);
                  }}
                  title="Display exact 1:1 original video pixel dimensions"
                >
                  1:1 Actual ({assessedDims.width}×{assessedDims.height})
                </button>

                <button
                  type="button"
                  className="button button-secondary va-btn-xs"
                  onClick={() => adjustInlineZoom(-0.25)}
                  disabled={zoomFactor <= 0.25}
                  title="Zoom out without cropping"
                >
                  <ZoomOut size={13} />
                  <Minus size={11} />
                </button>

                <input
                  type="range"
                  className="va-zoom-slider"
                  min={0.25}
                  max={3.0}
                  step={0.05}
                  value={zoomFactor}
                  onChange={(ev) => setZoomFactor(Number(ev.target.value))}
                  aria-label="Video zoom level"
                />

                <span className="va-zoom-readout">{Math.round(zoomFactor * 100)}%</span>

                <button
                  type="button"
                  className="button button-secondary va-btn-xs"
                  onClick={() => adjustInlineZoom(0.25)}
                  disabled={zoomFactor >= 3.0}
                  title="Zoom in and drag/scroll to pan across frame details"
                >
                  <ZoomIn size={13} />
                  <Plus size={11} />
                </button>
              </div>
            </div>

            <div className="va-dual-stage">
              {/* LEFT PANE: ORIGINAL VIDEO */}
              <div className="va-video-pane">
                <div className="va-pane-bar">
                  <div>
                    <span className="va-pane-eyebrow">LEFT · ORIGINAL VIDEO</span>
                    <b>
                      {selectedJob
                        ? selectedJob.source_filename
                        : stagedFiles[0]?.name || 'Staged local preview'}
                    </b>
                  </div>
                  <div className="va-pane-badges">
                    {selectedJob?.is_normalized_processing_copy && (
                      <span
                        className="va-norm-badge"
                        title="Original preview plays from untouched raw/ archive; inference used normalized MJPEG processing copy."
                      >
                        raw/ original (MJPEG proc)
                      </span>
                    )}
                    {selectedJob && (
                      <a
                        href={api.analysisRawSourceDownloadUrl(selectedJob.id)}
                        className="button button-secondary va-btn-xs"
                        download
                      >
                        Raw file
                      </a>
                    )}
                    <button
                      type="button"
                      className="icon-button"
                      onClick={() => setExpandedPane('original')}
                      aria-label="Expand original video"
                    >
                      <Maximize2 size={14} />
                    </button>
                  </div>
                </div>

                <div
                  ref={leftViewportRef}
                  className={`va-video-viewport ${isPortraitVideo ? 'is-portrait-stage' : ''} ${
                    zoomFactor > 1.02 || zoomMode === 'native' ? 'is-pannable' : ''
                  }`}
                  onScroll={() => syncPaneScroll('left')}
                  onMouseDown={beginDragPan}
                  onMouseMove={moveDragPan}
                  onMouseUp={endDragPan}
                  onMouseLeave={endDragPan}
                >
                  <div className="va-video-scroll-canvas">
                    <video
                      ref={origVideoRef}
                      key={`orig-${selectedJob?.id || stagedPreviewUrl || 'none'}`}
                      src={
                        selectedJob
                          ? api.analysisSourceVideoUrl(selectedJob.id)
                          : stagedPreviewUrl || undefined
                      }
                      style={{
                        width: `${inlineMediaSize.width}px`,
                        height: `${inlineMediaSize.height}px`,
                      }}
                      className="va-sized-media"
                      playsInline
                      preload="metadata"
                      onTimeUpdate={handlePrimaryTimeUpdate}
                      onLoadedMetadata={(ev) => {
                        const d = ev.currentTarget.duration;
                        if (Number.isFinite(d) && d > 0) setDuration(d);
                        const vw = ev.currentTarget.videoWidth;
                        const vh = ev.currentTarget.videoHeight;
                        if (vw > 0 && vh > 0) {
                          setIntrinsicDims({ width: vw, height: vh });
                        }
                        ev.currentTarget.playbackRate = playbackRate;
                        ev.currentTarget.volume = volume;
                        ev.currentTarget.muted = muted;
                        if (pendingSeekRef.current !== null) {
                          const target = pendingSeekRef.current;
                          pendingSeekRef.current = null;
                          seekBothVideos(target);
                        }
                      }}
                      onPlay={() => {
                        setIsPlaying(true);
                        if (aiVideoRef.current && aiVideoRef.current.paused) {
                          void aiVideoRef.current.play().catch(() => undefined);
                        }
                      }}
                      onPause={() => {
                        setIsPlaying(false);
                        if (aiVideoRef.current && !aiVideoRef.current.paused) {
                          aiVideoRef.current.pause();
                        }
                      }}
                      onEnded={() => setIsPlaying(false)}
                      onError={() =>
                        setSourceMediaError(
                          'Original video preview stream could not be decoded by the browser.',
                        )
                      }
                    />
                  </div>
                  {sourceMediaError && (
                    <div className="va-pane-error-overlay">{sourceMediaError}</div>
                  )}
                </div>
              </div>

              {/* RIGHT PANE: AI ANALYZED VIDEO */}
              <div className="va-video-pane">
                <div className="va-pane-bar">
                  <div>
                    <span className="va-pane-eyebrow">RIGHT · AI ANALYZED VIDEO</span>
                    <b>
                      {selectedJob
                        ? `${selectedJob.model_name || 'AI Model'} (${formatSamplingLabel(
                            selectedJob.sampling_fps,
                          )})`
                        : 'Enqueue job to run AI analysis'}
                    </b>
                  </div>
                  <div className="va-pane-badges">
                    {selectedJob && (
                      <span className="va-sampling-pill">
                        {selectedJob.analyzed_frames_count ?? 0} inferenced ·{' '}
                        {selectedJob.skipped_frames_count ?? 0} tracked/pass-through
                      </span>
                    )}
                    <button
                      type="button"
                      className="icon-button"
                      onClick={() => setExpandedPane('analyzed')}
                      aria-label="Expand AI analyzed video"
                    >
                      <Maximize2 size={14} />
                    </button>
                  </div>
                </div>

                <div
                  ref={rightViewportRef}
                  className={`va-video-viewport ${isPortraitVideo ? 'is-portrait-stage' : ''} ${
                    zoomFactor > 1.02 || zoomMode === 'native' ? 'is-pannable' : ''
                  }`}
                  onScroll={() => syncPaneScroll('right')}
                  onMouseDown={beginDragPan}
                  onMouseMove={moveDragPan}
                  onMouseUp={endDragPan}
                  onMouseLeave={endDragPan}
                >
                  {!selectedJob ? (
                    <div className="va-video-placeholder">
                      <Eye size={24} />
                      <b>Waiting to enqueue</b>
                      <span>Click Enqueue above to start AI detection.</span>
                    </div>
                  ) : !selectedTerminal ? (
                    selectedStatus === 'PROCESSING' ? (
                      <div className="va-video-scroll-canvas">
                        <img
                          key={`live-${selectedJob.id}-${previewNonce}`}
                          src={api.analysisPreviewUrl(selectedJob.id, previewNonce)}
                          alt="Live AI annotated frame stream"
                          style={{
                            width: `${inlineMediaSize.width}px`,
                            height: `${inlineMediaSize.height}px`,
                          }}
                          className="va-sized-media"
                          onLoad={(ev) => {
                            const nw = ev.currentTarget.naturalWidth;
                            const nh = ev.currentTarget.naturalHeight;
                            if (nw > 0 && nh > 0 && intrinsicDims.width === 0) {
                              setIntrinsicDims({ width: nw, height: nh });
                            }
                          }}
                        />
                      </div>
                    ) : (
                      <div className="va-video-placeholder">
                        <Clock3 size={24} />
                        <b>Job is {selectedStatus}</b>
                        <span>
                          {selectedJob.queue_position
                            ? `Queue position #${selectedJob.queue_position} — waiting for single CPU worker.`
                            : 'Preparing video stream…'}
                        </span>
                      </div>
                    )
                  ) : selectedJob.annotated_video_available ? (
                    <div className="va-video-scroll-canvas">
                      <video
                        ref={aiVideoRef}
                        key={`ai-${selectedJob.id}`}
                        src={api.analysisAnnotatedVideoUrl(selectedJob.id)}
                        style={{
                          width: `${inlineMediaSize.width}px`,
                          height: `${inlineMediaSize.height}px`,
                        }}
                        className="va-sized-media"
                        playsInline
                        muted
                        preload="metadata"
                        onLoadedMetadata={(ev) => {
                          ev.currentTarget.playbackRate = playbackRate;
                          if (duration <= 0 && Number.isFinite(ev.currentTarget.duration)) {
                            setDuration(ev.currentTarget.duration);
                          }
                          if (
                            intrinsicDims.width === 0 &&
                            ev.currentTarget.videoWidth > 0 &&
                            ev.currentTarget.videoHeight > 0
                          ) {
                            setIntrinsicDims({
                              width: ev.currentTarget.videoWidth,
                              height: ev.currentTarget.videoHeight,
                            });
                          }
                          if (pendingSeekRef.current !== null) {
                            const target = pendingSeekRef.current;
                            try {
                              ev.currentTarget.currentTime = target;
                            } catch {
                              // Ignore seek failure
                            }
                          }
                        }}
                        onSeeked={(ev) => {
                          if (!syncingRef.current && origVideoRef.current) {
                            const diff = Math.abs(
                              ev.currentTarget.currentTime - origVideoRef.current.currentTime,
                            );
                            if (diff > 0.08) {
                              seekBothVideos(ev.currentTarget.currentTime);
                            }
                          }
                        }}
                        onError={() =>
                          setAiMediaError('Annotated H.264 output video failed to load.')
                        }
                      />
                    </div>
                  ) : (
                    <div className="va-video-placeholder">
                      <AlertCircle size={24} />
                      <b>Annotated video unavailable</b>
                      <span>
                        {selectedJob.annotated_video_error ||
                          selectedJob.error ||
                          'No playable output artifact was generated for this job.'}
                      </span>
                    </div>
                  )}
                  {aiMediaError && <div className="va-pane-error-overlay">{aiMediaError}</div>}
                  {selectedJob && selectedTerminal && (
                    <ContextualVideoOverlay
                      enabled={contextOverlayEnabled}
                      feed={contextFeed}
                      loading={contextFeedLoading}
                      currentTime={currentTime}
                      videoWidth={assessedDims.width}
                      videoHeight={assessedDims.height}
                      stageWidth={paneStageSize.width}
                      stageHeight={paneStageSize.height}
                      renderedVideoWidth={inlineMediaSize.width}
                      bottomClearancePx={12}
                      compact={true}
                    />
                  )}
                </div>
              </div>
            </div>

            {/* SHARED SYNCHRONIZED PLAYBACK CONTROLLER */}
            <div className="va-shared-controller">
              <div className="va-transport-buttons">
                <button
                  type="button"
                  className="button button-primary va-btn-sm"
                  onClick={() => void togglePlayBoth()}
                >
                  {isPlaying ? <Pause size={15} /> : <Play size={15} />}
                  {isPlaying ? 'Pause' : 'Play Both'}
                </button>

                <button
                  type="button"
                  className="button button-secondary va-btn-xs"
                  onClick={() => stepFrames(-1)}
                  title="Step backward 1 frame"
                >
                  <ChevronLeft size={14} />
                  -1f
                </button>

                <button
                  type="button"
                  className="button button-secondary va-btn-xs"
                  onClick={() => stepFrames(1)}
                  title="Step forward 1 frame"
                >
                  +1f
                  <ChevronRight size={14} />
                </button>

                <span className="va-time-readout">
                  <b>{formatPts(currentTime)}</b> / {formatPts(effectiveDuration)}
                </span>
              </div>

              <input
                type="range"
                className="va-seek-slider"
                min={0}
                max={effectiveDuration > 0 ? effectiveDuration : 1}
                step={0.01}
                value={Math.min(currentTime, effectiveDuration > 0 ? effectiveDuration : 1)}
                onChange={(ev) => seekBothVideos(Number(ev.target.value))}
                aria-label="Synchronized dual video timeline seek"
              />

              <div className="va-transport-right">
                <label className="va-rate-picker">
                  <span>Speed</span>
                  <select
                    value={String(playbackRate)}
                    onChange={(ev) => handleRateChange(Number(ev.target.value))}
                  >
                    {PLAYBACK_RATES.map((r) => (
                      <option key={r} value={String(r)}>
                        {r}×
                      </option>
                    ))}
                  </select>
                </label>

                <button
                  type="button"
                  className="icon-button"
                  onClick={() => handleVolumeChange(volume, !muted)}
                  aria-label={muted ? 'Unmute original audio' : 'Mute original audio'}
                  title="Audio plays from the Original Video stream"
                >
                  {muted || volume === 0 ? <VolumeX size={15} /> : <Volume2 size={15} />}
                </button>

                <input
                  type="range"
                  className="va-volume-slider"
                  min={0}
                  max={1}
                  step={0.05}
                  value={muted ? 0 : volume}
                  onChange={(ev) => {
                    const v = Number(ev.target.value);
                    handleVolumeChange(v, v === 0);
                  }}
                  aria-label="Original video audio volume"
                />
              </div>
            </div>

            {/* =================================================================
                SECTION E: INTERACTIVE DETECTION TIMELINE
                ================================================================= */}
            {selectedJob && (
              <div className="va-timeline-box">
                <div className="va-timeline-header">
                  <b>5. Interactive PTS detection &amp; sampling timeline</b>
                  <span>
                    Click any marker or point on the timeline to seek both players · PTS source:{' '}
                    <code>{selectedJob.detection_summary?.pts_source || 'ffprobe_packet_pts'}</code>
                  </span>
                </div>

                <div
                  className="va-timeline-tracks"
                  onClick={(ev) => {
                    if (effectiveDuration <= 0) return;
                    const rect = ev.currentTarget.getBoundingClientRect();
                    const ratio = Math.max(
                      0,
                      Math.min(1, (ev.clientX - rect.left) / Math.max(1, rect.width)),
                    );
                    seekBothVideos(ratio * effectiveDuration);
                  }}
                >
                  {/* Playhead */}
                  {effectiveDuration > 0 && (
                    <div
                      className="va-timeline-playhead"
                      style={{
                        left: `${Math.min(100, (currentTime / effectiveDuration) * 100)}%`,
                      }}
                    />
                  )}

                  {/* Fire Track */}
                  <div className="va-timeline-track">
                    <span className="va-track-label is-fire">FIRE</span>
                    <div className="va-track-bar">
                      {effectiveDuration > 0 &&
                        fireEvents.map((ev) => {
                          const left = (ev.start_seconds / effectiveDuration) * 100;
                          const width = Math.max(
                            0.8,
                            ((ev.end_seconds - ev.start_seconds) / effectiveDuration) * 100,
                          );
                          return (
                            <button
                              type="button"
                              key={ev.event_id}
                              className="va-track-segment is-fire"
                              style={{ left: `${left}%`, width: `${width}%` }}
                              title={`MODEL_PROPOSED Fire: ${formatPts(ev.start_seconds)}–${formatPts(ev.end_seconds)} (max ${(Number(ev.max_confidence || 0) * 100).toFixed(1)}%)`}
                              onClick={(e) => {
                                e.stopPropagation();
                                seekBothVideos(ev.start_seconds);
                              }}
                            />
                          );
                        })}
                      {effectiveDuration > 0 &&
                        frameResults.map((fr) => {
                          const hasFire = (fr.detections || []).some(
                            (d) => String(d.class_name || '').toLowerCase() === 'fire',
                          );
                          if (!hasFire) return null;
                          const ts = fr.source_timestamp ?? fr.timestamp_seconds;
                          return (
                            <span
                              key={`ftick-${fr.frame}`}
                              className="va-track-dot is-fire"
                              style={{ left: `${(ts / effectiveDuration) * 100}%` }}
                            />
                          );
                        })}
                    </div>
                  </div>

                  {/* Smoke Track */}
                  <div className="va-timeline-track">
                    <span className="va-track-label is-smoke">SMOKE</span>
                    <div className="va-track-bar">
                      {effectiveDuration > 0 &&
                        smokeEvents.map((ev) => {
                          const left = (ev.start_seconds / effectiveDuration) * 100;
                          const width = Math.max(
                            0.8,
                            ((ev.end_seconds - ev.start_seconds) / effectiveDuration) * 100,
                          );
                          return (
                            <button
                              type="button"
                              key={ev.event_id}
                              className="va-track-segment is-smoke"
                              style={{ left: `${left}%`, width: `${width}%` }}
                              title={`MODEL_PROPOSED Smoke: ${formatPts(ev.start_seconds)}–${formatPts(ev.end_seconds)} (max ${(Number(ev.max_confidence || 0) * 100).toFixed(1)}%)`}
                              onClick={(e) => {
                                e.stopPropagation();
                                seekBothVideos(ev.start_seconds);
                              }}
                            />
                          );
                        })}
                      {effectiveDuration > 0 &&
                        frameResults.map((fr) => {
                          const hasSmoke = (fr.detections || []).some(
                            (d) => String(d.class_name || '').toLowerCase() === 'smoke',
                          );
                          if (!hasSmoke) return null;
                          const ts = fr.source_timestamp ?? fr.timestamp_seconds;
                          return (
                            <span
                              key={`stick-${fr.frame}`}
                              className="va-track-dot is-smoke"
                              style={{ left: `${(ts / effectiveDuration) * 100}%` }}
                            />
                          );
                        })}
                    </div>
                  </div>

                  {/* General Objects & Human Verified Track */}
                  <div className="va-timeline-track">
                    <span className="va-track-label is-general">
                      {selectedJob.model_role === 'fire_smoke' ? 'VERIFIED' : 'OBJECTS'}
                    </span>
                    <div className="va-track-bar">
                      {effectiveDuration > 0 &&
                        selectedJob.model_role !== 'fire_smoke' &&
                        frameResults.map((fr) => {
                          const hasGeneralObj = (fr.detections || []).some((d) => {
                            const cn = String(d.class_name || '').toLowerCase();
                            return (
                              d.source_model === 'general' ||
                              (cn !== '' && cn !== 'fire' && cn !== 'smoke')
                            );
                          });
                          if (!hasGeneralObj) return null;
                          const ts = fr.source_timestamp ?? fr.timestamp_seconds;
                          return (
                            <span
                              key={`gtick-${fr.frame}`}
                              className="va-track-dot is-general"
                              style={{ left: `${(ts / effectiveDuration) * 100}%` }}
                            />
                          );
                        })}
                      {effectiveDuration > 0 &&
                        reviewEvents
                          .filter((ev) => ev.review_status === 'HUMAN_VERIFIED')
                          .map((ev, idx) => {
                            const left = (ev.start_seconds / effectiveDuration) * 100;
                            const width = Math.max(
                              0.8,
                              ((ev.end_seconds - ev.start_seconds) / effectiveDuration) * 100,
                            );
                            return (
                              <button
                                type="button"
                                key={ev.event_id || idx}
                                className="va-track-segment is-verified"
                                style={{ left: `${left}%`, width: `${width}%` }}
                                title={`HUMAN_VERIFIED ${ev.class_name}: ${formatPts(ev.start_seconds)}–${formatPts(ev.end_seconds)}`}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  seekBothVideos(ev.start_seconds);
                                }}
                              />
                            );
                          })}
                    </div>
                  </div>

                  {/* Sampled Frames Audit Track */}
                  <div className="va-timeline-track">
                    <span className="va-track-label">SAMPLED</span>
                    <div className="va-track-bar va-sampled-bar">
                      {effectiveDuration > 0 &&
                        frameResults.slice(0, 400).map((fr) => {
                          const ts = fr.source_timestamp ?? fr.timestamp_seconds;
                          return (
                            <span
                              key={`samp-${fr.frame}`}
                              className="va-sampled-tick"
                              style={{ left: `${(ts / effectiveDuration) * 100}%` }}
                            />
                          );
                        })}
                    </div>
                  </div>
                </div>
              </div>
            )}
          </>
        )}
      </section>
      )}

      {/* TAB 4: MULTI-VIDEO ANALYSIS WALL */}
      {activeVATab === 'wall' && (
        <AnalysisVideoWall
          userId={String(user?.id ?? 'anonymous')}
          canManageReview={user?.role !== 'viewer'}
          onOpenJobInDualPlayer={(jid, seekSec) => openJobInPlayer(jid, seekSec)}
          pendingHandoff={pendingWallHandoff}
          onConsumedHandoff={onConsumedWallHandoff}
          wallFullscreen={wallFullscreen}
          onToggleWallFullscreen={onToggleWallFullscreen}
        />
      )}

      {/* TAB 5: RESULTS, DETECTIONS, HUMAN REVIEW & HISTORY */}
      {activeVATab === 'results' && (
        selectedJob ? (
        <section className="panel va-results-workspace">
          <div className="va-tabs-bar">
            <button
              type="button"
              className={`va-tab-btn ${activeResultsTab === 'events' ? 'is-active' : ''}`}
              onClick={() => setActiveResultsTab('events')}
            >
              Detected Events ({fireEvents.length + smokeEvents.length + generalEvents.length})
            </button>
            {advancedMode && (
              <button
                type="button"
                className={`va-tab-btn ${activeResultsTab === 'detections' ? 'is-active' : ''}`}
                onClick={() => setActiveResultsTab('detections')}
              >
                Frame Detections ({selectedJob.result_summary?.total_detections ?? 0})
              </button>
            )}
            <button
              type="button"
              className={`va-tab-btn ${activeResultsTab === 'review' ? 'is-active' : ''}`}
              onClick={() => setActiveResultsTab('review')}
            >
              Human Review
              {selectedJob.human_review?.video_classification
                ? ` (${selectedJob.human_review.video_classification})`
                : ''}
            </button>
            {advancedMode && (
              <button
                type="button"
                className={`va-tab-btn ${activeResultsTab === 'f02' ? 'is-active' : ''}`}
                onClick={() => setActiveResultsTab('f02')}
              >
                Technical Evidence &amp; Exports
                {f02Data?.evidence_assets?.length ? ` (${f02Data.evidence_assets.length})` : ''}
              </button>
            )}
            <button
              type="button"
              className={`va-tab-btn ${activeResultsTab === 'history' ? 'is-active' : ''}`}
              onClick={() => setActiveResultsTab('history')}
            >
              History ({historyJobs.length})
            </button>
          </div>

          {/* TAB 1: DETECTED EVENTS SUMMARY */}
          {activeResultsTab === 'events' && (
            <div className="va-tab-body">
              <div className="va-provenance-banner">
                <StatusBadge tone="warn">AI Detected</StatusBadge>
                <span>
                  Click any detected event to jump both video players to that moment, or confirm/dismiss it in Human Review.
                </span>
              </div>

              <div className="va-metrics-strip">
                <div className="va-stat-box">
                  <span>Proposed Classification</span>
                  <b>{proposed.proposed_video_classification || 'pending'}</b>
                </div>
                <div className="va-stat-box">
                  <span>Proposed Fire Events</span>
                  <b>{fireEvents.length}</b>
                </div>
                <div className="va-stat-box">
                  <span>Proposed Smoke Events</span>
                  <b>{smokeEvents.length}</b>
                </div>
                <div className="va-stat-box">
                  <span>Combined Fire+Smoke</span>
                  <b>{combinedEvents.length}</b>
                </div>
                <div className="va-stat-box">
                  <span>General Object Events</span>
                  <b>{generalEvents.length}</b>
                </div>
                <div className="va-stat-box">
                  <span>Uncertain Spikes</span>
                  <b>{uncertainIntervals.length}</b>
                </div>
                <div className="va-stat-box">
                  <span>Negative Periods</span>
                  <b>{negativePeriods.length}</b>
                </div>
              </div>

              <div className="va-events-columns">
                <div className="va-events-col">
                  <h3>Fire &amp; Smoke Proposed Events (MODEL_PROPOSED)</h3>
                  {fireEvents.length === 0 && smokeEvents.length === 0 && generalEvents.length === 0 ? (
                    <p className="form-hint">No confirmed multi-frame events proposed on this video.</p>
                  ) : (
                    <div className="va-event-cards">
                      {[...fireEvents, ...smokeEvents, ...generalEvents].map((ev) => (
                        <div
                          key={ev.event_id}
                          className={`va-event-card is-${ev.class_name}`}
                          onClick={() => jumpToTimestampInPlayer(ev.start_seconds)}
                        >
                          <div className="va-event-card-top">
                            <b>
                              {ev.class_name.toUpperCase()} · {formatPts(ev.start_seconds)} →{' '}
                              {formatPts(ev.end_seconds)}
                            </b>
                            <StatusBadge tone="warn">{ev.status || 'MODEL_PROPOSED'}</StatusBadge>
                          </div>
                          <small>
                            Detections: {ev.detection_count ?? 1} frames · Max conf:{' '}
                            {((ev.max_confidence || 0) * 100).toFixed(1)}% · Persistence:{' '}
                            {((ev.persistence_ratio || 0) * 100).toFixed(0)}%
                          </small>
                          {(ev.class_name === 'fire' || ev.class_name === 'smoke') && (
                            <div
                              className="va-event-card-actions"
                              onClick={(e) => e.stopPropagation()}
                            >
                              <button
                                type="button"
                                className="button button-secondary va-btn-xs"
                                onClick={() => promoteProposedEventToReview(ev, 'HUMAN_VERIFIED')}
                              >
                                <Check size={12} /> Confirm (HUMAN_VERIFIED)
                              </button>
                              <button
                                type="button"
                                className="button button-secondary va-btn-xs"
                                onClick={() => promoteProposedEventToReview(ev, 'REJECTED')}
                              >
                                <X size={12} /> Reject False Detection
                              </button>
                              <button
                                type="button"
                                className="button button-secondary va-btn-xs"
                                onClick={() => promoteProposedEventToReview(ev, 'UNCERTAIN')}
                              >
                                Mark Uncertain
                              </button>
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="va-events-col">
                  <h3>Combined, Uncertain &amp; Negative Intervals</h3>
                  {combinedEvents.map((ce) => (
                    <div
                      key={ce.event_id}
                      className="va-event-card is-combined"
                      onClick={() => jumpToTimestampInPlayer(ce.start_seconds)}
                    >
                      <b>
                        COMBINED FIRE + SMOKE · {formatPts(ce.start_seconds)} →{' '}
                        {formatPts(ce.end_seconds)}
                      </b>
                      <small>Concurrent hazard overlap ({ce.duration_seconds?.toFixed(2)}s)</small>
                    </div>
                  ))}

                  {uncertainIntervals.map((ui) => (
                    <div
                      key={ui.event_id}
                      className="va-event-card is-uncertain"
                      onClick={() => jumpToTimestampInPlayer(ui.start_seconds)}
                    >
                      <b>
                        UNCERTAIN ({ui.class_name.toUpperCase()}) · {formatPts(ui.start_seconds)}
                      </b>
                      <small>
                        Isolated unconfirmed detection (max{' '}
                        {((ui.max_confidence || 0) * 100).toFixed(1)}%) — click to inspect frame
                      </small>
                    </div>
                  ))}

                  {negativePeriods.slice(0, 6).map((np, idx) => (
                    <div
                      key={`neg-${idx}`}
                      className="va-event-card is-negative"
                      onClick={() => jumpToTimestampInPlayer(np.start_seconds)}
                    >
                      <b>
                        NEGATIVE PERIOD · {formatPts(np.start_seconds)} → {formatPts(np.end_seconds)}
                      </b>
                      <small>
                        {np.analysed_frames} inferenced frames with 0 detections (
                        {np.duration_seconds.toFixed(2)}s)
                      </small>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* TAB 2: DETECTIONS TABLE */}
          {activeResultsTab === 'detections' && (
            <div className="va-tab-body">
              <div className="va-detections-toolbar">
                <label>
                  Class filter:
                  <select
                    value={classFilter}
                    onChange={(ev) => setClassFilter(ev.target.value)}
                  >
                    <option value="all">All classes ({observedClasses.length})</option>
                    {observedClasses.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="va-checkbox-inline">
                  <input
                    type="checkbox"
                    checked={showAllInferencedFrames}
                    onChange={(ev) => setShowAllInferencedFrames(ev.target.checked)}
                  />
                  <span>Include 0-detection inferenced frames</span>
                </label>

                <span className="va-sampling-audit-note">
                  Source frames: {selectedJob.total_frames ?? 0} · Inferenced:{' '}
                  {selectedJob.analyzed_frames_count ?? frameResults.length} · Unsampled skipped:{' '}
                  {selectedJob.skipped_frames_count ?? 0}
                </span>
              </div>

              <div className="va-detections-table-scroll">
                <table className="va-table">
                  <thead>
                    <tr>
                      <th>PTS Timestamp</th>
                      <th>Frame #</th>
                      <th>Inference Status</th>
                      <th>Source Model</th>
                      <th>Class</th>
                      <th>Confidence</th>
                      <th>Bounding Box (Normalized / px)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {flattenedDetections.length === 0 ? (
                      <tr>
                        <td colSpan={7}>
                          No frame records match the current filter.
                        </td>
                      </tr>
                    ) : (
                      flattenedDetections.slice(0, 600).map((row) => {
                        const d = row.detection;
                        const cname = String(d?.class_name || '—').toLowerCase();
                        const srcMod = d?.model_name || d?.source_model || selectedJob.model_role || 'general';
                        const b = d?.bbox;
                        const px = d?.bbox_xyxy;
                        return (
                          <tr
                            key={row.key}
                            onClick={() => jumpToTimestampInPlayer(row.timestamp)}
                            className="va-clickable-row"
                          >
                            <td>
                              <code>{formatPts(row.timestamp)}</code>
                            </td>
                            <td>#{row.frame}</td>
                            <td>
                              <StatusBadge tone="good">{row.inferenceStatus}</StatusBadge>
                            </td>
                            <td>
                              <small>{d ? srcMod : '—'}</small>
                            </td>
                            <td>
                              {d ? (
                                <span className={`va-class-pill is-${cname}`}>
                                  {d.tracking_id ? `#${d.tracking_id} ` : ''}
                                  {d.class_name}
                                </span>
                              ) : (
                                <span className="form-hint">0 detections</span>
                              )}
                            </td>
                            <td>
                              {d && typeof d.confidence === 'number'
                                ? `${(d.confidence * 100).toFixed(1)}%`
                                : '—'}
                            </td>
                            <td>
                              {px && px.length === 4 ? (
                                <code>
                                  [{px.map((v) => Math.round(Number(v))).join(', ')}] px
                                </code>
                              ) : b ? (
                                <code>
                                  ({b.x1.toFixed(3)}, {b.y1.toFixed(3)}) → ({b.x2.toFixed(3)},{' '}
                                  {b.y2.toFixed(3)})
                                </code>
                              ) : (
                                '—'
                              )}
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* TAB 3: HUMAN REVIEW & ANNOTATION (PHASE 9 & 10) */}
          {activeResultsTab === 'review' && (
            <div className="va-tab-body">
              <div className="va-review-grid">
                <div className="va-review-card">
                  <h3>Video-level human classification</h3>
                  <p className="form-hint">
                    Stored in <code>human_verified_annotations</code> independently of{' '}
                    <code>model_predictions</code>.
                  </p>

                  <div className="va-review-fields">
                    <label>
                      <span>Video classification</span>
                      <select
                        value={reviewClassification}
                        onChange={(ev) =>
                          setReviewClassification(ev.target.value as VideoClassification | '')
                        }
                      >
                        <option value="">— Unclassified —</option>
                        {VIDEO_CLASSIFICATIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </select>
                    </label>

                    <label>
                      <span>Reviewer status</span>
                      <select
                        value={reviewStatus}
                        onChange={(ev) =>
                          setReviewStatus(
                            ev.target.value as
                              | 'UNREVIEWED'
                              | 'IN_REVIEW'
                              | 'HUMAN_REVIEWED'
                              | 'HUMAN_VERIFIED'
                              | 'UNCERTAIN',
                          )
                        }
                      >
                        <option value="UNREVIEWED">UNREVIEWED</option>
                        <option value="IN_REVIEW">IN_REVIEW</option>
                        <option value="HUMAN_REVIEWED">HUMAN_REVIEWED (Video level reviewed)</option>
                        <option value="HUMAN_VERIFIED">HUMAN_VERIFIED (Full GT verified)</option>
                        <option value="UNCERTAIN">UNCERTAIN</option>
                      </select>
                    </label>
                  </div>

                  <label className="va-checkbox-inline">
                    <input
                      type="checkbox"
                      checked={timestampsVerified}
                      onChange={(ev) => setTimestampsVerified(ev.target.checked)}
                    />
                    <span>
                      Exact fire/smoke event start &amp; end timestamps have been human-verified
                    </span>
                  </label>

                  <label className="va-notes-label">
                    <span>Reviewer notes</span>
                    <textarea
                      rows={3}
                      value={reviewNotes}
                      onChange={(ev) => setReviewNotes(ev.target.value)}
                      placeholder="Record observations, missed detections, false-alarm causes, or pending timestamp notes…"
                    />
                  </label>

                  <div className="va-review-save-row">
                    <button
                      type="button"
                      className="button button-primary"
                      disabled={savingReview}
                      onClick={() => void handleSaveHumanReview()}
                    >
                      {savingReview ? (
                        <LoaderCircle size={15} className="spin" />
                      ) : (
                        <ShieldCheck size={15} />
                      )}
                      Save Human Review
                    </button>

                    <button
                      type="button"
                      className="button button-secondary"
                      disabled={!selectedTerminal}
                      onClick={() => void handleExportPhase5fJson()}
                    >
                      <Download size={15} />
                      Export Phase 5F JSON
                    </button>
                  </div>
                </div>

                <div className="va-review-card">
                  <h3>Event-level annotations (HUMAN_VERIFIED / REJECTED)</h3>
                  <div className="va-manual-event-builder">
                    <select
                      value={newEventClass}
                      onChange={(ev) => setNewEventClass(ev.target.value as 'fire' | 'smoke')}
                    >
                      <option value="fire">fire</option>
                      <option value="smoke">smoke</option>
                    </select>

                    <div className="va-ts-input-group">
                      <input
                        type="number"
                        step={0.05}
                        min={0}
                        value={newEventStart}
                        onChange={(ev) => setNewEventStart(ev.target.value)}
                        aria-label="Event start seconds"
                      />
                      <button
                        type="button"
                        className="button button-secondary va-btn-xs"
                        onClick={() => setNewEventStart(currentTime.toFixed(2))}
                      >
                        Set Start = {formatPts(currentTime)}
                      </button>
                    </div>

                    <div className="va-ts-input-group">
                      <input
                        type="number"
                        step={0.05}
                        min={0}
                        value={newEventEnd}
                        onChange={(ev) => setNewEventEnd(ev.target.value)}
                        aria-label="Event end seconds"
                      />
                      <button
                        type="button"
                        className="button button-secondary va-btn-xs"
                        onClick={() => setNewEventEnd(currentTime.toFixed(2))}
                      >
                        Set End = {formatPts(currentTime)}
                      </button>
                    </div>

                    <select
                      value={newEventStatus}
                      onChange={(ev) =>
                        setNewEventStatus(ev.target.value as 'HUMAN_VERIFIED' | 'UNCERTAIN')
                      }
                    >
                      <option value="HUMAN_VERIFIED">HUMAN_VERIFIED</option>
                      <option value="UNCERTAIN">UNCERTAIN</option>
                    </select>

                    <input
                      type="text"
                      placeholder="Note (e.g. missed smoke onset)"
                      value={newEventNotes}
                      onChange={(ev) => setNewEventNotes(ev.target.value)}
                    />

                    <button
                      type="button"
                      className="button button-secondary va-btn-sm"
                      onClick={handleAddManualReviewEvent}
                    >
                      <Plus size={14} />
                      Add / Mark Missed Event
                    </button>
                  </div>

                  {reviewEvents.length === 0 ? (
                    <p className="form-hint">
                      No human event annotations recorded yet. Confirm/reject proposed events in Tab 1 or add manual intervals above (do not invent unverified timestamps).
                    </p>
                  ) : (
                    <div className="va-human-events-list">
                      {reviewEvents.map((ev, idx) => (
                        <div className="va-human-event-row" key={ev.event_id || idx}>
                          <span className={`va-class-pill is-${ev.class_name}`}>
                            {ev.class_name}
                          </span>
                          <input
                            type="number"
                            step={0.05}
                            min={0}
                            value={ev.start_seconds}
                            onChange={(e) => {
                              const val = Number(e.target.value);
                              setReviewEvents((prev) =>
                                prev.map((item, i) =>
                                  i === idx ? { ...item, start_seconds: val } : item,
                                ),
                              );
                            }}
                          />
                          <span>→</span>
                          <input
                            type="number"
                            step={0.05}
                            min={0}
                            value={ev.end_seconds}
                            onChange={(e) => {
                              const val = Number(e.target.value);
                              setReviewEvents((prev) =>
                                prev.map((item, i) =>
                                  i === idx ? { ...item, end_seconds: val } : item,
                                ),
                              );
                            }}
                          />
                          <StatusBadge
                            tone={
                              ev.review_status === 'HUMAN_VERIFIED'
                                ? 'good'
                                : ev.review_status === 'REJECTED'
                                  ? 'bad'
                                  : 'warn'
                            }
                          >
                            {ev.review_status}
                          </StatusBadge>
                          <button
                            type="button"
                            className="button button-secondary va-btn-xs"
                            onClick={() => jumpToTimestampInPlayer(ev.start_seconds)}
                          >
                            Seek
                          </button>
                          <button
                            type="button"
                            className="icon-button"
                            onClick={() =>
                              setReviewEvents((prev) => prev.filter((_, i) => i !== idx))
                            }
                            aria-label="Remove event annotation"
                          >
                            <Trash2 size={13} />
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}

          {/* TAB 3B: F02 UNIFIED PROVENANCE, EVIDENCE ASSETS & REVIEW HISTORY */}
          {activeResultsTab === 'f02' && (
            <div className="va-tab-body">
              <div className="f02-inspector-banner">
                <div className="f02-badge-inline">
                  <StatusBadge tone="blue">Unified Event &amp; Evidence Records</StatusBadge>
                  <span>
                    Job <code>{String(selectedJob.id).slice(0, 12)}…</code>
                    {f02Data?.f02_ingested_at
                      ? ` · Indexed ${new Date(f02Data.f02_ingested_at).toLocaleString()}`
                      : ' · Pending terminal ingestion'}
                  </span>
                </div>
                <div className="f02-export-actions">
                  <button
                    type="button"
                    className="button button-secondary va-btn-xs"
                    disabled={!selectedTerminal}
                    onClick={() => void handleExportF02('json')}
                  >
                    <FileJson size={13} />
                    Export F02 JSON
                  </button>
                  <button
                    type="button"
                    className="button button-secondary va-btn-xs"
                    disabled={!selectedTerminal}
                    onClick={() => void handleExportF02('jsonl')}
                  >
                    <Download size={13} />
                    Export F02 JSONL
                  </button>
                </div>
              </div>

              {f02Loading && !f02Data ? (
                <LoadingIndicator label="Loading source metadata, model snapshots, evidence, and reviews" />
              ) : !f02Data ? (
                <p className="form-hint">
                  Source provenance and evidence records will appear automatically once this analysis job completes.
                </p>
              ) : (
                <div className="f02-inspector" style={{ marginTop: 12 }}>
                  <div className="f02-grid-2">
                    <div className="f02-card">
                      <h4>Canonical MediaSource &amp; Timestamp Policy</h4>
                      {f02Data.source ? (
                        <dl className="sc-details">
                          <div>
                            <dt>Source ID</dt>
                            <dd>
                              <code>{f02Data.source.id}</code>
                            </dd>
                          </div>
                          <div>
                            <dt>Original URI</dt>
                            <dd>
                              <code>{f02Data.source.original_uri}</code>
                            </dd>
                          </div>
                          <div>
                            <dt>Processing Derivative</dt>
                            <dd>
                              {f02Data.source.is_normalized_derivative ? (
                                <span className="f02-deriv-pill">
                                  Normalized processing copy ({f02Data.source.processing_uri}) · Original immutable
                                </span>
                              ) : (
                                'Direct original stream (identity)'
                              )}
                            </dd>
                          </div>
                          <div>
                            <dt>Original SHA-256</dt>
                            <dd>
                              <code>{f02Data.source.original_sha256 || 'Not available'}</code>
                            </dd>
                          </div>
                          <div>
                            <dt>Stream Time-Base &amp; Quality</dt>
                            <dd>
                              <code>{f02Data.source.timestamp_quality}</code>
                              {f02Data.source.time_base
                                ? ` (tb=${f02Data.source.time_base.num}/${f02Data.source.time_base.den})`
                                : ''}
                            </dd>
                          </div>
                        </dl>
                      ) : (
                        <p className="form-hint">Source record not yet registered.</p>
                      )}
                    </div>

                    <div className="f02-card">
                      <h4>Immutable Model Provenance Snapshots</h4>
                      {(f02Data.model_provenance?.models || []).length === 0 ? (
                        <p className="form-hint">
                          Model: {selectedJob.model_name || 'Unknown'} ({selectedJob.model_role})
                        </p>
                      ) : (
                        <div className="f02-review-list">
                          {(f02Data.model_provenance.models || []).map((ms, idx) => (
                            <div key={String(ms.snapshot_id || idx)} className="f02-review-entry">
                              <div className="f02-review-entry-head">
                                <b>{String(ms.model_name || 'Model')}</b>
                                <StatusBadge tone="neutral">
                                  {String(ms.model_role || 'general')} ·{' '}
                                  {String(ms.model_format || 'pt').toUpperCase()}
                                </StatusBadge>
                              </div>
                              <small className="cell-sub">
                                SHA-256:{' '}
                                <code>
                                  {ms.model_sha256
                                    ? `${String(ms.model_sha256).slice(0, 20)}…`
                                    : 'N/A'}
                                </code>{' '}
                                · conf={String(ms.confidence_threshold ?? selectedJob.confidence)} ·
                                iou={String(ms.iou_threshold ?? 'default')} · imgsz=
                                {String(ms.input_size ?? 640)}
                              </small>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>

                  <div className="f02-grid-2">
                    <div className="f02-card">
                      <h4>Managed Evidence Assets ({f02Data.evidence_assets.length})</h4>
                      {f02Data.evidence_assets.length === 0 ? (
                        <p className="form-hint">No managed evidence assets registered yet.</p>
                      ) : (
                        <div className="f02-evidence-list">
                          {f02Data.evidence_assets.map((asset) => (
                            <div key={asset.id} className="f02-evidence-item">
                              <div>
                                <b>{asset.display_name}</b>{' '}
                                <StatusBadge tone={asset.is_original ? 'blue' : 'neutral'}>
                                  {asset.is_original ? 'ORIGINAL' : asset.asset_type}
                                </StatusBadge>
                                <br />
                                <small className="cell-sub">
                                  <code>{asset.logical_uri}</code>
                                </small>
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

                    <div className="f02-card">
                      <h4>
                        Session-Scoped Tracks ({f02Data.tracks_total}) &amp; Candidate Events (
                        {f02Data.events_total})
                      </h4>
                      {f02Data.tracks.length > 0 && (
                        <div className="f02-tracks-strip">
                          {f02Data.tracks.slice(0, 24).map((tr) => (
                            <span key={tr.id} className="sc-chip" title={tr.scope_notice}>
                              #{tr.tracker_track_id} {tr.class_name} ({tr.observation_count}f)
                            </span>
                          ))}
                        </div>
                      )}
                      {f02Data.events.length === 0 ? (
                        <p className="form-hint">No multi-frame candidate events proposed for this job.</p>
                      ) : (
                        <div className="f02-review-list">
                          {f02Data.events.map((ev) => (
                            <div
                              key={String(ev.id)}
                              className="f02-review-entry"
                              style={{ cursor: 'pointer' }}
                              onClick={() => {
                                if (typeof ev.start_timestamp_s === 'number') {
                                  jumpToTimestampInPlayer(ev.start_timestamp_s);
                                }
                              }}
                            >
                              <div className="f02-review-entry-head">
                                <b>{ev.title}</b>
                                <StatusBadge
                                  tone={
                                    ev.provenance_status === 'HUMAN_VERIFIED' ? 'good' : 'warn'
                                  }
                                >
                                  {ev.provenance_status || 'MODEL_PROPOSED'}
                                </StatusBadge>
                              </div>
                              <small className="cell-sub">
                                Lifecycle: <b>{ev.lifecycle_state || ev.status}</b> · Review:{' '}
                                <b>{ev.effective_review_status || 'UNREVIEWED'}</b> ·{' '}
                                {ev.detections_count ?? 0} linked detections
                              </small>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>

                  <div className="f02-card">
                    <h4>Append-Only Review History ({f02Data.reviews.length})</h4>
                    {f02Data.reviews.length === 0 ? (
                      <p className="form-hint">
                        No human review entries appended for this job yet.
                      </p>
                    ) : (
                      <div className="f02-review-list">
                        {f02Data.reviews.map((rev) => (
                          <div key={rev.id} className="f02-review-entry">
                            <div className="f02-review-entry-head">
                              <StatusBadge tone="blue">
                                {rev.target_type} · {rev.action}
                              </StatusBadge>
                              <small>
                                {rev.reviewer_name || rev.reviewer_email || 'Operator'} ·{' '}
                                {rev.created_at ? new Date(rev.created_at).toLocaleString() : ''}
                              </small>
                            </div>
                            {rev.notes && <p>{rev.notes}</p>}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* TAB 4: COMPLETED HISTORY */}
          {activeResultsTab === 'history' && (
            <div className="va-tab-body">
              <div className="va-history-toolbar">
                <span>
                  All persistent analysis records ({historyJobs.length}), including historical single-video jobs and cleared queue runs.
                </span>
                {historyJobs.length > 0 && (
                  <button
                    type="button"
                    className="button button-secondary va-btn-xs"
                    disabled={hasActiveQueueWork || queueActionBusy}
                    onClick={() => {
                      const run = async () => {
                        const ok = await confirm({
                          title: 'Clear all analysis history?',
                          message: 'Permanently delete all completed analysis history records from VIMAS?',
                          consequences: 'Saved analysis job records and generated outputs will be removed. Original dataset clip files will remain untouched.',
                          confirmLabel: 'Clear All History',
                          cancelLabel: 'Keep History',
                          tone: 'danger',
                        });
                        if (!ok) return;
                        void runQueueAction(
                          () => api.deleteAllAnalyses(),
                          'Cleared analysis history (original dataset files preserved untouched).',
                        );
                      };
                      void run();
                    }}
                  >
                    <Trash2 size={13} />
                    Clear all history
                  </button>
                )}
              </div>

              <div className="va-detections-table-scroll">
                <table className="va-table">
                  <thead>
                    <tr>
                      <th>Video</th>
                      <th>Model</th>
                      <th>Sampling</th>
                      <th>Status</th>
                      <th>Review</th>
                      <th>Created</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {historyJobs.map((h) => {
                      const hid = String(h.id);
                      const st = canonicalStatus(h);
                      return (
                        <tr
                          key={hid}
                          className={hid === selectedJobId ? 'is-selected-row' : ''}
                          onClick={() => openJobInPlayer(hid)}
                        >
                          <td>{h.source_filename || hid}</td>
                          <td>{h.model_name || 'YOLO'}</td>
                          <td>{formatSamplingLabel(h.sampling_fps)}</td>
                          <td>
                            <StatusBadge tone={statusBadgeTone(st)}>{st}</StatusBadge>
                          </td>
                          <td>
                            {h.human_review?.video_classification ? (
                              <StatusBadge tone="good">
                                {h.human_review.video_classification}
                              </StatusBadge>
                            ) : (
                              <span className="form-hint">Unreviewed</span>
                            )}
                          </td>
                          <td>
                            {h.created_at ? new Date(h.created_at).toLocaleString() : '—'}
                          </td>
                          <td onClick={(e) => e.stopPropagation()}>
                            <div className="va-row-actions">
                              <button
                                type="button"
                                className="button button-secondary va-btn-xs"
                                onClick={() => openJobInPlayer(hid)}
                              >
                                Open
                              </button>
                              {TERMINAL_QUEUE_STATUSES.has(st) && (
                                <>
                                  <button
                                    type="button"
                                    className="button button-secondary va-btn-xs"
                                    onClick={() =>
                                      void runQueueAction(
                                        async () => {
                                          await api.reanalyzeAnalysis(
                                            hid,
                                            selectedModelIds.length > 0 ? selectedModelIds : undefined,
                                            samplingFps,
                                          );
                                          setActiveVATab('queue');
                                        },
                                        `Enqueued re-analysis of ${h.source_filename}.`,
                                      )
                                    }
                                  >
                                    <RotateCcw size={12} />
                                    Re-analyse
                                  </button>
                                  <button
                                    type="button"
                                    className="icon-button"
                                    aria-label="Delete history record"
                                    onClick={() =>
                                      void runQueueAction(
                                        () => api.deleteAnalysis(hid),
                                        'Deleted history record.',
                                      )
                                    }
                                  >
                                    <Trash2 size={13} />
                                  </button>
                                </>
                              )}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </section>
        ) : (
          <section className="panel va-results-workspace">
            <EmptyState
              icon={FileSpreadsheet}
              title="No active video selected"
              description="Select a completed or processing job from the Batch Queue tab to inspect its detections and temporal events."
            />
          </section>
        )
      )}

      {/* =====================================================================
          MODAL 1: PHASE 5F 87-VIDEO VALIDATED DATASET CATALOGUE
          ===================================================================== */}
      <Modal
        open={datasetModalOpen}
        onClose={() => {
          if (!importingDataset) setDatasetModalOpen(false);
        }}
        title="Import from validated test dataset (87 videos)"
        description="Controlled read-only import from reports/final_video_compatibility.csv. The 6 rawvideo clips automatically preview from raw/ while running inference on normalized/mjpeg_rawvideo/."
        size="large"
        footer={
          <>
            <span className="form-hint" style={{ marginRight: 'auto' }}>
              {selectedClipIds.length} video(s) selected · Models:{' '}
              <b>{selectedModelsSummaryLabel}</b> · Sampling:{' '}
              <b>{formatSamplingLabel(samplingFps)}</b>
            </span>
            <button
              type="button"
              className="button button-secondary"
              onClick={() => setDatasetModalOpen(false)}
              disabled={importingDataset}
            >
              Cancel
            </button>
            <button
              type="button"
              className="button button-primary"
              disabled={selectedClipIds.length === 0 || importingDataset}
              onClick={() => void handleImportSelectedDatasetVideos()}
            >
              {importingDataset ? (
                <LoaderCircle size={15} className="spin" />
              ) : (
                <Play size={15} />
              )}
              Add {selectedClipIds.length} Video(s) to Queue
            </button>
          </>
        }
      >
        <div className="va-catalogue-modal">
          <div className="va-catalogue-filters">
            <div className="va-search-box">
              <Search size={14} />
              <input
                type="text"
                value={dsSearch}
                onChange={(ev) => setDsSearch(ev.target.value)}
                placeholder="Search filename, source, or codec (e.g. testpos02.818.avi)…"
              />
            </div>

            <select
              value={dsSourceFilter}
              onChange={(ev) => setDsSourceFilter(ev.target.value)}
            >
              <option value="">All dataset sources</option>
              {(catalogue?.dataset_sources || []).map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>

            <select
              value={dsCategoryFilter}
              onChange={(ev) => setDsCategoryFilter(ev.target.value)}
            >
              <option value="">All categories</option>
              <option value="positive_fire">positive_fire</option>
              <option value="positive_smoke">positive_smoke</option>
              <option value="negative">negative</option>
              <option value="hard_negative">hard_negative</option>
            </select>

            <label className="va-checkbox-inline">
              <input
                type="checkbox"
                checked={dsNormalizedOnly}
                onChange={(ev) => setDsNormalizedOnly(ev.target.checked)}
              />
              <span>6 Normalized MJPEG only</span>
            </label>
          </div>

          <div className="va-catalogue-bulk-bar">
            <span>
              Showing {catalogue?.filtered_count ?? 0} of {catalogue?.total_catalogue_videos ?? 87}{' '}
              validated videos
            </span>
            <div className="va-row-actions">
              <button
                type="button"
                className="button button-secondary va-btn-xs"
                onClick={() => {
                  const visibleIds = (catalogue?.videos || []).map((v) => v.clip_id);
                  setSelectedClipIds((prev) => Array.from(new Set([...prev, ...visibleIds])));
                }}
              >
                Select visible
              </button>
              <button
                type="button"
                className="button button-secondary va-btn-xs"
                onClick={() => setSelectedClipIds([])}
              >
                Clear selection
              </button>
            </div>
          </div>

          {catalogueLoading ? (
            <LoadingIndicator label="Loading 87-video compatibility inventory" />
          ) : (
            <div className="va-catalogue-list">
              <table className="va-table">
                <thead>
                  <tr>
                    <th />
                    <th>Dataset / Filename</th>
                    <th>Category</th>
                    <th>Input &amp; Codec</th>
                    <th>Resolution / FPS</th>
                    <th>Duration</th>
                  </tr>
                </thead>
                <tbody>
                  {(catalogue?.videos || []).map((item: DatasetVideoItem) => {
                    const checked = selectedClipIds.includes(item.clip_id);
                    return (
                      <tr
                        key={item.clip_id}
                        className={checked ? 'is-selected-row' : ''}
                        onClick={() =>
                          setSelectedClipIds((prev) =>
                            checked
                              ? prev.filter((id) => id !== item.clip_id)
                              : [...prev, item.clip_id],
                          )
                        }
                      >
                        <td onClick={(e) => e.stopPropagation()}>
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() =>
                              setSelectedClipIds((prev) =>
                                checked
                                  ? prev.filter((id) => id !== item.clip_id)
                                  : [...prev, item.clip_id],
                              )
                            }
                          />
                        </td>
                        <td>
                          <div className="va-queue-video-cell">
                            <b>{item.filename}</b>
                            <small>{item.source}</small>
                          </div>
                        </td>
                        <td>
                          <StatusBadge tone="neutral">{item.category_hint}</StatusBadge>
                        </td>
                        <td>
                          {item.is_normalized ? (
                            <span className="va-norm-badge">
                              raw ({item.raw_codec}) → normalized_mjpeg
                            </span>
                          ) : (
                            <code>{item.processing_codec}</code>
                          )}
                        </td>
                        <td>
                          {item.width}×{item.height} · {item.fps.toFixed(2)} fps
                        </td>
                        <td>
                          {item.duration_seconds.toFixed(2)}s ({item.frame_count}f)
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </Modal>

      {/* =====================================================================
          MODAL 2: JSON INSPECTOR
          ===================================================================== */}
      {jsonModalOpen &&
        selectedJob &&
        createPortal(
          <div
            className="analysis-modal-backdrop"
            role="presentation"
            onClick={() => setJsonModalOpen(false)}
          >
            <section
              className="analysis-modal-card analysis-json-modal-card"
              role="dialog"
              aria-modal="true"
              onClick={(ev) => ev.stopPropagation()}
            >
              <div className="analysis-modal-header">
                <div>
                  <span>VIMAS · STRUCTURED JOB DATA</span>
                  <h3>{selectedJob.source_filename}</h3>
                </div>
                <button
                  type="button"
                  className="icon-button"
                  onClick={() => setJsonModalOpen(false)}
                >
                  <X size={18} />
                </button>
              </div>
              <div className="analysis-json-modal-body">
                <pre>
                  {JSON.stringify(
                    {
                      job: selectedJob,
                      analysed_frames_count: frameResults.length,
                      sample_frames_preview: frameResults.slice(0, 40),
                    },
                    null,
                    2,
                  )}
                </pre>
              </div>
            </section>
          </div>,
          document.body,
        )}

      {/* =====================================================================
          MODAL 3: EXPANDED VIDEO VIEWER WITH NATIVE ASPECT RATIO & ZOOM CONTROLS
          ===================================================================== */}
      {expandedPane &&
        selectedJob &&
        createPortal(
          <div
            className="analysis-modal-backdrop"
            role="presentation"
            onClick={() => setExpandedPane(null)}
          >
            <section
              className="analysis-modal-card analysis-media-modal-card"
              role="dialog"
              aria-modal="true"
              onClick={(ev) => ev.stopPropagation()}
            >
              <div className="analysis-modal-header">
                <div>
                  <span>
                    {expandedPane === 'original'
                      ? 'LEFT · ORIGINAL SOURCE VIDEO'
                      : expandedPane === 'analyzed'
                        ? 'RIGHT · AI ANALYZED VIDEO'
                        : 'DUAL SYNCHRONIZED INSPECTION'}
                  </span>
                  <h3>
                    {selectedJob.source_filename} —{' '}
                    {describeAspectRatio(assessedDims.width, assessedDims.height)}
                  </h3>
                </div>

                <div className="va-zoom-controls">
                  <button
                    type="button"
                    className={`button va-btn-xs ${
                      expandedPane === 'original' ? 'button-primary' : 'button-secondary'
                    }`}
                    onClick={() => setExpandedPane('original')}
                  >
                    Original
                  </button>
                  <button
                    type="button"
                    className={`button va-btn-xs ${
                      expandedPane === 'analyzed' ? 'button-primary' : 'button-secondary'
                    }`}
                    onClick={() => setExpandedPane('analyzed')}
                  >
                    AI Analyzed
                  </button>
                  <button
                    type="button"
                    className={`button va-btn-xs ${
                      expandedPane === 'dual' ? 'button-primary' : 'button-secondary'
                    }`}
                    onClick={() => setExpandedPane('dual')}
                  >
                    Dual View
                  </button>

                  <span className="va-divider-dot">|</span>

                  <button
                    type="button"
                    className={`button va-btn-xs ${
                      modalZoomMode === 'fit' && Math.abs(modalZoomFactor - 1.0) < 0.01
                        ? 'button-primary'
                        : 'button-secondary'
                    }`}
                    onClick={() => {
                      setModalZoomMode('fit');
                      setModalZoomFactor(1.0);
                    }}
                  >
                    Fit
                  </button>
                  <button
                    type="button"
                    className={`button va-btn-xs ${
                      modalZoomMode === 'native' && Math.abs(modalZoomFactor - 1.0) < 0.01
                        ? 'button-primary'
                        : 'button-secondary'
                    }`}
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
                    onClick={() => adjustModalZoom(-0.25)}
                    disabled={modalZoomFactor <= 0.25}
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
                    onChange={(ev) => setModalZoomFactor(Number(ev.target.value))}
                    aria-label="Expanded video zoom"
                  />
                  <span className="va-zoom-readout">{Math.round(modalZoomFactor * 100)}%</span>
                  <button
                    type="button"
                    className="button button-secondary va-btn-xs"
                    onClick={() => adjustModalZoom(0.25)}
                    disabled={modalZoomFactor >= 3.0}
                  >
                    <ZoomIn size={13} />
                  </button>

                  <button
                    type="button"
                    className={`button va-btn-xs ${
                      contextOverlayEnabled ? 'button-primary' : 'button-secondary'
                    }`}
                    onClick={toggleContextOverlay}
                    aria-pressed={contextOverlayEnabled}
                    title="Toggle live contextual video information overlay"
                  >
                    <MessageSquareText size={13} />
                    {contextOverlayEnabled ? 'Context: On' : 'Context: Off'}
                  </button>
                  <button
                    type="button"
                    className="button button-secondary va-btn-xs"
                    onClick={toggleModalTrueFullscreen}
                    title="Open true OS fullscreen while keeping the contextual overlay active"
                  >
                    <Maximize2 size={13} /> Fullscreen
                  </button>
                  <button
                    type="button"
                    className="icon-button"
                    onClick={() => setExpandedPane(null)}
                    aria-label="Close expanded viewer"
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
                  {expandedPane === 'dual' ? (
                    <div className="va-modal-dual-canvas">
                      <video
                        src={api.analysisSourceVideoUrl(selectedJob.id)}
                        controls
                        playsInline
                        onTimeUpdate={(ev) => setModalCurrentTime(ev.currentTarget.currentTime)}
                        style={{
                          width: `${modalMediaSize.width}px`,
                          height: `${modalMediaSize.height}px`,
                        }}
                        className="va-sized-media"
                      />
                      {selectedJob.annotated_video_available ? (
                        <video
                          src={api.analysisAnnotatedVideoUrl(selectedJob.id)}
                          controls
                          playsInline
                          onTimeUpdate={(ev) => setModalCurrentTime(ev.currentTarget.currentTime)}
                          style={{
                            width: `${modalMediaSize.width}px`,
                            height: `${modalMediaSize.height}px`,
                          }}
                          className="va-sized-media"
                        />
                      ) : (
                        <img
                          src={api.analysisPreviewUrl(selectedJob.id, previewNonce)}
                          alt="Expanded live AI detection stream"
                          style={{
                            width: `${modalMediaSize.width}px`,
                            height: `${modalMediaSize.height}px`,
                          }}
                          className="va-sized-media"
                        />
                      )}
                    </div>
                  ) : expandedPane === 'original' ? (
                    <div className="va-video-scroll-canvas">
                      <video
                        src={api.analysisSourceVideoUrl(selectedJob.id)}
                        controls
                        playsInline
                        onTimeUpdate={(ev) => setModalCurrentTime(ev.currentTarget.currentTime)}
                        style={{
                          width: `${modalMediaSize.width}px`,
                          height: `${modalMediaSize.height}px`,
                        }}
                        className="va-sized-media"
                      />
                    </div>
                  ) : selectedJob.annotated_video_available ? (
                    <div className="va-video-scroll-canvas">
                      <video
                        src={api.analysisAnnotatedVideoUrl(selectedJob.id)}
                        controls
                        playsInline
                        onTimeUpdate={(ev) => setModalCurrentTime(ev.currentTarget.currentTime)}
                        style={{
                          width: `${modalMediaSize.width}px`,
                          height: `${modalMediaSize.height}px`,
                        }}
                        className="va-sized-media"
                      />
                    </div>
                  ) : (
                    <div className="va-video-scroll-canvas">
                      <img
                        src={api.analysisPreviewUrl(selectedJob.id, previewNonce)}
                        alt="Expanded live AI detection stream"
                        style={{
                          width: `${modalMediaSize.width}px`,
                          height: `${modalMediaSize.height}px`,
                        }}
                        className="va-sized-media"
                      />
                    </div>
                  )}
                </div>

                {selectedTerminal && (
                  <ContextualVideoOverlay
                    enabled={contextOverlayEnabled}
                    feed={contextFeed}
                    loading={contextFeedLoading}
                    currentTime={modalCurrentTime}
                    videoWidth={expandedPane === 'dual' ? modalMediaSize.width * 2 : assessedDims.width}
                    videoHeight={expandedPane === 'dual' ? modalMediaSize.height : assessedDims.height}
                    stageWidth={modalStageSize.width}
                    stageHeight={modalStageSize.height}
                    renderedVideoWidth={
                      expandedPane === 'dual' ? modalMediaSize.width * 2 + 12 : modalMediaSize.width
                    }
                    bottomClearancePx={62}
                    compact={false}
                  />
                )}
              </div>
            </section>
          </div>,
          document.body,
        )}

      <div className="analysis-footer-note">
        <ShieldCheck size={14} />
        <span>
          Original video files and Phase 5F dataset recordings are preserved untouched. Audio is retained on the Original Video stream while AI Analyzed Video renders spatially tracked bounding boxes across playback frames without fabricating unsampled records in stored JSON exports.
        </span>
      </div>
    </div>
  );
}
