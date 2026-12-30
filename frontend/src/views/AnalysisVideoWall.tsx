import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type DragEvent,
  type MouseEvent as ReactMouseEvent,
} from 'react';

import {
  BookmarkPlus,
  Calendar,
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Crosshair,
  Eye,
  Film,
  Filter,
  FolderOpen,
  GripVertical,
  Layers,
  LayoutGrid,
  Maximize2,
  MessageSquareText,
  Minimize2,
  PanelLeftClose,
  PanelLeftOpen,
  Pause,
  Pencil,
  Play,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  Sparkles,
  Trash2,
  Volume2,
  VolumeX,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';

import {
  api,
  ApiError,
  type Analysis,
  type AnalysisWallDatePreset,
  type AnalysisWallTimelineMarker,
  type AnalysisWallVideoItem,
  type ContextualFeedResponse,
  type SiteRecord,
} from '../services/api';
import { ContextualVideoOverlay } from '../components/ContextualVideoOverlay';
import {
  loadContextualOverlayEnabled,
  persistContextualOverlayEnabled,
} from '../services/contextualOverlay';
import {
  DEFAULT_MAX_CONCURRENT_PLAYING,
  MAX_ANALYSIS_WALL_TILES,
  assignJobToSlot,
  createAnalysisWallLayout,
  deleteAnalysisWallSet,
  enforcePlaybackConcurrency,
  loadSavedAnalysisWallSets,
  populateWallFromJobs,
  resolveEffectiveTileMode,
  saveAnalysisWallSet,
  setGlobalVideoMode,
  swapWallSlots,
  toggleTileModeOverride,
  type AnalysisWallHandoff,
  type AnalysisWallPreset,
  type AnalysisWallState,
  type AnalysisWallTile,
  type SavedAnalysisWallSet,
  type VideoDisplayMode,
} from '../services/analysisWallLayout';
import {
  deterministicVideoBackdrop,
  formatDistinctVideoCode,
  readAnalysisJobDrag,
  readAnalysisSlotDrag,
  writeAnalysisJobDrag,
  writeAnalysisSlotDrag,
} from '../services/wallDragDrop';
import {
  aspectRatioChangedSignificantly,
  computeFullscreenCoverageLayout,
  computeFullscreenUncroppedLayout,
  computeSeamlessWallRows,
  flattenSeamlessRowsToRects,
  resolveSafeAspectRatio,
  type FullscreenMosaicTile,
  type SeamlessFlatRect,
} from '../services/seamlessWallLayout';
import {
  EmptyState,
  LoadingIndicator,
  Notice,
  StatusBadge,
} from '../components/ui';
import { notify } from '../components/notifications';

const CLASS_CHIPS = ['fire', 'smoke', 'person', 'car', 'truck', 'bus', 'motorcycle'] as const;
const SPEED_OPTIONS = [0.5, 1, 1.5, 2] as const;

function formatMmSs(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return '00:00';
  const total = Math.max(0, Math.floor(seconds));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

function markerColorClass(category: string): string {
  switch (category) {
    case 'fire':
      return 'is-fire';
    case 'smoke':
      return 'is-smoke';
    case 'plate':
      return 'is-plate';
    case 'vehicle':
      return 'is-vehicle';
    case 'person':
      return 'is-person';
    case 'match':
      return 'is-match';
    default:
      return 'is-general';
  }
}

export interface AnalysisVideoWallProps {
  userId: string;
  canManageReview: boolean;
  onOpenJobInDualPlayer: (jobId: string, seekSeconds?: number) => void;
  pendingHandoff?: AnalysisWallHandoff | null;
  onConsumedHandoff?: () => void;
  wallFullscreen?: boolean;
  onToggleWallFullscreen?: () => void;
}

/* -------------------------------------------------------------------------- */
/* Slot-Locked Video Wall Tile Component                                      */
/* -------------------------------------------------------------------------- */

interface TileCommand {
  seq: number;
  action: 'play' | 'pause' | 'seek_zero' | 'seek_match' | 'seek_exact';
  seekSeconds?: number;
}

function AnalysisWallTileCard({
  tile,
  item,
  allItems,
  editMode,
  selected,
  placedRect,
  fullscreenTile,
  fullscreenFitMode = 'fit',
  detectedAspectRatio,
  globalMode,
  playbackRate,
  muted,
  audioSolo,
  isPlaying,
  command,
  initialSeekSeconds,
  onSelectSlot,
  onDimensionsDetected,
  onTimeTrack,
  onRegisterPlayState,
  onToggleTileMode,
  onToggleAudioSolo,
  onAssignJob,
  onClearSlot,
  onExpand,
  onFilterSameDay,
  onFilterSameWeek,
  isExternalDragging,
  draggingJobId,
  draggingFromSlotIndex,
  onDragStartSlot,
  onDragEndSlot,
  onDropOnSlot,
  onDropVideoJob,
}: {
  tile: AnalysisWallTile;
  item: AnalysisWallVideoItem | null;
  allItems: AnalysisWallVideoItem[];
  editMode: boolean;
  selected: boolean;
  placedRect?: SeamlessFlatRect | null;
  fullscreenTile?: FullscreenMosaicTile | null;
  fullscreenFitMode?: 'fit' | 'fill';
  detectedAspectRatio?: number;
  globalMode: VideoDisplayMode;
  playbackRate: number;
  muted: boolean;
  audioSolo: boolean;
  isPlaying: boolean;
  command: TileCommand | null;
  initialSeekSeconds?: number;
  onSelectSlot: (slotId: string) => void;
  onDimensionsDetected: (jobId: string, width: number, height: number) => void;
  onTimeTrack: (jobId: string, seconds: number) => void;
  onRegisterPlayState: (slotId: string, playing: boolean) => void;
  onToggleTileMode: (slotId: string) => void;
  onToggleAudioSolo: (slotId: string) => void;
  onAssignJob: (slotId: string, jobId: string | null) => void;
  onClearSlot: (slotId: string) => void;
  onExpand: (slotId: string, currentTime: number) => void;
  onFilterSameDay: (jobId: string) => void;
  onFilterSameWeek: (jobId: string) => void;
  isExternalDragging: boolean;
  draggingJobId: string | null;
  draggingFromSlotIndex: number | null;
  onDragStartSlot: (slotIndexZeroBased: number) => void;
  onDragEndSlot: () => void;
  onDropOnSlot: (slotIndexZeroBased: number) => void;
  onDropVideoJob: (slotId: string, jobId: string) => void;
}) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [currentTime, setCurrentTime] = useState(0);
  const currentTimeRef = useRef(0);
  const [duration, setDuration] = useState(item?.video_duration_s || 0);
  const [dragOver, setDragOver] = useState(false);

  // Tracks exact timestamp + play/pause + speed across Original <-> Analyzed swaps
  const prevJobIdRef = useRef<string | null>(null);
  const prevModeRef = useRef<VideoDisplayMode | null>(null);
  const pendingSyncRef = useRef<{ time: number; wasPlaying: boolean; rate: number } | null>(null);

  const resolvedMode = useMemo(
    () =>
      resolveEffectiveTileMode(
        globalMode,
        tile.modeOverride,
        Boolean(item?.annotated_video_available),
      ),
    [globalMode, tile.modeOverride, item?.annotated_video_available],
  );

  const videoSrc = useMemo(() => {
    if (!item) return '';
    return resolvedMode.mode === 'analyzed'
      ? api.analysisAnnotatedVideoUrl(item.id)
      : api.analysisSourceVideoUrl(item.id);
  }, [item, resolvedMode.mode]);

  // Capture exact playback state BEFORE source switches on the SAME job (slot-locked sync!)
  useEffect(() => {
    const el = videoRef.current;
    if (!item) {
      prevJobIdRef.current = null;
      prevModeRef.current = null;
      pendingSyncRef.current = null;
      currentTimeRef.current = 0;
      setCurrentTime(0);
      setDuration(0);
      return;
    }

    if (prevJobIdRef.current === item.id && prevModeRef.current && prevModeRef.current !== resolvedMode.mode) {
      if (el) {
        pendingSyncRef.current = {
          time: Number.isFinite(el.currentTime) ? el.currentTime : currentTimeRef.current,
          wasPlaying: !el.paused,
          rate: el.playbackRate || playbackRate,
        };
      }
    } else if (prevJobIdRef.current !== item.id) {
      const targetStart =
        initialSeekSeconds !== undefined
          ? initialSeekSeconds
          : item.first_activity_s > 0
            ? item.first_activity_s
            : 0;
      pendingSyncRef.current =
        targetStart > 0 ? { time: targetStart, wasPlaying: false, rate: playbackRate } : null;
      currentTimeRef.current = targetStart;
      setCurrentTime(targetStart);
      setDuration(item.video_duration_s || 0);
    }

    prevJobIdRef.current = item.id;
    prevModeRef.current = resolvedMode.mode;
  }, [item, resolvedMode.mode, initialSeekSeconds, playbackRate]);

  // Sync playback rate & mute cleanly
  useEffect(() => {
    const el = videoRef.current;
    if (!el) return;
    el.playbackRate = playbackRate;
  }, [playbackRate, videoSrc]);

  useEffect(() => {
    const el = videoRef.current;
    if (!el) return;
    el.muted = audioSolo ? false : muted;
  }, [muted, audioSolo, videoSrc]);

  // Execute master or concurrency commands
  const lastCmdSeqRef = useRef<number>(0);
  useEffect(() => {
    if (!command || command.seq === lastCmdSeqRef.current) return;
    lastCmdSeqRef.current = command.seq;
    const el = videoRef.current;
    if (!el || !item) return;

    if (command.action === 'play') {
      el.playbackRate = playbackRate;
      void el.play().catch(() => {
        onRegisterPlayState(tile.slotId, false);
      });
    } else if (command.action === 'pause') {
      el.pause();
    } else if (command.action === 'seek_zero') {
      el.currentTime = 0;
      setCurrentTime(0);
    } else if (command.action === 'seek_match') {
      const t = item.first_activity_s || 0;
      el.currentTime = Math.min(t, el.duration || t);
      setCurrentTime(t);
    } else if (command.action === 'seek_exact' && typeof command.seekSeconds === 'number') {
      el.currentTime = Math.min(command.seekSeconds, el.duration || command.seekSeconds);
      setCurrentTime(command.seekSeconds);
    }
  }, [command, item, playbackRate, onRegisterPlayState, tile.slotId]);

  const handleLoadedMetadata = () => {
    const el = videoRef.current;
    if (!el) return;
    if (item && el.videoWidth > 0 && el.videoHeight > 0) {
      onDimensionsDetected(item.id, el.videoWidth, el.videoHeight);
    }
    if (Number.isFinite(el.duration) && el.duration > 0) {
      setDuration(el.duration);
    }
    el.playbackRate = playbackRate;
    const sync = pendingSyncRef.current;
    if (sync) {
      pendingSyncRef.current = null;
      const clamped = Number.isFinite(el.duration) && el.duration > 0
        ? Math.max(0, Math.min(sync.time, el.duration - 0.05))
        : Math.max(0, sync.time);
      el.currentTime = clamped;
      currentTimeRef.current = clamped;
      setCurrentTime(clamped);
      el.playbackRate = sync.rate;
      if (sync.wasPlaying) {
        void el.play().catch(() => {
          onRegisterPlayState(tile.slotId, false);
        });
      }
    }
  };

  const togglePlay = () => {
    const el = videoRef.current;
    if (!el) return;
    if (el.paused) {
      void el.play().catch(() => {
        onRegisterPlayState(tile.slotId, false);
      });
    } else {
      el.pause();
    }
  };

  const seekTo = (sec: number) => {
    const el = videoRef.current;
    if (!el) return;
    const target = Math.max(0, Math.min(sec, duration || el.duration || sec));
    el.currentTime = target;
    setCurrentTime(target);
  };

  const handleTimelineClick = (e: ReactMouseEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    if (rect.width <= 0 || duration <= 0) return;
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    seekTo(ratio * duration);
  };

  const dragDepthRef = useRef(0);

  const onDragEnterTile = (e: DragEvent<HTMLElement>) => {
    e.preventDefault();
    dragDepthRef.current += 1;
    setDragOver(true);
  };

  const onDragOver = (e: DragEvent<HTMLElement>) => {
    e.preventDefault();
    e.dataTransfer.dropEffect = isExternalDragging ? 'copy' : 'move';
    if (!dragOver) setDragOver(true);
  };

  const onDragLeaveTile = () => {
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
    if (dragDepthRef.current === 0) {
      setDragOver(false);
    }
  };

  const onDropTile = (e: DragEvent<HTMLElement>) => {
    e.preventDefault();
    dragDepthRef.current = 0;
    setDragOver(false);
    const droppedJobId = readAnalysisJobDrag(e.dataTransfer, draggingJobId);
    if (droppedJobId) {
      onDropVideoJob(tile.slotId, droppedJobId);
      return;
    }
    const sourceSlot = readAnalysisSlotDrag(e.dataTransfer, draggingFromSlotIndex);
    if (sourceSlot !== null && sourceSlot !== tile.slotIndex - 1) {
      onDropOnSlot(tile.slotIndex - 1);
    }
  };

  const tileAspect =
    detectedAspectRatio ??
    placedRect?.aspectRatio ??
    resolveSafeAspectRatio(item?.resolution_width, item?.resolution_height);

  // FRAMELESS VIEW MODE (DEFAULT) & 100%-COVERAGE FULL-SCREEN MOSAIC MODE
  // Both share the exact same DOM node so toggling Full-Screen (F) NEVER unmounts or reloads videos!
  if (!editMode) {
    if (!item) return null;
    const isFs = Boolean(fullscreenTile);
    return (
      <div
        className={`swall-tile aw-tile-frameless swall-abs-tile ${isFs ? 'swall-fs-tile' : ''} ${isExternalDragging ? 'is-drop-ready' : ''} ${dragOver ? 'is-drag-over' : ''}`}
        style={
          fullscreenTile
            ? {
                left: `${fullscreenTile.leftPct}%`,
                top: `${fullscreenTile.topPct}%`,
                width: `${fullscreenTile.widthPct}%`,
                height: `${fullscreenTile.heightPct}%`,
              }
            : placedRect
              ? {
                  left: `${placedRect.leftPx}px`,
                  top: `${placedRect.topPx}px`,
                  width: `${placedRect.widthPx}px`,
                  height: `${placedRect.heightPx}px`,
                }
              : { aspectRatio: String(tileAspect) }
        }
        role="button"
        tabIndex={0}
        aria-label={`Expand ${item.source_filename}`}
        onClick={() => onExpand(tile.slotId, currentTimeRef.current)}
        onDragEnter={onDragEnterTile}
        onDragOver={onDragOver}
        onDragLeave={onDragLeaveTile}
        onDrop={onDropTile}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            onExpand(tile.slotId, currentTimeRef.current);
          }
        }}
      >
        <video
          ref={videoRef}
          key={`${item.id}:${resolvedMode.mode}`}
          className={
            isFs
              ? `swall-fs-media ${fullscreenFitMode === 'fill' ? 'is-cover' : 'is-contain'}`
              : 'swall-media'
          }
          src={videoSrc}
          playsInline
          preload="metadata"
          muted={audioSolo ? false : muted}
          onLoadedMetadata={handleLoadedMetadata}
          onTimeUpdate={() => {
            if (videoRef.current) {
              const t = videoRef.current.currentTime;
              currentTimeRef.current = t;
              setCurrentTime(t);
              onTimeTrack(item.id, t);
            }
          }}
          onPlay={() => onRegisterPlayState(tile.slotId, true)}
          onPause={() => onRegisterPlayState(tile.slotId, false)}
          onEnded={() => onRegisterPlayState(tile.slotId, false)}
        />
        {isExternalDragging ? (
          <div className={`wall-drop-overlay ${dragOver ? 'is-active' : ''}`} aria-hidden="true">
            <span className="wall-drop-pill">
              <Film size={14} />
              {dragOver ? `Drop to replace Box ${tile.slotIndex}` : `Box ${tile.slotIndex}`}
            </span>
          </div>
        ) : null}
      </div>
    );
  }

  // EDIT MODE: visible frames, selection outline, drag handles, and slot controls
  return (
    <article
      className={`panel aw-tile is-edit-mode ${selected ? 'is-selected' : ''} ${isExternalDragging ? 'is-drop-ready' : ''} ${dragOver ? 'is-drag-over' : ''} ${isPlaying ? 'is-playing' : ''}`}
      draggable
      onClick={() => onSelectSlot(tile.slotId)}
      onDragStart={(e) => {
        writeAnalysisSlotDrag(e.dataTransfer, tile.slotIndex - 1);
        onDragStartSlot(tile.slotIndex - 1);
      }}
      onDragEnd={onDragEndSlot}
      onDragEnter={onDragEnterTile}
      onDragOver={onDragOver}
      onDragLeave={onDragLeaveTile}
      onDrop={onDropTile}
    >
      {dragOver ? (
        <div className="wall-drop-overlay is-active" aria-hidden="true">
          <span className="wall-drop-pill">
            <Film size={14} />
            {isExternalDragging
              ? item
                ? `Drop to replace Box ${tile.slotIndex}`
                : `Drop into Box ${tile.slotIndex}`
              : `Swap with Box ${tile.slotIndex}`}
          </span>
        </div>
      ) : null}
      {/* Tile Header */}
      <header className="aw-tile-header">
        <div className="aw-tile-title-group">
          <span className="aw-drag-handle" title="Drag to swap video box position">
            <GripVertical size={13} />
          </span>
          <span className="aw-box-badge">Box {tile.slotIndex}</span>
          {item ? (
            <strong className="aw-tile-filename" title={item.source_filename}>
              {item.source_filename}
            </strong>
          ) : (
            <span className="aw-tile-empty-label">Empty slot</span>
          )}
        </div>

        <div className="aw-tile-header-actions">
          {item ? (
            <>
              <StatusBadge
                tone={
                  resolvedMode.fallbackApplied
                    ? 'warn'
                    : resolvedMode.mode === 'analyzed'
                      ? 'blue'
                      : 'neutral'
                }
              >
                {resolvedMode.fallbackApplied
                  ? 'Original Only'
                  : resolvedMode.mode === 'analyzed'
                    ? 'Analyzed'
                    : 'Original'}
              </StatusBadge>
              <button
                type="button"
                className="icon-button"
                title="Toggle this box between Analyzed & Original video"
                onClick={() => onToggleTileMode(tile.slotId)}
                disabled={!item.annotated_video_available}
              >
                <Layers size={14} />
              </button>
              <button
                type="button"
                className="icon-button"
                title="Expand video over other boxes"
                onClick={() => onExpand(tile.slotId, currentTime)}
              >
                <Maximize2 size={14} />
              </button>
              <button
                type="button"
                className="icon-button"
                title="Clear box"
                onClick={() => onClearSlot(tile.slotId)}
              >
                <X size={14} />
              </button>
            </>
          ) : null}
        </div>
      </header>

      {/* Tile Video Stage (Non-Cropping fit-to-frame) */}
      {item ? (
        <>
          <div
            className="aw-video-stage aw-video-stage-adaptive"
            style={{ aspectRatio: String(tileAspect) }}
            onClick={(e) => {
              e.stopPropagation();
              onExpand(tile.slotId, currentTimeRef.current);
            }}
            title="Click to expand over the wall"
          >
            <video
              ref={videoRef}
              key={`${item.id}:${resolvedMode.mode}`}
              className="aw-video-el"
              src={videoSrc}
              playsInline
              preload="metadata"
              muted={audioSolo ? false : muted}
              onLoadedMetadata={handleLoadedMetadata}
              onTimeUpdate={() => {
                if (videoRef.current) {
                  const t = videoRef.current.currentTime;
                  currentTimeRef.current = t;
                  setCurrentTime(t);
                  onTimeTrack(item.id, t);
                }
              }}
              onPlay={() => onRegisterPlayState(tile.slotId, true)}
              onPause={() => onRegisterPlayState(tile.slotId, false)}
              onEnded={() => onRegisterPlayState(tile.slotId, false)}
            />
            <span className="aw-stage-expand-hint">
              <Maximize2 size={13} /> Click to expand
            </span>
          </div>

          {/* Mini Detection & Match Activity Strip */}
          <div
            className="aw-mini-timeline"
            role="slider"
            aria-label={`Timeline for Box ${tile.slotIndex}`}
            aria-valuemin={0}
            aria-valuemax={Math.round(duration || 0)}
            aria-valuenow={Math.round(currentTime)}
            onClick={handleTimelineClick}
            title="Click to seek; colored ticks mark detections, plates, and search matches"
          >
            <div
              className="aw-mini-progress"
              style={{
                width: duration > 0 ? `${Math.min(100, (currentTime / duration) * 100)}%` : '0%',
              }}
            />
            {duration > 0 &&
              item.timeline_markers.map((mk, idx) => {
                const leftPct = Math.min(99, (mk.start_s / duration) * 100);
                const widthPct = Math.max(
                  1.5,
                  Math.min(100 - leftPct, ((mk.end_s - mk.start_s) / duration) * 100),
                );
                return (
                  <button
                    key={`${mk.start_s}-${idx}`}
                    type="button"
                    className={`aw-timeline-marker ${markerColorClass(mk.category)}`}
                    style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
                    title={mk.label}
                    onClick={(ev) => {
                      ev.stopPropagation();
                      seekTo(mk.start_s);
                    }}
                  />
                );
              })}
          </div>

          {/* Match Reasons & Metadata Chips */}
          {(item.matched_reasons.length > 0 || item.vehicle_plates.length > 0) ? (
            <div className="aw-tile-chips">
              {item.matched_reasons.slice(0, 3).map((reason, i) => (
                <span key={i} className="aw-match-chip">
                  {reason}
                </span>
              ))}
              {item.vehicle_plates.slice(0, 2).map((pl) => (
                <code key={pl} className="aw-plate-mini">
                  {pl}
                </code>
              ))}
            </div>
          ) : null}

          {/* Tile Footer Controls */}
          <footer className="aw-tile-footer">
            <div className="aw-tile-controls-left">
              <button
                type="button"
                className="icon-button"
                aria-label={isPlaying ? 'Pause' : 'Play'}
                onClick={togglePlay}
              >
                {isPlaying ? <Pause size={14} /> : <Play size={14} />}
              </button>
              <span className="aw-tile-time">
                {formatMmSs(currentTime)} / {formatMmSs(duration)}
              </span>
              <button
                type="button"
                className={`icon-button ${audioSolo ? 'is-active' : ''}`}
                title={audioSolo ? 'Exit audio solo' : 'Solo audio on this box'}
                onClick={() => onToggleAudioSolo(tile.slotId)}
              >
                {audioSolo || !muted ? <Volume2 size={14} /> : <VolumeX size={14} />}
              </button>
            </div>

            <div className="aw-tile-controls-right">
              {item.first_activity_s > 0 ? (
                <button
                  type="button"
                  className="button button-secondary va-btn-xs"
                  title={`Jump to ${formatMmSs(item.first_activity_s)}`}
                  onClick={() => seekTo(item.first_activity_s)}
                >
                  <Crosshair size={11} /> {formatMmSs(item.first_activity_s)}
                </button>
              ) : null}
              <button
                type="button"
                className="button button-secondary va-btn-xs"
                title="Show all videos analyzed on this same day"
                onClick={() => onFilterSameDay(item.id)}
              >
                Same day
              </button>
              <button
                type="button"
                className="button button-secondary va-btn-xs"
                title="Show all videos analyzed in this same week"
                onClick={() => onFilterSameWeek(item.id)}
              >
                Same week
              </button>
            </div>
          </footer>
        </>
      ) : (
        <div className="aw-empty-slot">
          <Film size={24} />
          <span>Assign an analyzed video to Box {tile.slotIndex}</span>
          <select
            aria-label={`Assign video to Box ${tile.slotIndex}`}
            value=""
            onChange={(e) => {
              if (e.target.value) onAssignJob(tile.slotId, e.target.value);
            }}
          >
            <option value="">Choose analyzed video…</option>
            {allItems.map((cand) => (
              <option key={cand.id} value={cand.id}>
                {cand.source_filename}
                {cand.created_at ? ` · ${new Date(cand.created_at).toLocaleDateString()}` : ''}
              </option>
            ))}
          </select>
        </div>
      )}
    </article>
  );
}

