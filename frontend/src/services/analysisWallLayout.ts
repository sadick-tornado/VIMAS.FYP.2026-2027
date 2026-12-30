/**
 * Pure, deterministic state engine & per-user persistence for VIMAS Multi-Video Analysis Wall.
 *
 * Guarantees:
 * - Strict slot-locking: Box `k` stays bound to the exact same `jobId` when switching between
 *   Analyzed and Original video streams (zero box jumbling or misunderstandings).
 * - Preserves honest fallback when a job does not have an annotated video file available.
 * - CPU-friendly simultaneous playback cap (default 4, user-configurable up to 9) using LRU eviction.
 * - Versioned per-user localStorage persistence for Saved Investigation Wall Sets (non-sensitive IDs only).
 */

import type { StorageLike } from './wallLayout.ts';

export const ANALYSIS_WALL_SCHEMA_VERSION = 'vimas.analysis_wall.sets.v1';
export const MAX_ANALYSIS_WALL_TILES = 12;
export const DEFAULT_MAX_CONCURRENT_PLAYING = 4;

export type AnalysisWallPreset = '1' | '2' | '4' | '6' | '9' | 'custom';
export type VideoDisplayMode = 'analyzed' | 'original';

export interface AnalysisWallTile {
  slotId: string;
  slotIndex: number; // 1-based display label ("Box 1", "Box 2", ...)
  jobId: string | null;
  modeOverride: VideoDisplayMode | null; // null = follow global toggle
}

export interface AnalysisWallState {
  preset: AnalysisWallPreset;
  columns: number;
  globalMode: VideoDisplayMode;
  maxConcurrentPlaying: number;
  tiles: AnalysisWallTile[];
}

export interface SavedAnalysisWallSet {
  schemaVersion: typeof ANALYSIS_WALL_SCHEMA_VERSION;
  id: string;
  name: string;
  preset: AnalysisWallPreset;
  globalMode: VideoDisplayMode;
  jobIds: (string | null)[];
  savedAt: string;
}

export interface AnalysisWallHandoff {
  title: string;
  jobIds: string[];
  seekByJobId?: Record<string, number>;
  queryText?: string;
}

export function clampAnalysisTileCount(count: number): number {
  const n = Math.floor(Number(count) || 1);
  return Math.max(1, Math.min(MAX_ANALYSIS_WALL_TILES, n));
}

export function tileCountForAnalysisPreset(preset: AnalysisWallPreset, customCount = 4): number {
  switch (preset) {
    case '1':
      return 1;
    case '2':
      return 2;
    case '4':
      return 4;
    case '6':
      return 6;
    case '9':
      return 9;
    case 'custom':
    default:
      return clampAnalysisTileCount(customCount);
  }
}

export function columnsForAnalysisPreset(preset: AnalysisWallPreset, tileCount: number): number {
  switch (preset) {
    case '1':
      return 1;
    case '2':
      return 2;
    case '4':
      return 2;
    case '6':
      return 3;
    case '9':
      return 3;
    case 'custom':
    default: {
      const n = clampAnalysisTileCount(tileCount);
      if (n <= 1) return 1;
      if (n <= 4) return 2;
      if (n <= 9) return 3;
      return 4;
    }
  }
}

export function recommendedAnalysisPresetForCount(count: number): AnalysisWallPreset {
  if (count <= 1) return '1';
  if (count === 2) return '2';
  if (count <= 4) return '4';
  if (count <= 6) return '6';
  if (count <= 9) return '9';
  return 'custom';
}

