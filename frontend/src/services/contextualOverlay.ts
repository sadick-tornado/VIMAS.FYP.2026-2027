/**
 * Pure time-synchronization, orientation layout resolver, and preference persistence
 * for the VIMAS Contextual Video Information Overlay.
 *
 * Portrait Videos -> Uses the empty black sidebars on the left and right of the video
 *                    for smooth bottom-to-top livestream-style scrolling commentary.
 * Landscape Videos -> Uses a non-obstructive translucent overlay positioned cleanly
 *                     without obstructing the center video or altering its dimensions.
 */

import type {
  ContextualFeedItem,
  ContextualSceneSnapshot,
} from './api.ts';
import type { StorageLike } from './wallLayout.ts';

export const CONTEXTUAL_OVERLAY_STORAGE_KEY = 'vimas.video_analysis.contextual_overlay.enabled.v1';

export type ContextualOverlayLayoutMode =
  | 'portrait-side-rails'
  | 'landscape-overlay';

export interface ContextualOverlayLayoutGeometry {
  mode: ContextualOverlayLayoutMode;
  isPortrait: boolean;
  /** Width of each empty black side gutter in pixels (for portrait side rails). */
  sideGutterPx: number;
}

export interface SynchronizedContextualWindow {
  /** All items reached up to currentTimeSec (ordered oldest -> newest for bottom-to-top scroll). */
  visibleItems: ContextualFeedItem[];
  /** Left side-rail stream (live scene narration & movement). */
  leftItems: ContextualFeedItem[];
  /** Right side-rail stream (hazards, plates, events & highlights). */
  rightItems: ContextualFeedItem[];
  /** Most recent active scene snapshot <= currentTimeSec. */
  activeSnapshot: ContextualSceneSnapshot | null;
  /** ID of the freshest item (recently triggered within 1.5s) for subtle pulse highlight. */
  latestItemId: string | null;
}

export function loadContextualOverlayEnabled(
  storage: StorageLike | null,
  defaultEnabled = true,
): boolean {
  if (!storage) return defaultEnabled;
  try {
    const raw = storage.getItem(CONTEXTUAL_OVERLAY_STORAGE_KEY);
    if (raw === 'true') return true;
    if (raw === 'false') return false;
    return defaultEnabled;
  } catch {
    return defaultEnabled;
  }
}

export function persistContextualOverlayEnabled(
  storage: StorageLike | null,
  enabled: boolean,
): void {
  if (!storage) return;
  try {
    storage.setItem(CONTEXTUAL_OVERLAY_STORAGE_KEY, enabled ? 'true' : 'false');
  } catch {
    // Ignore storage quota errors
  }
}

/**
 * Determine whether the stage has genuine left/right black side gutters around a portrait video
 * or should render the non-obstructive landscape overlay instead.
 */
export function resolveOverlayLayoutGeometry(params: {
  videoWidth: number;
  videoHeight: number;
  stageWidth: number;
  stageHeight: number;
  renderedVideoWidth?: number;
  minGutterPx?: number;
}): ContextualOverlayLayoutGeometry {
  const {
    videoWidth,
    videoHeight,
    stageWidth,
    stageHeight,
    renderedVideoWidth,
    minGutterPx = 116,
  } = params;

  const vw = videoWidth > 0 ? videoWidth : 16;
  const vh = videoHeight > 0 ? videoHeight : 9;
  const isPortrait = vh > vw;

  if (!isPortrait || stageWidth <= 0 || stageHeight <= 0) {
    return {
      mode: 'landscape-overlay',
      isPortrait,
      sideGutterPx: 0,
    };
  }

  let effectiveVideoW = renderedVideoWidth && renderedVideoWidth > 0 ? renderedVideoWidth : 0;
  if (effectiveVideoW <= 0) {
    const scale = Math.min(stageWidth / vw, stageHeight / vh);
    effectiveVideoW = vw * scale;
  }

  const gutterPx = Math.floor((stageWidth - effectiveVideoW) / 2);
  if (gutterPx >= minGutterPx) {
    return {
      mode: 'portrait-side-rails',
      isPortrait: true,
      sideGutterPx: Math.min(340, Math.max(minGutterPx, gutterPx - 4)),
    };
  }

  return {
    mode: 'landscape-overlay',
    isPortrait: true,
    sideGutterPx: Math.max(0, gutterPx),
  };
}

/**
 * Synchronize contextual feed items and live scene snapshot strictly to `currentTimeSec`.
 *
 * Works accurately when playing forward, pausing, or scrubbing backwards:
 * - Never reveals future events ahead of `currentTimeSec + toleranceSec`.
 * - Returns items ordered oldest -> newest so the newest item enters smoothly at the bottom
 *   and older items scroll gently upward like livestream comments.
 * - Balances left/right channels gracefully on portrait videos even if a video only has
 *   detections on one channel (alternating overflow items so both empty black spaces feel alive).
 */
export function selectSynchronizedContextualWindow(
  items: ContextualFeedItem[],
  snapshots: ContextualSceneSnapshot[],
  currentTimeSec: number,
  options: {
    maxVisiblePerRail?: number;
    maxVisibleLandscape?: number;
    toleranceSec?: number;
  } = {},
): SynchronizedContextualWindow {
  const maxPerRail = options.maxVisiblePerRail ?? 6;
  const maxLandscape = options.maxVisibleLandscape ?? 3;
  const tolerance = options.toleranceSec ?? 0.22;
  const t = Number.isFinite(currentTimeSec) ? Math.max(0, currentTimeSec) : 0;
  const cutoff = t + tolerance;

  const reached = items.filter((item) => item.timestamp_s <= cutoff);

  // Split into left (scene narration) and right (alerts, plates, events, highlights)
  const rawLeft = reached.filter((item) => item.channel === 'left');
  const rawRight = reached.filter((item) => item.channel !== 'left');

  let leftPool = rawLeft;
  let rightPool = rawRight;

  // If a video has zero right-channel alerts/plates (e.g., quiet/general clip), gracefully mirror
  // alternate scene milestones onto the right gutter so both portrait black wings stay balanced.
  if (rawRight.length === 0 && rawLeft.length >= 2) {
    leftPool = rawLeft.filter((_, idx) => idx % 2 === 0);
    rightPool = rawLeft.filter((_, idx) => idx % 2 === 1);
  } else if (rawLeft.length === 0 && rawRight.length >= 2) {
    leftPool = rawRight.filter((_, idx) => idx % 2 === 0);
    rightPool = rawRight.filter((_, idx) => idx % 2 === 1);
  }

  const leftItems = leftPool.slice(-maxPerRail);
  const rightItems = rightPool.slice(-maxPerRail);
  const visibleItems = reached.slice(-maxLandscape);

  // Active snapshot = latest snapshot with timestamp_s <= cutoff
  let activeSnapshot: ContextualSceneSnapshot | null = null;
  for (let i = snapshots.length - 1; i >= 0; i -= 1) {
    if (snapshots[i].timestamp_s <= cutoff) {
      activeSnapshot = snapshots[i];
      break;
    }
  }

  const newest = reached.length > 0 ? reached[reached.length - 1] : null;
  const latestItemId = newest && t - newest.timestamp_s <= 2.2 ? newest.id : null;

  return {
    visibleItems,
    leftItems,
    rightItems,
    activeSnapshot,
    latestItemId,
  };
}

export function formatOverlayTime(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) {
    return '00:00';
  }
  const total = Math.floor(seconds);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}