/* -------------------------------------------------------------------------- */
/* Full-Viewport Spotlight Overlay Modal                                      */
/* -------------------------------------------------------------------------- */

function SpotlightOverlayModal({
  tile,
  item,
  globalMode,
  initialTime,
  canManageReview,
  hasPrev,
  hasNext,
  onPrev,
  onNext,
  onToggleTileMode,
  onOpenInDualPlayer,
  onReviewSaved,
  onClose,
}: {
  tile: AnalysisWallTile;
  item: AnalysisWallVideoItem;
  globalMode: VideoDisplayMode;
  initialTime: number;
  canManageReview: boolean;
  hasPrev: boolean;
  hasNext: boolean;
  onPrev: () => void;
  onNext: () => void;
  onToggleTileMode: (slotId: string) => void;
  onOpenInDualPlayer: (jobId: string, seekSeconds?: number) => void;
  onReviewSaved: () => void;
  onClose: () => void;
}) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const stageHostRef = useRef<HTMLDivElement | null>(null);
  const [currentTime, setCurrentTime] = useState(initialTime);
  const [duration, setDuration] = useState(item.video_duration_s || 0);
  const [playing, setPlaying] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [stageDims, setStageDims] = useState<{ width: number; height: number }>({ width: 1080, height: 540 });
  const [videoDims, setVideoDims] = useState<{ width: number; height: number }>({
    width: item.resolution_width || 16,
    height: item.resolution_height || 9,
  });
  const [contextEnabled, setContextEnabled] = useState<boolean>(() =>
    loadContextualOverlayEnabled(typeof window !== 'undefined' ? window.localStorage : null, true),
  );
  const [contextFeed, setContextFeed] = useState<ContextualFeedResponse | null>(null);
  const [contextLoading, setContextLoading] = useState<boolean>(false);

  const toggleSpotlightContext = () => {
    setContextEnabled((prev) => {
      const next = !prev;
      persistContextualOverlayEnabled(typeof window !== 'undefined' ? window.localStorage : null, next);
      return next;
    });
  };

  const toggleSpotlightFullscreen = () => {
    const host = stageHostRef.current;
    if (!host || typeof document === 'undefined') return;
    if (document.fullscreenElement === host) {
      void document.exitFullscreen().catch(() => {});
    } else if (typeof host.requestFullscreen === 'function') {
      void host.requestFullscreen().catch(() => {});
    }
  };

  useEffect(() => {
    const el = stageHostRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const sync = () => {
      const r = el.getBoundingClientRect();
      if (r.width > 40 && r.height > 40) {
        setStageDims({ width: r.width, height: r.height });
      }
    };
    sync();
    const ro = new ResizeObserver(sync);
    ro.observe(el);
    return () => ro.disconnect();
  }, [item.id]);

  useEffect(() => {
    if (!contextEnabled) return;
    let cancelled = false;
    setContextLoading(true);
    void api
      .analysisContextualFeed(item.id)
      .then((res) => {
        if (!cancelled) setContextFeed(res);
      })
      .catch(() => {
        if (!cancelled) setContextFeed(null);
      })
      .finally(() => {
        if (!cancelled) setContextLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [item.id, contextEnabled]);
  const dragPanRef = useRef<{ active: boolean; sx: number; sy: number; ox: number; oy: number }>({
    active: false,
    sx: 0,
    sy: 0,
    ox: 0,
    oy: 0,
  });

  // Quick human review state
  const [reviewStatus, setReviewStatus] = useState<'HUMAN_VERIFIED' | 'UNCERTAIN' | 'HUMAN_REVIEWED'>('HUMAN_VERIFIED');
  const [reviewNotes, setReviewNotes] = useState('');
  const [savingReview, setSavingReview] = useState(false);

  const resolvedMode = useMemo(
    () => resolveEffectiveTileMode(globalMode, tile.modeOverride, item.annotated_video_available),
    [globalMode, tile.modeOverride, item.annotated_video_available],
  );

  const videoSrc =
    resolvedMode.mode === 'analyzed'
      ? api.analysisAnnotatedVideoUrl(item.id)
      : api.analysisSourceVideoUrl(item.id);

  const syncRef = useRef<{ time: number; wasPlaying: boolean }>({
    time: initialTime,
    wasPlaying: true,
  });
  const prevKeyRef = useRef<string>(`${item.id}:${resolvedMode.mode}`);

  useEffect(() => {
    const nextKey = `${item.id}:${resolvedMode.mode}`;
    if (prevKeyRef.current !== nextKey) {
      const sameJob = prevKeyRef.current.startsWith(`${item.id}:`);
      const el = videoRef.current;
      syncRef.current = sameJob && el
        ? { time: el.currentTime, wasPlaying: !el.paused }
        : { time: item.first_activity_s || 0, wasPlaying: true };
      prevKeyRef.current = nextKey;
      setZoom(1);
      setPan({ x: 0, y: 0 });
    }
  }, [item.id, item.first_activity_s, resolvedMode.mode]);

  // Keyboard navigation inside Spotlight Overlay
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement || e.target instanceof HTMLSelectElement) {
        return;
      }
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      } else if (e.key === 'ArrowLeft' && hasPrev) {
        e.preventDefault();
        onPrev();
      } else if (e.key === 'ArrowRight' && hasNext) {
        e.preventDefault();
        onNext();
      } else if (e.key === ' ') {
        e.preventDefault();
        const el = videoRef.current;
        if (el) {
          if (el.paused) void el.play().catch(() => {});
          else el.pause();
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [onClose, onPrev, onNext, hasPrev, hasNext]);

  const handleLoadedMetadata = () => {
    const el = videoRef.current;
    if (!el) return;
    if (el.videoWidth > 0 && el.videoHeight > 0) {
      setVideoDims({ width: el.videoWidth, height: el.videoHeight });
    }
    if (Number.isFinite(el.duration) && el.duration > 0) setDuration(el.duration);
    const { time, wasPlaying } = syncRef.current;
    el.currentTime = Math.max(0, Math.min(time, el.duration || time));
    setCurrentTime(el.currentTime);
    if (wasPlaying) void el.play().catch(() => {});
  };

  const seekTo = (sec: number) => {
    const el = videoRef.current;
    if (!el) return;
    const clamped = Math.max(0, Math.min(sec, duration || el.duration || sec));
    el.currentTime = clamped;
    setCurrentTime(clamped);
  };

  const handleSaveQuickReview = async () => {
    if (savingReview) return;
    setSavingReview(true);
    try {
      await api.saveHumanReview(item.id, {
        review_status: reviewStatus,
        notes: reviewNotes.trim() || null,
        timestamps_verified: reviewStatus === 'HUMAN_VERIFIED',
      });
      notify(`Saved quick human review (${reviewStatus}) for ${item.source_filename}.`, 'success');
      setReviewNotes('');
      onReviewSaved();
    } catch (cause) {
      notify(cause instanceof Error ? cause.message : 'Could not save review.', 'error');
    } finally {
      setSavingReview(false);
    }
  };

  return (
    <div className="aw-spotlight-backdrop" role="dialog" aria-modal="true" aria-label={`Spotlight view for Box ${tile.slotIndex}`} onClick={onClose}>
      <div className="panel aw-spotlight-shell" onClick={(e) => e.stopPropagation()}>
        <header className="aw-spotlight-header">
          <div className="aw-spotlight-title">
            <span className="aw-box-badge">Box {tile.slotIndex}</span>
            <h3>{item.source_filename}</h3>
            <StatusBadge tone={resolvedMode.mode === 'analyzed' ? 'blue' : 'neutral'}>
              {resolvedMode.mode === 'analyzed' ? 'Analyzed Video' : 'Original Video'}
            </StatusBadge>
            {item.site_name || item.camera_name ? (
              <span className="aw-spotlight-meta">
                {[item.site_name, item.camera_name].filter(Boolean).join(' · ')}
              </span>
            ) : null}
          </div>

          <div className="aw-spotlight-actions">
            <button
              type="button"
              className="button button-secondary button-sm"
              disabled={!hasPrev}
              onClick={onPrev}
              title="Previous wall box (Left Arrow)"
            >
              <ChevronLeft size={14} /> Prev
            </button>
            <button
              type="button"
              className="button button-secondary button-sm"
              disabled={!hasNext}
              onClick={onNext}
              title="Next wall box (Right Arrow)"
            >
              Next <ChevronRight size={14} />
            </button>
            <button
              type="button"
              className="button button-primary button-sm"
              disabled={!item.annotated_video_available}
              onClick={() => onToggleTileMode(tile.slotId)}
            >
              <Layers size={14} />
              Switch to {resolvedMode.mode === 'analyzed' ? 'Original' : 'Analyzed'}
            </button>
            <button
              type="button"
              className={`button button-sm ${contextEnabled ? 'button-primary' : 'button-secondary'}`}
              onClick={toggleSpotlightContext}
              aria-pressed={contextEnabled}
              title="Toggle live contextual video information overlay"
            >
              <MessageSquareText size={14} /> {contextEnabled ? 'Context: On' : 'Context: Off'}
            </button>
            <button
              type="button"
              className="button button-secondary button-sm"
              onClick={toggleSpotlightFullscreen}
              title="True fullscreen with contextual video overlay"
            >
              <Maximize2 size={14} /> Fullscreen
            </button>
            <button
              type="button"
              className="button button-secondary button-sm"
              onClick={() => {
                onClose();
                onOpenInDualPlayer(item.id, currentTime);
              }}
            >
              <Eye size={14} /> Dual Player
            </button>
            <button type="button" className="icon-button" aria-label="Close spotlight" onClick={onClose}>
              <X size={18} />
            </button>
          </div>
        </header>

        {/* Zoom / Pan Non-Cropping Stage + Contextual Video Information Overlay */}
        <div ref={stageHostRef} className="va-stage-overlay-host">
          <div
            className={`aw-spotlight-stage ${zoom > 1 ? 'is-zoomed' : ''}`}
            onMouseDown={(e) => {
              if (zoom <= 1) return;
              dragPanRef.current = { active: true, sx: e.clientX, sy: e.clientY, ox: pan.x, oy: pan.y };
            }}
            onMouseMove={(e) => {
              if (!dragPanRef.current.active) return;
              setPan({
                x: dragPanRef.current.ox + (e.clientX - dragPanRef.current.sx),
                y: dragPanRef.current.oy + (e.clientY - dragPanRef.current.sy),
              });
            }}
            onMouseUp={() => {
              dragPanRef.current.active = false;
            }}
            onMouseLeave={() => {
              dragPanRef.current.active = false;
            }}
          >
            <video
              ref={videoRef}
              key={`${item.id}:${resolvedMode.mode}`}
              className="aw-spotlight-video"
              src={videoSrc}
              controls
              playsInline
              style={{
                transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`,
              }}
              onLoadedMetadata={handleLoadedMetadata}
              onTimeUpdate={() => {
                if (videoRef.current) setCurrentTime(videoRef.current.currentTime);
              }}
              onPlay={() => setPlaying(true)}
              onPause={() => setPlaying(false)}
            />
          </div>

          <ContextualVideoOverlay
            enabled={contextEnabled}
            feed={contextFeed}
            loading={contextLoading}
            currentTime={currentTime}
            videoWidth={videoDims.width}
            videoHeight={videoDims.height}
            stageWidth={stageDims.width}
            stageHeight={stageDims.height}
            renderedVideoWidth={
              zoom > 1.05
                ? stageDims.width
                : Math.min(stageDims.width, stageDims.height * (videoDims.width / Math.max(1, videoDims.height)))
            }
            bottomClearancePx={62}
            compact={false}
          />
        </div>

        {/* Zoom Controls + Clickable Event / Plate Markers */}
        <div className="aw-spotlight-toolbar">
          <div className="aw-zoom-group">
            <button
              type="button"
              className="button button-secondary button-sm"
              onClick={() => {
                const next = Math.max(1, Number((zoom - 0.5).toFixed(1)));
                setZoom(next);
                if (next === 1) setPan({ x: 0, y: 0 });
              }}
              disabled={zoom <= 1}
            >
              <ZoomOut size={14} />
            </button>
            <span className="aw-zoom-label">{Math.round(zoom * 100)}%</span>
            <button
              type="button"
              className="button button-secondary button-sm"
              onClick={() => setZoom(Math.min(4, Number((zoom + 0.5).toFixed(1))))}
              disabled={zoom >= 4}
            >
              <ZoomIn size={14} />
            </button>
            {zoom > 1 ? (
              <button
                type="button"
                className="button button-secondary button-sm"
                onClick={() => {
                  setZoom(1);
                  setPan({ x: 0, y: 0 });
                }}
              >
                <RotateCcw size={13} /> Reset Fit
              </button>
            ) : null}
            <span className="aw-tile-time">
              {playing ? 'Playing' : 'Paused'} · {formatMmSs(currentTime)} / {formatMmSs(duration)}
            </span>
          </div>

          {item.timeline_markers.length > 0 ? (
            <div className="aw-spotlight-markers">
              <span className="aw-markers-label">Jump to event:</span>
              {item.timeline_markers.slice(0, 10).map((mk: AnalysisWallTimelineMarker, i: number) => (
                <button
                  key={`${mk.start_s}-${i}`}
                  type="button"
                  className={`aw-marker-pill ${markerColorClass(mk.category)}`}
                  onClick={() => seekTo(mk.start_s)}
                >
                  {mk.label}
                </button>
              ))}
            </div>
          ) : null}
        </div>

        {/* Quick Human Review Bar */}
        {canManageReview ? (
          <div className="aw-spotlight-review">
            <strong>Quick Human Review:</strong>
            <select
              aria-label="Quick review status"
              value={reviewStatus}
              onChange={(e) =>
                setReviewStatus(e.target.value as 'HUMAN_VERIFIED' | 'UNCERTAIN' | 'HUMAN_REVIEWED')
              }
            >
              <option value="HUMAN_VERIFIED">Human Verified</option>
              <option value="UNCERTAIN">Mark Uncertain</option>
              <option value="HUMAN_REVIEWED">Reviewed (Note only)</option>
            </select>
            <input
              value={reviewNotes}
              onChange={(e) => setReviewNotes(e.target.value)}
              placeholder="Optional verification note..."
            />
            <button
              type="button"
              className="button button-primary button-sm"
              disabled={savingReview}
              onClick={() => void handleSaveQuickReview()}
            >
              <CheckCircle2 size={14} /> {savingReview ? 'Saving…' : 'Save Review'}
            </button>
          </div>
        ) : null}
      </div>
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/* Main Multi-Video Analysis Wall Workspace                                   */
/* -------------------------------------------------------------------------- */

export default function AnalysisVideoWall({
  userId,
  canManageReview,
  onOpenJobInDualPlayer,
  pendingHandoff,
  onConsumedHandoff,
  wallFullscreen = false,
  onToggleWallFullscreen,
}: AnalysisVideoWallProps) {
  // Filter & query state
  const [queryText, setQueryText] = useState('');
  const [datePreset, setDatePreset] = useState<AnalysisWallDatePreset>('all');
  const [anchorJobId, setAnchorJobId] = useState<string | null>(null);
  const [fromDate, setFromDate] = useState('');
  const [toDate, setToDate] = useState('');
  const [siteFilter, setSiteFilter] = useState('');
  const [reviewFilter, setReviewFilter] = useState('');
  const [selectedClasses, setSelectedClasses] = useState<string[]>([]);
  const [handoffBanner, setHandoffBanner] = useState<string | null>(null);
  const [seekByJobId, setSeekByJobId] = useState<Record<string, number>>({});

  // Data from backend
  const [sites, setSites] = useState<SiteRecord[]>([]);
  const [videos, setVideos] = useState<AnalysisWallVideoItem[]>([]);
  const [dateWindowLabel, setDateWindowLabel] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  // Edit Mode (OFF by default -> seamless borderless edge-to-edge video wall)
  const [editMode, setEditMode] = useState(false);
  const [selectedEditSlotId, setSelectedEditSlotId] = useState<string | null>(null);
  const [filtersOpen, setFiltersOpen] = useState(false);
  // Full-Screen fit mode: 'fit' (DEFAULT = 0% zoom, 0% crop, 100% of every video visible) vs 'fill'
  const [fullscreenFitMode, setFullscreenFitMode] = useState<'fit' | 'fill'>('fit');

  // Picker selection + sidebar visibility (closed by default in View Mode to maximize wall area)
  const [pickerOpen, setPickerOpen] = useState(false);
  const [checkedJobIds, setCheckedJobIds] = useState<string[]>([]);

  // Measured wall stage dimensions & live runtime video aspect ratios (handles portrait & rotated clips)
  const wallStageRef = useRef<HTMLDivElement | null>(null);
  const [wallWidth, setWallWidth] = useState<number>(1120);
  const [viewportBudgetH, setViewportBudgetH] = useState<number>(680);
  const [viewportSize, setViewportSize] = useState<{ width: number; height: number }>(() => ({
    width: typeof window !== 'undefined' ? window.innerWidth : 1280,
    height: typeof window !== 'undefined' ? window.innerHeight : 720,
  }));
  const [detectedRatios, setDetectedRatios] = useState<Record<string, number>>({});
  const lastTimeByJobRef = useRef<Record<string, number>>({});

  // Wall layout & playback state
  const [wallState, setWallState] = useState<AnalysisWallState>(() =>
    createAnalysisWallLayout('4', 4, [], 'analyzed', DEFAULT_MAX_CONCURRENT_PLAYING),
  );
  const [customCountInput, setCustomCountInput] = useState('6');
  const [playbackRate, setPlaybackRate] = useState<number>(1);
  const [masterMuted, setMasterMuted] = useState<boolean>(true);
  const [audioSoloSlotId, setAudioSoloSlotId] = useState<string | null>(null);

  // Concurrency tracking & per-slot commands
  const [playingOrder, setPlayingOrder] = useState<string[]>([]);
  const [slotCommands, setSlotCommands] = useState<Record<string, TileCommand>>({});
  const cmdSeqRef = useRef(1);
  const dragFromSlotRef = useRef<number | null>(null);
  const [draggingFromSlotIndex, setDraggingFromSlotIndex] = useState<number | null>(null);
  const [draggingJobId, setDraggingJobId] = useState<string | null>(null);
  const [openDropSlotId, setOpenDropSlotId] = useState<string | null>(null);
  const [failedThumbs, setFailedThumbs] = useState<Record<string, boolean>>({});

  // Spotlight overlay state
  const [spotlight, setSpotlight] = useState<{
    slotId: string;
    initialTime: number;
    pausedWallSlots: string[];
  } | null>(null);

  // Measure seamless wall width & full viewport dimensions dynamically
  useEffect(() => {
    const updateViewport = () => {
      if (typeof window !== 'undefined') {
        setViewportBudgetH(Math.max(420, window.innerHeight - 210));
        setViewportSize({ width: window.innerWidth, height: window.innerHeight });
      }
    };
    updateViewport();
    if (typeof window !== 'undefined') {
      window.addEventListener('resize', updateViewport);
    }
    const el = wallStageRef.current;
    let ro: ResizeObserver | null = null;
    if (el && typeof ResizeObserver !== 'undefined') {
      const syncWidth = () => {
        const w = Math.floor(el.getBoundingClientRect().width);
        if (w > 120) setWallWidth(w);
      };
      syncWidth();
      ro = new ResizeObserver(syncWidth);
      ro.observe(el);
    }
    return () => {
      if (typeof window !== 'undefined') {
        window.removeEventListener('resize', updateViewport);
      }
      if (ro) ro.disconnect();
    };
  }, [editMode, pickerOpen, filtersOpen, wallFullscreen]);

  // Entering Full-Screen Wall Mode automatically exits Edit Mode and blurs active button so Space works immediately
  useEffect(() => {
    if (wallFullscreen) {
      setEditMode(false);
      setPickerOpen(false);
      setFiltersOpen(false);
      setShowSetsMenu(false);
      setSelectedEditSlotId(null);
      if (typeof document !== 'undefined' && document.activeElement instanceof HTMLElement) {
        document.activeElement.blur();
      }
    }
  }, [wallFullscreen]);

  // Escape exits Edit Mode cleanly when Spotlight is closed
  useEffect(() => {
    if (!editMode || spotlight) return;
    const onKey = (e: KeyboardEvent) => {
      if (
        e.target instanceof HTMLInputElement ||
        e.target instanceof HTMLTextAreaElement ||
        e.target instanceof HTMLSelectElement
      ) {
        return;
      }
      if (e.key === 'Escape') {
        setEditMode(false);
        setPickerOpen(false);
        setSelectedEditSlotId(null);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [editMode, spotlight]);

  const toggleEditMode = useCallback(() => {
    setEditMode((prev) => {
      const next = !prev;
      setPickerOpen(next);
      if (!next) {
        setSelectedEditSlotId(null);
        setShowSetsMenu(false);
      }
      return next;
    });
  }, []);

  const handleDimensionsDetected = useCallback((jobId: string, w: number, h: number) => {
    const ratio = resolveSafeAspectRatio(w, h);
    setDetectedRatios((prev) => {
      if (!aspectRatioChangedSignificantly(prev[jobId], ratio)) return prev;
      return { ...prev, [jobId]: ratio };
    });
  }, []);

  const handleTimeTrack = useCallback((jobId: string, seconds: number) => {
    if (Number.isFinite(seconds) && seconds >= 0) {
      lastTimeByJobRef.current[jobId] = seconds;
    }
  }, []);

  // Saved Investigation Wall Sets
  const [savedSets, setSavedSets] = useState<SavedAnalysisWallSet[]>(() =>
    loadSavedAnalysisWallSets(typeof window !== 'undefined' ? window.localStorage : null, userId),
  );
  const [showSetsMenu, setShowSetsMenu] = useState(false);
  const [saveSetName, setSaveSetName] = useState('');

  useEffect(() => {
    setSavedSets(
      loadSavedAnalysisWallSets(typeof window !== 'undefined' ? window.localStorage : null, userId),
    );
  }, [userId]);

  useEffect(() => {
    void api
      .sites({ status: 'ACTIVE', limit: 100, offset: 0 })
      .then((res) => setSites(res.items))
      .catch(() => setSites([]));
  }, []);

  const videoMap = useMemo(() => {
    const map = new Map<string, AnalysisWallVideoItem>();
    for (const v of videos) map.set(v.id, v);
    return map;
  }, [videos]);

  const issueSlotCommands = useCallback((commands: Record<string, Omit<TileCommand, 'seq'>>) => {
    const nextSeq = cmdSeqRef.current + 1;
    cmdSeqRef.current = nextSeq;
    setSlotCommands((prev) => {
      const merged = { ...prev };
      for (const [sid, cmd] of Object.entries(commands)) {
        merged[sid] = { ...cmd, seq: nextSeq };
      }
      return merged;
    });
  }, []);

  const runQuery = useCallback(
    async (overrides?: {
      datePreset?: AnalysisWallDatePreset;
      anchorJobId?: string | null;
      queryText?: string;
      jobIds?: string[];
      autoPopulate?: boolean;
    }) => {
      setLoading(true);
      setError('');
      try {
        const effPreset = overrides?.datePreset ?? datePreset;
        const effAnchor = overrides?.anchorJobId !== undefined ? overrides.anchorJobId : anchorJobId;
        const effQuery = overrides?.queryText !== undefined ? overrides.queryText : queryText;

        const mapLegacyHistoryJob = (j: Analysis): AnalysisWallVideoItem => {
          const jid = String(j.id);
          const rawCounts = j.result_summary?.class_counts || {};
          const classCounts: Record<string, number> = {};
          for (const [k, v] of Object.entries(rawCounts)) {
            if (typeof v === 'number' && v > 0) classCounts[k.toLowerCase()] = v;
          }
          const fallbackName =
            typeof j.source_filename === 'string' && j.source_filename
              ? j.source_filename
              : typeof j.filename === 'string' && j.filename
                ? j.filename
                : `Video ${jid.slice(0, 8)}`;
          const rawClass = j.result_summary?.proposed_video_classification;
          return {
            id: jid,
            source_filename: fallbackName,
            created_at: j.created_at || null,
            finished_at: j.finished_at || null,
            video_duration_s: j.video_duration_s ?? null,
            resolution_width: j.resolution_width ?? null,
            resolution_height: j.resolution_height ?? null,
            model_name: j.model_name || null,
            model_role: j.model_role || null,
            site_id: null,
            site_name: null,
            camera_id: null,
            camera_name: null,
            annotated_video_available: Boolean(j.annotated_video_available ?? true),
            source_video_url: `/api/analysis/${jid}/source-video`,
            annotated_video_url: `/api/analysis/${jid}/annotated-video`,
            review_status: String(j.human_review?.review_status || 'UNREVIEWED').toUpperCase(),
            class_counts: classCounts,
            total_detections:
              j.result_summary?.total_detections ??
              Object.values(classCounts).reduce((a, b) => a + b, 0),
            proposed_video_classification: typeof rawClass === 'string' ? rawClass : null,
            vehicle_plates: [],
            matched_reasons: [],
            matched_timestamps_s: [],
            first_activity_s: 0,
            timeline_markers: [],
          };
        };

        let items: AnalysisWallVideoItem[] = [];
        let windowLabel: string | null = null;
        try {
          const res = await api.queryAnalysisWall({
            date_preset: effPreset,
            anchor_job_id: effAnchor,
            from_date: effPreset === 'custom' && fromDate ? fromDate : null,
            to_date: effPreset === 'custom' && toDate ? toDate : null,
            timezone_name: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
            site_id: siteFilter || null,
            review_status: reviewFilter || null,
            detected_classes: selectedClasses,
            query_text: effQuery.trim() || null,
            job_ids: overrides?.jobIds,
            limit: 80,
          });
          items = res.items;
          windowLabel = res.date_window_label;
        } catch (primaryErr) {
          // Graceful fallback if the running backend process has not been restarted yet
          if (primaryErr instanceof ApiError && primaryErr.status === 404) {
            const hist = await api.analysisHistory(120);
            const completed = (hist.jobs || []).filter(
              (j) => String(j.status || j.state || '').toUpperCase() === 'COMPLETED',
            );
            items = completed.map(mapLegacyHistoryJob);
            if (overrides?.jobIds && overrides.jobIds.length > 0) {
              const wanted = new Set(overrides.jobIds);
              items = items.filter((it) => wanted.has(it.id));
            }
            if (effQuery.trim()) {
              const q = effQuery.trim().toLowerCase();
              items = items.filter(
                (it) =>
                  it.source_filename.toLowerCase().includes(q) ||
                  Object.keys(it.class_counts).some((c) => c.includes(q)),
              );
            }
            setHandoffBanner(
              'Loaded completed videos from history (restart backend server to enable full cross-video plate & date filters).',
            );
          } else {
            throw primaryErr;
          }
        }

        setVideos(items);
        setDateWindowLabel(windowLabel);

        if (overrides?.autoPopulate) {
          const ids = items.slice(0, MAX_ANALYSIS_WALL_TILES).map((v) => v.id);
          setWallState((curr) => populateWallFromJobs(curr, ids, true));
        } else {
          // On initial empty wall load, populate up to 4 most recent analyzed clips automatically
          setWallState((curr) => {
            const hasAny = curr.tiles.some((t) => t.jobId !== null);
            if (hasAny || items.length === 0) return curr;
            const initialIds = items.slice(0, Math.min(4, items.length)).map((v) => v.id);
            return populateWallFromJobs(curr, initialIds, true);
          });
        }
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : 'Could not query analyzed videos.');
      } finally {
        setLoading(false);
      }
    },
    [datePreset, anchorJobId, fromDate, toDate, siteFilter, reviewFilter, selectedClasses, queryText],
  );

  // Initial load & filter reactivity
  useEffect(() => {
    void runQuery();
  }, [runQuery]);

  // Consume cross-screen handoff from Event Search (F06) or Vehicles & ANPR (F11)
  useEffect(() => {
    if (!pendingHandoff || pendingHandoff.jobIds.length === 0) return;
    setHandoffBanner(pendingHandoff.title);
    setSeekByJobId(pendingHandoff.seekByJobId || {});
    if (pendingHandoff.queryText) {
      setQueryText(pendingHandoff.queryText);
    }
    void runQuery({
      jobIds: pendingHandoff.jobIds,
      queryText: '',
      datePreset: 'all',
      autoPopulate: true,
    });
    onConsumedHandoff?.();
  }, [pendingHandoff, onConsumedHandoff, runQuery]);

  const handleRegisterPlayState = useCallback(
    (slotId: string, playing: boolean) => {
      if (!playing) {
        setPlayingOrder((curr) => curr.filter((id) => id !== slotId));
        return;
      }
      setPlayingOrder((curr) => {
        const { nextPlaying, evictedSlotIds } = enforcePlaybackConcurrency(
          curr,
          slotId,
          wallState.maxConcurrentPlaying,
        );
        if (evictedSlotIds.length > 0) {
          const cmds: Record<string, Omit<TileCommand, 'seq'>> = {};
          for (const evId of evictedSlotIds) {
            cmds[evId] = { action: 'pause' };
          }
          issueSlotCommands(cmds);
        }
        return nextPlaying;
      });
    },
    [wallState.maxConcurrentPlaying, issueSlotCommands],
  );

  const handleMasterPlayAll = () => {
    const populated = wallState.tiles.filter((t) => t.jobId && videoMap.has(t.jobId));
    if (populated.length === 0) return;
    const toPlay = populated.slice(0, wallState.maxConcurrentPlaying);
    const cmds: Record<string, Omit<TileCommand, 'seq'>> = {};
    for (const t of toPlay) {
      cmds[t.slotId] = { action: 'play' };
    }
    issueSlotCommands(cmds);
    if (populated.length > wallState.maxConcurrentPlaying) {
      notify(
        `Playing first ${wallState.maxConcurrentPlaying} boxes (CPU decode limit). Click any other box to play it or raise the limit.`,
        'info',
      );
    }
  };

  const handleMasterPauseAll = () => {
    const cmds: Record<string, Omit<TileCommand, 'seq'>> = {};
    for (const t of wallState.tiles) {
      cmds[t.slotId] = { action: 'pause' };
    }
    issueSlotCommands(cmds);
    setPlayingOrder([]);
  };

  const handleMasterSeek = useCallback((action: 'seek_zero' | 'seek_match') => {
    const cmds: Record<string, Omit<TileCommand, 'seq'>> = {};
    for (const t of wallState.tiles) {
      if (t.jobId) cmds[t.slotId] = { action };
    }
    issueSlotCommands(cmds);
  }, [wallState.tiles, issueSlotCommands]);

  // Full-Screen playback & view keyboard shortcuts (Space/P: Play/Pause All, A: Analyzed/Original, M: Mute, R: Sync 00:00, J: First Match, Z: No Crop/Fill)
  const fullscreenActionsRef = useRef({
    playAll: handleMasterPlayAll,
    pauseAll: handleMasterPauseAll,
    seek: handleMasterSeek,
    isPlaying: false,
  });
  fullscreenActionsRef.current = {
    playAll: handleMasterPlayAll,
    pauseAll: handleMasterPauseAll,
    seek: handleMasterSeek,
    isPlaying: playingOrder.length > 0,
  };

  useEffect(() => {
    if (!wallFullscreen || spotlight) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (
        e.target instanceof HTMLInputElement ||
        e.target instanceof HTMLTextAreaElement ||
        e.target instanceof HTMLSelectElement
      ) {
        return;
      }
      const key = e.key;
      const lower = key.toLowerCase();

      if (key === ' ' || lower === 'p') {
        e.preventDefault();
        if (fullscreenActionsRef.current.isPlaying) {
          fullscreenActionsRef.current.pauseAll();
          notify('Paused all videos', 'info', { durationMs: 1600 });
        } else {
          fullscreenActionsRef.current.playAll();
          notify('Playing all videos', 'info', { durationMs: 1600 });
        }
        return;
      }

      if (lower === 'k') {
        e.preventDefault();
        fullscreenActionsRef.current.pauseAll();
        notify('Paused all videos', 'info', { durationMs: 1600 });
        return;
      }

      if (lower === 'a') {
        e.preventDefault();
        setWallState((s) => {
          const nextMode = s.globalMode === 'analyzed' ? 'original' : 'analyzed';
          notify(
            nextMode === 'analyzed' ? 'Switched to Analyzed Videos' : 'Switched to Original Videos',
            'info',
            { durationMs: 1800 },
          );
          return setGlobalVideoMode(s, nextMode, true);
        });
        return;
      }

      if (lower === 'm') {
        e.preventDefault();
        setAudioSoloSlotId(null);
        setMasterMuted((m) => {
          const next = !m;
          notify(next ? 'Muted all videos' : 'Unmuted all videos', 'info', { durationMs: 1600 });
          return next;
        });
        return;
      }

      if (lower === 'r') {
        e.preventDefault();
        fullscreenActionsRef.current.seek('seek_zero');
        notify('Synced all videos to 00:00', 'info', { durationMs: 1600 });
        return;
      }

      if (lower === 'j') {
        e.preventDefault();
        fullscreenActionsRef.current.seek('seek_match');
        notify('Jumped all videos to first match', 'info', { durationMs: 1600 });
        return;
      }

      if (lower === 'z') {
        e.preventDefault();
        setFullscreenFitMode((cur) => {
          const next = cur === 'fit' ? 'fill' : 'fit';
          notify(
            next === 'fit' ? 'Full Frame mode (0% crop, entire video visible)' : 'Zoom to Fill screen mode',
            'info',
            { durationMs: 1800 },
          );
          return next;
        });
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [wallFullscreen, spotlight]);

  const handleOpenSpotlight = (slotId: string, currentTime: number) => {
    // Auto-pause background wall tiles to keep CPU crisp during zoom/pan review
    const pausedSlots = [...playingOrder];
    if (pausedSlots.length > 0) {
      const cmds: Record<string, Omit<TileCommand, 'seq'>> = {};
      for (const sid of pausedSlots) cmds[sid] = { action: 'pause' };
      issueSlotCommands(cmds);
    }
    setSpotlight({ slotId, initialTime: currentTime, pausedWallSlots: pausedSlots });
  };

  const handleCloseSpotlight = () => {
    const resumeSlots = spotlight?.pausedWallSlots ?? [];
    setSpotlight(null);
    if (resumeSlots.length > 0) {
      const cmds: Record<string, Omit<TileCommand, 'seq'>> = {};
      for (const sid of resumeSlots.slice(0, wallState.maxConcurrentPlaying)) {
        cmds[sid] = { action: 'play' };
      }
      issueSlotCommands(cmds);
    }
  };

  const handleQuickDateAnchor = (preset: 'same_day' | 'same_week', jobId: string) => {
    setDatePreset(preset);
    setAnchorJobId(jobId);
    setHandoffBanner(null);
    void runQuery({ datePreset: preset, anchorJobId: jobId, autoPopulate: true });
  };

  const toggleClassChip = (cls: string) => {
    setSelectedClasses((prev) =>
      prev.includes(cls) ? prev.filter((c) => c !== cls) : [...prev, cls],
    );
  };

  const toggleCheckedVideo = (jobId: string) => {
    setCheckedJobIds((prev) =>
      prev.includes(jobId) ? prev.filter((id) => id !== jobId) : [...prev, jobId],
    );
  };

  const handleLoadSelectedIntoWall = () => {
    if (checkedJobIds.length === 0) return;
    setWallState((curr) => populateWallFromJobs(curr, checkedJobIds, true));
    notify(`Loaded ${Math.min(checkedJobIds.length, MAX_ANALYSIS_WALL_TILES)} selected video(s) into the wall.`, 'success');
  };

  const handleLoadAllMatchesIntoWall = () => {
    if (videos.length === 0) return;
    const ids = videos.slice(0, MAX_ANALYSIS_WALL_TILES).map((v) => v.id);
    setWallState((curr) => populateWallFromJobs(curr, ids, true));
    notify(`Loaded ${ids.length} matching analyzed video(s) into the wall.`, 'success');
  };

  const handleSaveWallSet = () => {
    if (!saveSetName.trim()) return;
    const storage = typeof window !== 'undefined' ? window.localStorage : null;
    const updated = saveAnalysisWallSet(storage, userId, saveSetName, wallState);
    setSavedSets(updated);
    setSaveSetName('');
    setShowSetsMenu(false);
    notify('Saved Investigation Wall set.', 'success');
  };

  const handleLoadWallSet = (entry: SavedAnalysisWallSet) => {
    const validIds = entry.jobIds.filter((x): x is string => Boolean(x));
    setWallState((curr) => {
      const next = createAnalysisWallLayout(
        entry.preset,
        entry.jobIds.length,
        entry.jobIds.map((jid, idx) => ({
          slotId: `aw-slot-${idx + 1}`,
          slotIndex: idx + 1,
          jobId: jid,
          modeOverride: null,
        })),
        entry.globalMode,
        curr.maxConcurrentPlaying,
      );
      return next;
    });
    setShowSetsMenu(false);
    if (validIds.length > 0) {
      void runQuery({ jobIds: validIds, datePreset: 'all', queryText: '' });
    }
    notify(`Loaded wall set "${entry.name}".`, 'info');
  };

  const handleDeleteWallSet = (setId: string) => {
    const storage = typeof window !== 'undefined' ? window.localStorage : null;
    setSavedSets(deleteAnalysisWallSet(storage, userId, setId));
  };

  // Spotlight navigation helpers
  const populatedSlots = useMemo(
    () => wallState.tiles.filter((t) => t.jobId && videoMap.has(t.jobId)),
    [wallState.tiles, videoMap],
  );
  const activeFilterCount = useMemo(() => {
    let n = 0;
    if (queryText.trim()) n += 1;
    if (datePreset !== 'all') n += 1;
    if (siteFilter) n += 1;
    if (reviewFilter) n += 1;
    n += selectedClasses.length;
    return n;
  }, [queryText, datePreset, siteFilter, reviewFilter, selectedClasses]);

  const seamlessInputs = useMemo(
    () =>
      populatedSlots.map((tile) => {
        const item = tile.jobId ? videoMap.get(tile.jobId) : null;
        const runtimeRatio = item ? detectedRatios[item.id] : undefined;
        return {
          id: tile.slotId,
          width: runtimeRatio ? undefined : item?.resolution_width,
          height: runtimeRatio ? undefined : item?.resolution_height,
          aspectRatio: runtimeRatio ?? null,
        };
      }),
    [populatedSlots, videoMap, detectedRatios],
  );

  const seamlessLayout = useMemo(
    () =>
      computeSeamlessWallRows(seamlessInputs, wallWidth, {
        desiredTiles: wallState.tiles.length,
        preferredColumns: wallState.columns,
        availableHeight: viewportBudgetH,
        gapPx: 0,
      }),
    [seamlessInputs, wallWidth, wallState.tiles.length, wallState.columns, viewportBudgetH],
  );

  const seamlessRects = useMemo(
    () => flattenSeamlessRowsToRects(seamlessLayout, 0),
    [seamlessLayout],
  );

  const fullscreenMosaic = useMemo(
    () =>
      wallFullscreen
        ? fullscreenFitMode === 'fill'
          ? computeFullscreenCoverageLayout(seamlessInputs, viewportSize.width, viewportSize.height)
          : computeFullscreenUncroppedLayout(seamlessInputs, viewportSize.width, viewportSize.height)
        : null,
    [wallFullscreen, fullscreenFitMode, seamlessInputs, viewportSize.width, viewportSize.height],
  );

  const fullscreenTilesById = useMemo(() => {
    const map = new Map<string, FullscreenMosaicTile>();
    if (fullscreenMosaic) {
      for (const t of fullscreenMosaic.tiles) map.set(t.id, t);
    }
    return map;
  }, [fullscreenMosaic]);

  const spotlightTile = spotlight
    ? wallState.tiles.find((t) => t.slotId === spotlight.slotId) || null
    : null;
  const spotlightItem = spotlightTile?.jobId ? videoMap.get(spotlightTile.jobId) || null : null;
  const spotlightPos = spotlightTile
    ? populatedSlots.findIndex((t) => t.slotId === spotlightTile.slotId)
    : -1;

  return (
    <div className={`aw-root ${wallFullscreen ? 'is-fullscreen' : ''}`}>
      {!wallFullscreen && error ? <Notice kind="error">{error}</Notice> : null}
      {!wallFullscreen && handoffBanner ? (
        <Notice kind="info">
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '10px', width: '100%' }}>
            <span>
              <Sparkles size={14} style={{ verticalAlign: 'text-bottom', marginRight: '6px' }} />
              <strong>{handoffBanner}</strong>
            </span>
            <button
              type="button"
              className="button button-secondary va-btn-xs"
              onClick={() => {
                setHandoffBanner(null);
                setSeekByJobId({});
                void runQuery({ jobIds: undefined });
              }}
            >
              Show All Analyzed Videos
            </button>
          </div>
        </Notice>
      ) : null}

      {/* ================================================================= */}
      {/* TOP TOOLBAR: GLOBAL MODE TOGGLE + LAYOUT PRESETS + MASTER SYNC    */}
      {/* ================================================================= */}
      {!wallFullscreen ? (
      <section className="panel aw-toolbar-panel">
        <div className="aw-toolbar-row">
          {/* Global Analyzed <-> Original Video Toggle (Slot-Locked) */}
          <div className="aw-mode-toggle-group" role="group" aria-label="Global wall video stream mode">
            <button
              type="button"
              className={`button button-sm ${wallState.globalMode === 'analyzed' ? 'button-primary' : 'button-secondary'}`}
              onClick={() => setWallState((s) => setGlobalVideoMode(s, 'analyzed', true))}
            >
              <Layers size={14} /> Analyzed Videos
            </button>
            <button
              type="button"
              className={`button button-sm ${wallState.globalMode === 'original' ? 'button-primary' : 'button-secondary'}`}
              onClick={() => setWallState((s) => setGlobalVideoMode(s, 'original', true))}
            >
              <Film size={14} /> Original Videos
            </button>
          </div>

          {/* Grid Layout Presets */}
          <div className="aw-presets-group" role="group" aria-label="Wall layout preset">
            <LayoutGrid size={14} />
            {(['1', '2', '4', '6', '9'] as AnalysisWallPreset[]).map((p) => (
              <button
                key={p}
                type="button"
                className={`button va-btn-xs ${wallState.preset === p ? 'button-primary' : 'button-secondary'}`}
                onClick={() =>
                  setWallState((s) => {
                    const next = createAnalysisWallLayout(
                      p,
                      Number(p),
                      s.tiles,
                      s.globalMode,
                      s.maxConcurrentPlaying,
                    );
                    const used = new Set(next.tiles.map((t) => t.jobId).filter(Boolean));
                    const remaining = videos.map((v) => v.id).filter((id) => !used.has(id));
                    let rIdx = 0;
                    return {
                      ...next,
                      tiles: next.tiles.map((t, idx) => {
                        if (t.jobId || idx < s.tiles.length) return t;
                        const fill = remaining[rIdx++];
                        return fill ? { ...t, jobId: fill } : t;
                      }),
                    };
                  })
                }
              >
                {p}
              </button>
            ))}
            <label className="aw-custom-preset">
              <input
                type="number"
                min={1}
                max={MAX_ANALYSIS_WALL_TILES}
                value={customCountInput}
                onChange={(e) => setCustomCountInput(e.target.value)}
                aria-label="Custom tile count"
              />
              <button
                type="button"
                className={`button va-btn-xs ${wallState.preset === 'custom' ? 'button-primary' : 'button-secondary'}`}
                onClick={() =>
                  setWallState((s) => {
                    const next = createAnalysisWallLayout(
                      'custom',
                      Number(customCountInput) || 4,
                      s.tiles,
                      s.globalMode,
                      s.maxConcurrentPlaying,
                    );
                    const used = new Set(next.tiles.map((t) => t.jobId).filter(Boolean));
                    const remaining = videos.map((v) => v.id).filter((id) => !used.has(id));
                    let rIdx = 0;
                    return {
                      ...next,
                      tiles: next.tiles.map((t, idx) => {
                        if (t.jobId || idx < s.tiles.length) return t;
                        const fill = remaining[rIdx++];
                        return fill ? { ...t, jobId: fill } : t;
                      }),
                    };
                  })
                }
              >
                Custom
              </button>
            </label>
          </div>

          {/* Right Utilities: Filters + Edit Mode Toggle + Edit-Only Utilities */}
          <div className="aw-toolbar-right">
            <button
              type="button"
              className={`button button-sm ${filtersOpen || activeFilterCount > 0 ? 'button-primary' : 'button-secondary'}`}
              onClick={() => setFiltersOpen((v) => !v)}
              aria-expanded={filtersOpen}
            >
              <Filter size={14} />
              {filtersOpen ? 'Hide Filters' : `Filters${activeFilterCount > 0 ? ` (${activeFilterCount})` : ''}`}
            </button>

            <button
              type="button"
              className={`button button-sm ${editMode ? 'button-primary' : 'button-secondary'}`}
              onClick={toggleEditMode}
              aria-pressed={editMode}
              title={editMode ? 'Finish editing and return to seamless frameless wall (Esc)' : 'Show editing frames, video picker, drag-and-drop & per-tile controls'}
            >
              {editMode ? <Check size={14} /> : <Pencil size={14} />}
              {editMode ? 'Done Editing' : 'Edit Layout'}
            </button>

            <button
              type="button"
              className={`button button-sm ${pickerOpen ? 'button-primary' : 'button-secondary'}`}
              onClick={() => setPickerOpen((v) => !v)}
              aria-expanded={pickerOpen}
              title="Open the Analyzed Videos panel to browse thumbnails and drag videos into wall cubes"
            >
              {pickerOpen ? <PanelLeftClose size={14} /> : <PanelLeftOpen size={14} />}
              {pickerOpen ? 'Hide Videos' : `Analyzed Videos (${videos.length})`}
            </button>

            {onToggleWallFullscreen ? (
              <button
                type="button"
                className="button button-secondary button-sm"
                onClick={onToggleWallFullscreen}
                title="Hide sidebar & topbars so videos fill the entire screen with zero black space (Shortcut: F)"
              >
                <Maximize2 size={14} /> Full Screen (F)
              </button>
            ) : null}

            {editMode ? (
              <>
                <div className="aw-sets-wrap">
                  <button
                    type="button"
                    className="button button-secondary button-sm"
                    onClick={() => setShowSetsMenu((v) => !v)}
                  >
                    <FolderOpen size={14} /> Saved Sets ({savedSets.length})
                  </button>
                  {showSetsMenu ? (
                    <div className="panel aw-sets-popover">
                      <div className="aw-sets-save-row">
                        <input
                          value={saveSetName}
                          onChange={(e) => setSaveSetName(e.target.value)}
                          placeholder="Name this investigation set..."
                        />
                        <button
                          type="button"
                          className="button button-primary va-btn-xs"
                          onClick={handleSaveWallSet}
                          disabled={!saveSetName.trim()}
                        >
                          <Save size={12} /> Save
                        </button>
                      </div>
                      {savedSets.length === 0 ? (
                        <span className="bulk-cell-sub">No saved wall sets yet.</span>
                      ) : (
                        <ul className="aw-sets-list">
                          {savedSets.map((s) => (
                            <li key={s.id}>
                              <button
                                type="button"
                                className="text-button"
                                onClick={() => handleLoadWallSet(s)}
                              >
                                {s.name} ({s.jobIds.filter(Boolean).length})
                              </button>
                              <button
                                type="button"
                                className="icon-button"
                                aria-label={`Delete ${s.name}`}
                                onClick={() => handleDeleteWallSet(s.id)}
                              >
                                <Trash2 size={12} />
                              </button>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  ) : null}
                </div>
              </>
            ) : null}
          </div>
        </div>

        {/* Master Playback Transport & CPU Guard Strip */}
        <div className="aw-transport-row">
          <div className="aw-transport-controls">
            <button type="button" className="button button-primary button-sm" onClick={handleMasterPlayAll}>
              <Play size={14} /> Play All
            </button>
            <button type="button" className="button button-secondary button-sm" onClick={handleMasterPauseAll}>
              <Pause size={14} /> Pause All
            </button>
            <button
              type="button"
              className="button button-secondary button-sm"
              onClick={() => handleMasterSeek('seek_zero')}
            >
              <RotateCcw size={13} /> Sync 00:00
            </button>
            <button
              type="button"
              className="button button-secondary button-sm"
              onClick={() => handleMasterSeek('seek_match')}
            >
              <Crosshair size={13} /> Jump All to First Match
            </button>
            <button
              type="button"
              className="button button-secondary button-sm"
              onClick={() => {
                setAudioSoloSlotId(null);
                setMasterMuted((m) => !m);
              }}
            >
              {masterMuted ? <VolumeX size={14} /> : <Volume2 size={14} />}
              {masterMuted ? 'Unmute All' : 'Mute All'}
            </button>
          </div>

          <div className="aw-transport-meta">
            <label className="aw-inline-select">
              <span>Speed:</span>
              <select
                value={String(playbackRate)}
                onChange={(e) => setPlaybackRate(Number(e.target.value))}
              >
                {SPEED_OPTIONS.map((sp) => (
                  <option key={sp} value={String(sp)}>
                    {sp}×
                  </option>
                ))}
              </select>
            </label>

            {editMode ? (
              <label className="aw-inline-select" title="Maximum videos actively decoding simultaneously to protect dual-core CPU">
                <span>Max Playing:</span>
                <select
                  value={String(wallState.maxConcurrentPlaying)}
                  onChange={(e) =>
                    setWallState((s) => ({ ...s, maxConcurrentPlaying: Number(e.target.value) }))
                  }
                >
                  <option value="2">2 (Lightest CPU)</option>
                  <option value="4">4 (CPU Safe Default)</option>
                  <option value="6">6</option>
                  <option value="9">9 (High CPU)</option>
                </select>
              </label>
            ) : null}

            <span className={`aw-playing-badge ${playingOrder.length > 0 ? 'is-playing' : ''}`}>
              Active: <strong>{playingOrder.length}/{wallState.maxConcurrentPlaying}</strong>
            </span>
          </div>
        </div>
      </section>
      ) : null}

      {/* ================================================================= */}
      {/* SMART FORENSIC FILTER BAR (COLLAPSIBLE TO MAXIMIZE VIDEO WALL)    */}
      {/* ================================================================= */}
      {!wallFullscreen && filtersOpen ? (
      <section className="panel aw-filter-panel">
        <div className="aw-filter-grid">
          <label className="vi-filter-field aw-search-wide">
            <span>Search Resembling Info (Plates, Fire, Smoke, Vehicles, Filenames · EN / SW)</span>
            <div className="sc-search">
              <Search size={14} />
              <input
                value={queryText}
                onChange={(e) => setQueryText(e.target.value)}
                placeholder='e.g. "T 123 ABC", "smoke", "white truck", "moto", "gari jeupe"'
              />
            </div>
          </label>

          <label className="vi-filter-field">
            <span>
              <Calendar size={12} style={{ verticalAlign: 'middle', marginRight: '4px' }} />
              Time Window
            </span>
            <select
              value={datePreset}
              onChange={(e) => setDatePreset(e.target.value as AnalysisWallDatePreset)}
            >
              <option value="all">All Dates</option>
              <option value="today">Today</option>
              <option value="same_day">Same Day as Selected Video</option>
              <option value="this_week">This Week</option>
              <option value="same_week">Same Week as Selected Video</option>
              <option value="last_30_days">Last 30 Days</option>
              <option value="custom">Custom Date Range</option>
            </select>
          </label>

          <label className="vi-filter-field">
            <span>Site</span>
            <select value={siteFilter} onChange={(e) => setSiteFilter(e.target.value)}>
              <option value="">All Sites</option>
              {sites.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name} ({s.code})
                </option>
              ))}
            </select>
          </label>

          <label className="vi-filter-field">
            <span>Review Status</span>
            <select value={reviewFilter} onChange={(e) => setReviewFilter(e.target.value)}>
              <option value="">All Review States</option>
              <option value="UNREVIEWED">Unreviewed</option>
              <option value="HUMAN_VERIFIED">Human Verified</option>
              <option value="HUMAN_REVIEWED">Human Reviewed</option>
              <option value="UNCERTAIN">Uncertain</option>
            </select>
          </label>
        </div>

        {datePreset === 'custom' ? (
          <div className="aw-custom-dates-row">
            <label className="vi-filter-field">
              <span>From Date</span>
              <input type="date" value={fromDate} onChange={(e) => setFromDate(e.target.value)} />
            </label>
            <label className="vi-filter-field">
              <span>To Date</span>
              <input type="date" value={toDate} onChange={(e) => setToDate(e.target.value)} />
            </label>
          </div>
        ) : null}

        <div className="aw-class-chips-row">
          <span className="aw-chips-label">
            <Filter size={13} /> Detected Classes:
          </span>
          {CLASS_CHIPS.map((cls) => (
            <button
              key={cls}
              type="button"
              className={`aw-class-chip ${selectedClasses.includes(cls) ? 'is-selected' : ''}`}
              onClick={() => toggleClassChip(cls)}
            >
              {cls}
            </button>
          ))}
          {dateWindowLabel ? <StatusBadge tone="blue">{dateWindowLabel}</StatusBadge> : null}
          <div className="aw-filter-cta">
            <button
              type="button"
              className="button button-secondary button-sm"
              onClick={() => void runQuery()}
              disabled={loading}
            >
              <RefreshCw size={13} className={loading ? 'spin' : ''} /> Apply Filters
            </button>
            <button
              type="button"
              className="button button-primary button-sm"
              onClick={handleLoadAllMatchesIntoWall}
              disabled={videos.length === 0}
            >
              <LayoutGrid size={13} /> Load All Matches ({Math.min(videos.length, MAX_ANALYSIS_WALL_TILES)})
            </button>
          </div>
        </div>
      </section>
      ) : null}

      {/* ================================================================= */}
      {/* MAIN BODY: COLLAPSIBLE PICKER + SEAMLESS / EDITABLE VIDEO WALL    */}
      {/* ================================================================= */}
      <div className={`aw-workspace-body ${!wallFullscreen && pickerOpen ? 'with-picker' : ''}`}>
        {!wallFullscreen && pickerOpen ? (
          <aside className="panel aw-picker-rail" aria-label="Analyzed video picker">
            <div className="aw-picker-header">
              <div>
                <h3>Analyzed Videos ({videos.length})</h3>
                <span>Drag any video directly onto a wall cube</span>
              </div>
              {checkedJobIds.length > 0 ? (
                <button
                  type="button"
                  className="button button-primary va-btn-xs"
                  onClick={handleLoadSelectedIntoWall}
                >
                  <BookmarkPlus size={12} /> Load ({checkedJobIds.length})
                </button>
              ) : null}
            </div>

            {loading && videos.length === 0 ? (
              <LoadingIndicator label="Finding analyzed videos" />
            ) : videos.length === 0 ? (
              <EmptyState
                icon={Film}
                title="No matching analyzed videos"
                description="Complete a video analysis job or broaden your date/search filters to populate the wall."
              />
            ) : (
              <ul className="aw-picker-list">
                {videos.map((vid) => {
                  const isChecked = checkedJobIds.includes(vid.id);
                  const assignedSlot = wallState.tiles.find((t) => t.jobId === vid.id);
                  const hasThumb = !failedThumbs[vid.id];
                  const isBeingDragged = draggingJobId === vid.id;
                  return (
                    <li
                      key={vid.id}
                      draggable
                      onDragStart={(e) => {
                        writeAnalysisJobDrag(e.dataTransfer, vid.id);
                        setDraggingJobId(vid.id);
                        dragFromSlotRef.current = null;
                        setDraggingFromSlotIndex(null);
                      }}
                      onDragEnd={() => {
                        setDraggingJobId(null);
                        setOpenDropSlotId(null);
                      }}
                      className={`aw-picker-item has-thumb ${assignedSlot ? 'is-on-wall' : ''} ${isBeingDragged ? 'is-dragging' : ''}`}
                      style={{ background: deterministicVideoBackdrop(vid.id) }}
                      title={`Drag "${vid.source_filename}" onto any wall cube`}
                    >
                      {hasThumb ? (
                        <img
                          className="wall-thumb-bg"
                          src={api.analysisThumbnailUrl(vid.id, 'source')}
                          alt=""
                          loading="lazy"
                          decoding="async"
                          onError={() =>
                            setFailedThumbs((prev) => ({ ...prev, [vid.id]: true }))
                          }
                        />
                      ) : null}
                      <div className="wall-thumb-scrim" aria-hidden="true" />

                      <div className="wall-thumb-content">
                        <label className="aw-picker-check-row">
                          <span className="wall-drag-grip" aria-hidden="true" title="Drag onto wall cube">
                            <GripVertical size={14} />
                          </span>
                          <input
                            type="checkbox"
                            checked={isChecked}
                            onChange={() => toggleCheckedVideo(vid.id)}
                          />
                          <div className="aw-picker-info">
                            <div className="aw-picker-title-row">
                              <strong title={vid.source_filename}>{vid.source_filename}</strong>
                              <span className="wall-distinct-badge" title={`Unique video ID ${vid.id}`}>
                                {formatDistinctVideoCode(vid.id)}
                              </span>
                            </div>
                            <span className="aw-picker-sub">
                              {vid.created_at ? new Date(vid.created_at).toLocaleString() : '—'} ·{' '}
                              {formatMmSs(vid.video_duration_s)}
                              {vid.total_detections > 0 ? ` · ${vid.total_detections} dets` : ''}
                            </span>
                          </div>
                          {assignedSlot ? (
                            <span className="aw-box-badge">Box {assignedSlot.slotIndex}</span>
                          ) : null}
                        </label>

                        {vid.matched_reasons.length > 0 ? (
                          <div className="aw-picker-reasons">
                            {vid.matched_reasons.slice(0, 2).map((r, i) => (
                              <span key={i} className="aw-match-chip">
                                {r}
                              </span>
                            ))}
                          </div>
                        ) : null}

                        <div className="aw-picker-quick-actions">
                          <button
                            type="button"
                            className="button button-secondary va-btn-xs"
                            onClick={() => {
                              const empty = wallState.tiles.find((t) => t.jobId === null);
                              const targetSlot = empty ?? wallState.tiles[wallState.tiles.length - 1];
                              setWallState((s) => assignJobToSlot(s, targetSlot.slotId, vid.id));
                            }}
                          >
                            {assignedSlot ? `In Box ${assignedSlot.slotIndex}` : '+ Add to Wall'}
                          </button>
                          <button
                            type="button"
                            className="button button-secondary va-btn-xs"
                            onClick={() => handleQuickDateAnchor('same_day', vid.id)}
                          >
                            Same Day
                          </button>
                          <button
                            type="button"
                            className="button button-secondary va-btn-xs"
                            onClick={() => handleQuickDateAnchor('same_week', vid.id)}
                          >
                            Same Week
                          </button>
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </aside>
        ) : null}

        {/* Multi-Video Wall Stage: Unified Zero-Remount Frameless / Full-Screen Canvas vs. Edit Mode */}
        <div ref={wallStageRef} className={`swall-stage ${wallFullscreen ? 'is-fullscreen' : editMode ? 'is-edit-mode' : 'is-frameless'}`}>
          {!editMode ? (
            loading && populatedSlots.length === 0 ? (
              <LoadingIndicator label="Loading analyzed videos" />
            ) : populatedSlots.length === 0 ? (
              <div className="f04-drop-empty-wrap">
                <div className="f04-drop-empty-header">
                  <span>
                    {videos.length > 0
                      ? `${videos.length} analyzed video(s) ready — drag any video into a cube below or auto-fill.`
                      : 'Complete a video analysis job or adjust filters to view videos on the wall.'}
                  </span>
                  <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                    {videos.length > 0 ? (
                      <button
                        type="button"
                        className="button button-primary button-sm"
                        onClick={handleLoadAllMatchesIntoWall}
                      >
                        <LayoutGrid size={14} /> Load All Matches ({Math.min(videos.length, MAX_ANALYSIS_WALL_TILES)})
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className="button button-secondary button-sm"
                      onClick={() => setPickerOpen(true)}
                    >
                      <PanelLeftOpen size={14} /> Analyzed Videos ({videos.length})
                    </button>
                  </div>
                </div>
                <div
                  className="f04-drop-empty-grid"
                  style={{ gridTemplateColumns: `repeat(${wallState.columns}, minmax(0, 1fr))` }}
                >
                  {wallState.tiles.map((slot) => {
                    const isHovered = openDropSlotId === slot.slotId;
                    return (
                      <div
                        key={slot.slotId}
                        className={`f04-drop-empty-cube ${draggingJobId ? 'is-drop-ready' : ''} ${isHovered ? 'is-drag-over' : ''}`}
                        onDragOver={(e) => {
                          e.preventDefault();
                          e.dataTransfer.dropEffect = 'copy';
                          if (openDropSlotId !== slot.slotId) setOpenDropSlotId(slot.slotId);
                        }}
                        onDragLeave={() => {
                          if (openDropSlotId === slot.slotId) setOpenDropSlotId(null);
                        }}
                        onDrop={(e) => {
                          e.preventDefault();
                          setOpenDropSlotId(null);
                          const jid = readAnalysisJobDrag(e.dataTransfer, draggingJobId);
                          if (jid) {
                            const vid = videoMap.get(jid);
                            setWallState((s) => assignJobToSlot(s, slot.slotId, jid));
                            setDraggingJobId(null);
                            notify(`Assigned "${vid?.source_filename ?? 'video'}" to Box ${slot.slotIndex}.`, 'success', { durationMs: 2200 });
                          }
                        }}
                      >
                        <Film size={22} />
                        <strong>Box {slot.slotIndex}</strong>
                        <span>{isHovered ? `Release to drop into Box ${slot.slotIndex}` : 'Drag video here'}</span>
                      </div>
                    );
                  })}
                </div>
              </div>
            ) : (
              <>
                {draggingJobId && wallState.tiles.some((t) => !t.jobId) ? (
                  <div className="swall-open-drop-bar" role="region" aria-label="Available empty wall cubes">
                    <span className="swall-open-drop-label">Drop into open cube:</span>
                    {wallState.tiles
                      .filter((t) => !t.jobId)
                      .map((emptySlot) => {
                        const isHovered = openDropSlotId === emptySlot.slotId;
                        return (
                          <div
                            key={emptySlot.slotId}
                            className={`swall-open-drop-chip ${isHovered ? 'is-drag-over' : ''}`}
                            onDragOver={(e) => {
                              e.preventDefault();
                              e.dataTransfer.dropEffect = 'copy';
                              if (openDropSlotId !== emptySlot.slotId) setOpenDropSlotId(emptySlot.slotId);
                            }}
                            onDragLeave={() => {
                              if (openDropSlotId === emptySlot.slotId) setOpenDropSlotId(null);
                            }}
                            onDrop={(e) => {
                              e.preventDefault();
                              setOpenDropSlotId(null);
                              const jid = readAnalysisJobDrag(e.dataTransfer, draggingJobId);
                              if (jid) {
                                const vid = videoMap.get(jid);
                                setWallState((s) => assignJobToSlot(s, emptySlot.slotId, jid));
                                setDraggingJobId(null);
                                notify(`Assigned "${vid?.source_filename ?? 'video'}" to Box ${emptySlot.slotIndex}.`, 'success', { durationMs: 2200 });
                              }
                            }}
                          >
                            + Box {emptySlot.slotIndex}
                          </div>
                        );
                      })}
                  </div>
                ) : null}
              <section
                className={wallFullscreen ? 'swall-canvas is-fullscreen-canvas' : 'swall-canvas'}
                style={wallFullscreen ? undefined : { height: `${Math.max(180, seamlessLayout.totalHeightPx)}px` }}
                aria-label={
                  wallFullscreen
                    ? 'Full-screen zero-black-space multi-video wall'
                    : 'Seamless multi-video analysis wall'
                }
              >
                {/* Top-Edge Hover-Reveal HUD in Full-Screen Mode (0px obstruction at rest) */}
                {wallFullscreen ? (
                  <div className="swall-fs-hud-zone">
                    <div className="swall-fs-hud">
                      <button
                        type="button"
                        className="button button-primary va-btn-xs"
                        onClick={playingOrder.length > 0 ? handleMasterPauseAll : handleMasterPlayAll}
                        title="Shortcut: Space or P"
                      >
                        {playingOrder.length > 0 ? <Pause size={12} /> : <Play size={12} />}
                        {playingOrder.length > 0 ? 'Pause All (Space)' : 'Play All (Space)'}
                      </button>
                      <button
                        type="button"
                        className={`button va-btn-xs ${wallState.globalMode === 'analyzed' ? 'button-primary' : 'button-secondary'}`}
                        onClick={() => setWallState((s) => setGlobalVideoMode(s, 'analyzed', true))}
                        title="Shortcut: A"
                      >
                        <Layers size={12} /> Analyzed
                      </button>
                      <button
                        type="button"
                        className={`button va-btn-xs ${wallState.globalMode === 'original' ? 'button-primary' : 'button-secondary'}`}
                        onClick={() => setWallState((s) => setGlobalVideoMode(s, 'original', true))}
                        title="Shortcut: A"
                      >
                        <Film size={12} /> Original
                      </button>
                      <button
                        type="button"
                        className="button button-secondary va-btn-xs"
                        onClick={() => {
                          setAudioSoloSlotId(null);
                          setMasterMuted((m) => !m);
                        }}
                        title="Shortcut: M"
                      >
                        {masterMuted ? <VolumeX size={12} /> : <Volume2 size={12} />}
                        {masterMuted ? 'Unmute (M)' : 'Mute (M)'}
                      </button>
                      <button
                        type="button"
                        className="button button-secondary va-btn-xs"
                        onClick={() => setFullscreenFitMode((c) => (c === 'fit' ? 'fill' : 'fit'))}
                        title="Switch between Full Frame (no crop) and Fill Zoom (Shortcut: Z)"
                      >
                        {fullscreenFitMode === 'fit' ? 'Full Frame (Z)' : 'Fill Zoom (Z)'}
                      </button>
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

                {populatedSlots.map((tile) => {
                  const item = tile.jobId ? videoMap.get(tile.jobId) || null : null;
                  if (!item) return null;
                  const fsTile = wallFullscreen ? fullscreenTilesById.get(tile.slotId) || null : null;
                  const placedRect = !wallFullscreen ? seamlessRects.get(tile.slotId) || null : null;
                  return (
                    <AnalysisWallTileCard
                      key={tile.slotId}
                      tile={tile}
                      item={item}
                      allItems={videos}
                      editMode={false}
                      selected={false}
                      placedRect={placedRect}
                      fullscreenTile={fsTile}
                      fullscreenFitMode={fullscreenFitMode}
                      detectedAspectRatio={detectedRatios[item.id]}
                      globalMode={wallState.globalMode}
                      playbackRate={playbackRate}
                      muted={masterMuted}
                      audioSolo={audioSoloSlotId === tile.slotId}
                      isPlaying={playingOrder.includes(tile.slotId)}
                      command={slotCommands[tile.slotId] || null}
                      initialSeekSeconds={
                        lastTimeByJobRef.current[item.id] ?? seekByJobId[item.id]
                      }
                      onSelectSlot={setSelectedEditSlotId}
                      onDimensionsDetected={handleDimensionsDetected}
                      onTimeTrack={handleTimeTrack}
                      onRegisterPlayState={handleRegisterPlayState}
                      onToggleTileMode={(sid) => setWallState((s) => toggleTileModeOverride(s, sid))}
                      onToggleAudioSolo={(sid) =>
                        setAudioSoloSlotId((curr) => (curr === sid ? null : sid))
                      }
                      onAssignJob={(sid, jid) => setWallState((s) => assignJobToSlot(s, sid, jid))}
                      onClearSlot={(sid) => setWallState((s) => assignJobToSlot(s, sid, null))}
                      onExpand={handleOpenSpotlight}
                      onFilterSameDay={(jid) => handleQuickDateAnchor('same_day', jid)}
                      onFilterSameWeek={(jid) => handleQuickDateAnchor('same_week', jid)}
                      isExternalDragging={Boolean(draggingJobId)}
                      draggingJobId={draggingJobId}
                      draggingFromSlotIndex={draggingFromSlotIndex}
                      onDragStartSlot={(idx) => {
                        dragFromSlotRef.current = idx;
                        setDraggingFromSlotIndex(idx);
                      }}
                      onDragEndSlot={() => {
                        dragFromSlotRef.current = null;
                        setDraggingFromSlotIndex(null);
                      }}
                      onDropOnSlot={(targetIdx) => {
                        if (dragFromSlotRef.current !== null && dragFromSlotRef.current !== targetIdx) {
                          const from = dragFromSlotRef.current;
                          setWallState((s) => swapWallSlots(s, from, targetIdx));
                        }
                        dragFromSlotRef.current = null;
                        setDraggingFromSlotIndex(null);
                      }}
                      onDropVideoJob={(slotId, jid) => {
                        const vid = videoMap.get(jid);
                        setWallState((s) => assignJobToSlot(s, slotId, jid));
                        setDraggingJobId(null);
                        setOpenDropSlotId(null);
                        notify(`Assigned "${vid?.source_filename ?? 'video'}" to Box ${tile.slotIndex}.`, 'success', { durationMs: 2200 });
                      }}
                    />
                  );
                })}
              </section>
              </>
            )
          ) : (
            <section
              className="aw-grid is-edit-mode"
              aria-label="Editable multi-video analysis wall"
              style={{
                gridTemplateColumns: `repeat(${wallState.columns}, minmax(0, 1fr))`,
              }}
            >
              {wallState.tiles.map((tile) => {
                const item = tile.jobId ? videoMap.get(tile.jobId) || null : null;
                return (
                  <AnalysisWallTileCard
                    key={tile.slotId}
                    tile={tile}
                    item={item}
                    allItems={videos}
                    editMode={true}
                    selected={selectedEditSlotId === tile.slotId}
                    placedRect={null}
                    detectedAspectRatio={item ? detectedRatios[item.id] : undefined}
                    globalMode={wallState.globalMode}
                    playbackRate={playbackRate}
                    muted={masterMuted}
                    audioSolo={audioSoloSlotId === tile.slotId}
                    isPlaying={playingOrder.includes(tile.slotId)}
                    command={slotCommands[tile.slotId] || null}
                    initialSeekSeconds={
                      item ? (lastTimeByJobRef.current[item.id] ?? seekByJobId[item.id]) : undefined
                    }
                    onSelectSlot={setSelectedEditSlotId}
                    onDimensionsDetected={handleDimensionsDetected}
                    onTimeTrack={handleTimeTrack}
                    onRegisterPlayState={handleRegisterPlayState}
                    onToggleTileMode={(sid) => setWallState((s) => toggleTileModeOverride(s, sid))}
                    onToggleAudioSolo={(sid) =>
                      setAudioSoloSlotId((curr) => (curr === sid ? null : sid))
                    }
                    onAssignJob={(sid, jid) => setWallState((s) => assignJobToSlot(s, sid, jid))}
                    onClearSlot={(sid) => setWallState((s) => assignJobToSlot(s, sid, null))}
                    onExpand={handleOpenSpotlight}
                    onFilterSameDay={(jid) => handleQuickDateAnchor('same_day', jid)}
                    onFilterSameWeek={(jid) => handleQuickDateAnchor('same_week', jid)}
                    isExternalDragging={Boolean(draggingJobId)}
                    draggingJobId={draggingJobId}
                    draggingFromSlotIndex={draggingFromSlotIndex}
                    onDragStartSlot={(idx) => {
                      dragFromSlotRef.current = idx;
                      setDraggingFromSlotIndex(idx);
                    }}
                    onDragEndSlot={() => {
                      dragFromSlotRef.current = null;
                      setDraggingFromSlotIndex(null);
                    }}
                    onDropOnSlot={(targetIdx) => {
                      if (dragFromSlotRef.current !== null && dragFromSlotRef.current !== targetIdx) {
                        const from = dragFromSlotRef.current;
                        setWallState((s) => swapWallSlots(s, from, targetIdx));
                      }
                      dragFromSlotRef.current = null;
                      setDraggingFromSlotIndex(null);
                    }}
                    onDropVideoJob={(slotId, jid) => {
                      const vid = videoMap.get(jid);
                      setWallState((s) => assignJobToSlot(s, slotId, jid));
                      setDraggingJobId(null);
                      setOpenDropSlotId(null);
                      notify(`Assigned "${vid?.source_filename ?? 'video'}" to Box ${tile.slotIndex}.`, 'success', { durationMs: 2200 });
                    }}
                  />
                );
              })}
            </section>
          )}
        </div>
      </div>

      {/* Spotlight Overlay Modal */}
      {spotlight && spotlightTile && spotlightItem ? (
        <SpotlightOverlayModal
          tile={spotlightTile}
          item={spotlightItem}
          globalMode={wallState.globalMode}
          initialTime={spotlight.initialTime}
          canManageReview={canManageReview}
          hasPrev={spotlightPos > 0}
          hasNext={spotlightPos >= 0 && spotlightPos < populatedSlots.length - 1}
          onPrev={() => {
            if (spotlightPos > 0) {
              const prevTile = populatedSlots[spotlightPos - 1];
              const prevItem = prevTile.jobId ? videoMap.get(prevTile.jobId) : null;
              setSpotlight((curr) =>
                curr
                  ? { ...curr, slotId: prevTile.slotId, initialTime: prevItem?.first_activity_s || 0 }
                  : null,
              );
            }
          }}
          onNext={() => {
            if (spotlightPos >= 0 && spotlightPos < populatedSlots.length - 1) {
              const nextTile = populatedSlots[spotlightPos + 1];
              const nextItem = nextTile.jobId ? videoMap.get(nextTile.jobId) : null;
              setSpotlight((curr) =>
                curr
                  ? { ...curr, slotId: nextTile.slotId, initialTime: nextItem?.first_activity_s || 0 }
                  : null,
              );
            }
          }}
          onToggleTileMode={(sid) => setWallState((s) => toggleTileModeOverride(s, sid))}
          onOpenInDualPlayer={onOpenJobInDualPlayer}
          onReviewSaved={() => void runQuery()}
          onClose={handleCloseSpotlight}
        />
      ) : null}
    </div>
  );
}