export function createAnalysisWallLayout(
  preset: AnalysisWallPreset = '4',
  customCount = 4,
  existingTiles: AnalysisWallTile[] = [],
  globalMode: VideoDisplayMode = 'analyzed',
  maxConcurrentPlaying = DEFAULT_MAX_CONCURRENT_PLAYING,
): AnalysisWallState {
  const target = tileCountForAnalysisPreset(preset, customCount);
  const columns = columnsForAnalysisPreset(preset, target);
  const tiles: AnalysisWallTile[] = [];
  for (let i = 0; i < target; i += 1) {
    const prev = existingTiles[i];
    tiles.push({
      slotId: `aw-slot-${i + 1}`,
      slotIndex: i + 1,
      jobId: prev ? prev.jobId : null,
      modeOverride: prev ? prev.modeOverride : null,
    });
  }
  return {
    preset,
    columns,
    globalMode,
    maxConcurrentPlaying: Math.max(1, Math.min(9, Math.floor(maxConcurrentPlaying))),
    tiles,
  };
}

export function populateWallFromJobs(
  current: AnalysisWallState,
  jobIds: string[],
  autoPickPreset = true,
): AnalysisWallState {
  const unique = Array.from(new Set(jobIds.filter((id) => typeof id === 'string' && id.trim().length > 0))).slice(
    0,
    MAX_ANALYSIS_WALL_TILES,
  );
  const preset = autoPickPreset ? recommendedAnalysisPresetForCount(Math.max(1, unique.length)) : current.preset;
  const target = tileCountForAnalysisPreset(preset, Math.max(unique.length, current.tiles.length));
  const columns = columnsForAnalysisPreset(preset, target);

  const tiles: AnalysisWallTile[] = [];
  for (let i = 0; i < target; i += 1) {
    tiles.push({
      slotId: `aw-slot-${i + 1}`,
      slotIndex: i + 1,
      jobId: unique[i] ?? null,
      modeOverride: null,
    });
  }

  return {
    ...current,
    preset,
    columns,
    tiles,
  };
}

export function assignJobToSlot(
  state: AnalysisWallState,
  slotId: string,
  jobId: string | null,
): AnalysisWallState {
  const tiles = state.tiles.map((t) => {
    if (t.slotId === slotId) {
      return { ...t, jobId, modeOverride: null };
    }
    if (jobId !== null && t.jobId === jobId) {
      return { ...t, jobId: null, modeOverride: null };
    }
    return t;
  });
  return { ...state, tiles };
}

export function swapWallSlots(
  state: AnalysisWallState,
  fromIndex: number,
  toIndex: number,
): AnalysisWallState {
  if (
    fromIndex < 0 ||
    toIndex < 0 ||
    fromIndex >= state.tiles.length ||
    toIndex >= state.tiles.length ||
    fromIndex === toIndex
  ) {
    return state;
  }
  const nextTiles = state.tiles.map((t) => ({ ...t }));
  const aJob = nextTiles[fromIndex].jobId;
  const aMode = nextTiles[fromIndex].modeOverride;
  nextTiles[fromIndex].jobId = nextTiles[toIndex].jobId;
  nextTiles[fromIndex].modeOverride = nextTiles[toIndex].modeOverride;
  nextTiles[toIndex].jobId = aJob;
  nextTiles[toIndex].modeOverride = aMode;
  return { ...state, tiles: nextTiles };
}

export function setGlobalVideoMode(
  state: AnalysisWallState,
  mode: VideoDisplayMode,
  clearPerTileOverrides = true,
): AnalysisWallState {
  return {
    ...state,
    globalMode: mode,
    tiles: clearPerTileOverrides
      ? state.tiles.map((t) => ({ ...t, modeOverride: null }))
      : state.tiles,
  };
}

export function toggleTileModeOverride(
  state: AnalysisWallState,
  slotId: string,
): AnalysisWallState {
  return {
    ...state,
    tiles: state.tiles.map((t) => {
      if (t.slotId !== slotId) return t;
      const effective = t.modeOverride ?? state.globalMode;
      const flipped: VideoDisplayMode = effective === 'analyzed' ? 'original' : 'analyzed';
      return {
        ...t,
        modeOverride: flipped === state.globalMode ? null : flipped,
      };
    }),
  };
}

/**
 * Resolve the actual video mode for a single slot while guaranteeing strict slot identity
 * and honest fallback if an annotated video file is not available.
 */
export function resolveEffectiveTileMode(
  globalMode: VideoDisplayMode,
  tileOverride: VideoDisplayMode | null,
  annotatedAvailable: boolean,
): { mode: VideoDisplayMode; fallbackApplied: boolean } {
  const desired = tileOverride ?? globalMode;
  if (desired === 'analyzed' && !annotatedAvailable) {
    return { mode: 'original', fallbackApplied: true };
  }
  return { mode: desired, fallbackApplied: false };
}

/**
 * Enforce the CPU-safe simultaneous playback cap using FIFO/LRU eviction.
 * Returns the updated active playing slot order and any slot IDs that should pause.
 */
export function enforcePlaybackConcurrency(
  currentlyPlayingOrder: string[],
  requestedSlotId: string,
  maxConcurrent: number,
): { nextPlaying: string[]; evictedSlotIds: string[] } {
  const cap = Math.max(1, Math.min(9, Math.floor(maxConcurrent || DEFAULT_MAX_CONCURRENT_PLAYING)));
  const withoutReq = currentlyPlayingOrder.filter((id) => id !== requestedSlotId);
  const next = [...withoutReq, requestedSlotId];
  if (next.length <= cap) {
    return { nextPlaying: next, evictedSlotIds: [] };
  }
  const excess = next.length - cap;
  return {
    nextPlaying: next.slice(excess),
    evictedSlotIds: next.slice(0, excess),
  };
}

/* -------------------------------------------------------------------------- */
/* Per-User Saved Investigation Wall Sets (Non-Sensitive IDs Only)            */
/* -------------------------------------------------------------------------- */

function wallSetsStorageKey(userId: string): string {
  return `vimas_analysis_wall_sets:${userId || 'anonymous'}`;
}

export function loadSavedAnalysisWallSets(
  storage: StorageLike | null,
  userId: string,
): SavedAnalysisWallSet[] {
  if (!storage) return [];
  try {
    const raw = storage.getItem(wallSetsStorageKey(userId));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (x): x is SavedAnalysisWallSet =>
        Boolean(
          x &&
            typeof x === 'object' &&
            x.schemaVersion === ANALYSIS_WALL_SCHEMA_VERSION &&
            typeof x.id === 'string' &&
            typeof x.name === 'string' &&
            Array.isArray(x.jobIds),
        ),
    );
  } catch {
    return [];
  }
}

export function saveAnalysisWallSet(
  storage: StorageLike | null,
  userId: string,
  name: string,
  state: AnalysisWallState,
): SavedAnalysisWallSet[] {
  const existing = loadSavedAnalysisWallSets(storage, userId);
  const cleanName = name.trim().slice(0, 80) || 'Investigation Wall';
  const id = `awset-${cleanName.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`;
  const entry: SavedAnalysisWallSet = {
    schemaVersion: ANALYSIS_WALL_SCHEMA_VERSION,
    id,
    name: cleanName,
    preset: state.preset,
    globalMode: state.globalMode,
    jobIds: state.tiles.map((t) => t.jobId),
    savedAt: new Date().toISOString(),
  };
  const next = [entry, ...existing.filter((e) => e.id !== id)].slice(0, 16);
  if (storage) {
    try {
      storage.setItem(wallSetsStorageKey(userId), JSON.stringify(next));
    } catch {
      // ignore quota errors
    }
  }
  return next;
}

export function deleteAnalysisWallSet(
  storage: StorageLike | null,
  userId: string,
  setId: string,
): SavedAnalysisWallSet[] {
  const next = loadSavedAnalysisWallSets(storage, userId).filter((e) => e.id !== setId);
  if (storage) {
    try {
      storage.setItem(wallSetsStorageKey(userId), JSON.stringify(next));
    } catch {
      // ignore
    }
  }
  return next;
}
