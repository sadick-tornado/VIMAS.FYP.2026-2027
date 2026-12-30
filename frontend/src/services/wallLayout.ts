/**
 * F04 — Deterministic Multi-Camera Wall layout engine & versioned personal layout persistence.
 *
 * Strictly stores non-sensitive UI layout state only (layout ID, preset, grid dimensions,
 * cameraInventoryId references, spans, and stream profile preference). Never stores
 * credentials, preview tokens, or raw RTSP URIs.
 */

export const WALL_LAYOUT_SCHEMA_VERSION = 'vimas.f04.wall_layout.v1';
export const MAX_LOGICAL_TILES = 16;
export const MIN_LOGICAL_TILES = 1;
export const MAX_ROW_SPAN = 3;

export type LayoutPresetKey = '1' | '4' | '6' | '9' | 'custom';
export type StreamProfileName = 'substream' | 'main';

export interface PinnedWallVideo {
  jobId: string;
  title: string;
  eventId?: string | null;
  seekSeconds?: number;
  severity?: string | null;
}

export interface WallTileConfig {
  tileId: string;
  cameraInventoryId: string | null;
  pinnedVideo?: PinnedWallVideo | null;
  colSpan: number;
  rowSpan: number;
  preferredProfile: StreamProfileName;
}

export interface WallLayoutState {
  schemaVersion: typeof WALL_LAYOUT_SCHEMA_VERSION;
  id: string;
  name: string;
  preset: LayoutPresetKey;
  columns: number;
  tiles: WallTileConfig[];
  sidebarOpen: boolean;
  updatedAt: string;
}

export interface SavedWallLayoutEntry {
  schemaVersion: typeof WALL_LAYOUT_SCHEMA_VERSION;
  id: string;
  name: string;
  layout: WallLayoutState;
}

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

export function clampTileCount(count: number): number {
  const n = Math.floor(Number(count) || 1);
  return Math.max(MIN_LOGICAL_TILES, Math.min(MAX_LOGICAL_TILES, n));
}

export function columnsForPreset(preset: LayoutPresetKey, tileCount: number): number {
  switch (preset) {
    case '1':
      return 1;
    case '4':
      return 2;
    case '6':
      return 3;
    case '9':
      return 3;
    case 'custom':
    default: {
      const n = clampTileCount(tileCount);
      if (n <= 1) return 1;
      if (n <= 4) return 2;
      if (n <= 9) return 3;
      return 4;
    }
  }
}

export function tileCountForPreset(preset: LayoutPresetKey, customCount = 4): number {
  switch (preset) {
    case '1':
      return 1;
    case '4':
      return 4;
    case '6':
      return 6;
    case '9':
      return 9;
    case 'custom':
    default:
      return clampTileCount(customCount);
  }
}

export function createDefaultLayout(
  preset: LayoutPresetKey = '4',
  customCount = 4,
  existingTiles: WallTileConfig[] = [],
): WallLayoutState {
  const targetCount = tileCountForPreset(preset, customCount);
  const columns = columnsForPreset(preset, targetCount);
  const tiles: WallTileConfig[] = [];

  for (let i = 0; i < targetCount; i += 1) {
    const prev = existingTiles[i];
    if (prev) {
      tiles.push({
        tileId: prev.tileId,
        cameraInventoryId: prev.cameraInventoryId,
        pinnedVideo: prev.pinnedVideo ?? null,
        colSpan: Math.max(1, Math.min(columns, prev.colSpan)),
        rowSpan: Math.max(1, Math.min(MAX_ROW_SPAN, prev.rowSpan)),
        preferredProfile: prev.preferredProfile === 'main' ? 'main' : 'substream',
      });
    } else {
      tiles.push({
        tileId: `tile-${i + 1}`,
        cameraInventoryId: null,
        pinnedVideo: null,
        colSpan: 1,
        rowSpan: 1,
        preferredProfile: 'substream',
      });
    }
  }

  return {
    schemaVersion: WALL_LAYOUT_SCHEMA_VERSION,
    id: `layout-${preset}`,
    name: preset === 'custom' ? `Custom (${targetCount} tiles)` : `${preset}-View Grid`,
    preset,
    columns,
    tiles,
    sidebarOpen: true,
    updatedAt: new Date().toISOString(),
  };
}

export function applyPresetToLayout(
  current: WallLayoutState,
  preset: LayoutPresetKey,
  customCount?: number,
): WallLayoutState {
  const next = createDefaultLayout(preset, customCount ?? current.tiles.length, current.tiles);
  return {
    ...next,
    sidebarOpen: current.sidebarOpen,
  };
}

export function assignCameraToTile(
  layout: WallLayoutState,
  tileId: string,
  cameraInventoryId: string | null,
  preferredProfile: StreamProfileName = 'substream',
): WallLayoutState {
  // Prevent duplicate assignment of the same camera across two tiles unless replacing explicitly
  const tiles = layout.tiles.map((t) => {
    if (t.tileId === tileId) {
      return {
        ...t,
        cameraInventoryId,
        pinnedVideo: cameraInventoryId !== null ? null : (t.pinnedVideo ?? null),
        preferredProfile,
      };
    }
    if (cameraInventoryId !== null && t.cameraInventoryId === cameraInventoryId) {
      return { ...t, cameraInventoryId: null };
    }
    return t;
  });
  return { ...layout, tiles, updatedAt: new Date().toISOString() };
}

export function assignVideoToTile(
  layout: WallLayoutState,
  tileId: string,
  pinnedVideo: PinnedWallVideo | null,
): WallLayoutState {
  const tiles = layout.tiles.map((t) => {
    if (t.tileId === tileId) {
      return {
        ...t,
        cameraInventoryId: pinnedVideo ? null : t.cameraInventoryId,
        pinnedVideo,
      };
    }
    if (pinnedVideo && t.pinnedVideo?.jobId === pinnedVideo.jobId && t.pinnedVideo?.eventId === pinnedVideo.eventId) {
      return { ...t, pinnedVideo: null };
    }
    return t;
  });
  return { ...layout, tiles, updatedAt: new Date().toISOString() };
}

export function addVideoToFirstOpenTile(
  layout: WallLayoutState,
  pinnedVideo: PinnedWallVideo,
): { layout: WallLayoutState; targetTileId: string; alreadyPresent: boolean } {
  const existing = layout.tiles.find(
    (t) => t.pinnedVideo?.jobId === pinnedVideo.jobId && t.pinnedVideo?.eventId === pinnedVideo.eventId,
  );
  if (existing) {
    return { layout, targetTileId: existing.tileId, alreadyPresent: true };
  }
  const empty = layout.tiles.find((t) => !t.cameraInventoryId && !t.pinnedVideo);
  if (empty) {
    return {
      layout: assignVideoToTile(layout, empty.tileId, pinnedVideo),
      targetTileId: empty.tileId,
      alreadyPresent: false,
    };
  }
  const last = layout.tiles[layout.tiles.length - 1];
  return {
    layout: assignVideoToTile(layout, last.tileId, pinnedVideo),
    targetTileId: last.tileId,
    alreadyPresent: false,
  };
}

export function addCameraToFirstOpenTile(
  layout: WallLayoutState,
  cameraInventoryId: string,
  preferredProfile: StreamProfileName = 'substream',
): { layout: WallLayoutState; targetTileId: string; alreadyPresent: boolean } {
  const existing = layout.tiles.find((t) => t.cameraInventoryId === cameraInventoryId);
  if (existing) {
    return { layout, targetTileId: existing.tileId, alreadyPresent: true };
  }
  const empty = layout.tiles.find((t) => t.cameraInventoryId === null);
  if (empty) {
    return {
      layout: assignCameraToTile(layout, empty.tileId, cameraInventoryId, preferredProfile),
      targetTileId: empty.tileId,
      alreadyPresent: false,
    };
  }
  if (layout.tiles.length < MAX_LOGICAL_TILES) {
    const newTileId = `tile-${Date.now()}-${layout.tiles.length + 1}`;
    const newTiles: WallTileConfig[] = [
      ...layout.tiles,
      {
        tileId: newTileId,
        cameraInventoryId,
        colSpan: 1,
        rowSpan: 1,
        preferredProfile,
      },
    ];
    const columns = columnsForPreset('custom', newTiles.length);
    return {
      layout: {
        ...layout,
        preset: 'custom',
        columns,
        tiles: newTiles,
        updatedAt: new Date().toISOString(),
      },
      targetTileId: newTileId,
      alreadyPresent: false,
    };
  }
  // At max 16 tiles with all occupied: replace the last tile deterministically
  const last = layout.tiles[layout.tiles.length - 1];
  return {
    layout: assignCameraToTile(layout, last.tileId, cameraInventoryId, preferredProfile),
    targetTileId: last.tileId,
    alreadyPresent: false,
  };
}

export function resizeTile(
  layout: WallLayoutState,
  tileId: string,
  colSpan: number,
  rowSpan: number,
): WallLayoutState {
  const clampedCol = Math.max(1, Math.min(layout.columns, Math.round(colSpan)));
  const clampedRow = Math.max(1, Math.min(MAX_ROW_SPAN, Math.round(rowSpan)));
  const tiles = layout.tiles.map((t) =>
    t.tileId === tileId ? { ...t, colSpan: clampedCol, rowSpan: clampedRow } : t,
  );
  return { ...layout, tiles, updatedAt: new Date().toISOString() };
}

export function reorderTiles(
  layout: WallLayoutState,
  fromIndex: number,
  toIndex: number,
): WallLayoutState {
  if (
    fromIndex < 0 ||
    toIndex < 0 ||
    fromIndex >= layout.tiles.length ||
    toIndex >= layout.tiles.length ||
    fromIndex === toIndex
  ) {
    return layout;
  }
  const tiles = [...layout.tiles];
  const [moved] = tiles.splice(fromIndex, 1);
  tiles.splice(toIndex, 0, moved);
  return { ...layout, tiles, updatedAt: new Date().toISOString() };
}

export function removeTileCamera(layout: WallLayoutState, tileId: string): WallLayoutState {
  const tiles = layout.tiles.map((t) =>
    t.tileId === tileId ? { ...t, cameraInventoryId: null, pinnedVideo: null } : t,
  );
  return { ...layout, tiles, updatedAt: new Date().toISOString() };
}

export function reconcileLayoutWithInventory(
  layout: WallLayoutState,
  activeCameraIds: Set<string>,
): { layout: WallLayoutState; missingCameraIds: string[] } {
  const missing: string[] = [];
  const tiles = layout.tiles.map((t) => {
    if (t.cameraInventoryId && !activeCameraIds.has(t.cameraInventoryId)) {
      missing.push(t.cameraInventoryId);
      return { ...t, cameraInventoryId: null };
    }
    return t;
  });
  return {
    layout: missing.length > 0 ? { ...layout, tiles, updatedAt: new Date().toISOString() } : layout,
    missingCameraIds: missing,
  };
}

/* -------------------------------------------------------------------------- */
/* Versioned Per-User Persistence (Strictly Non-Sensitive Display State Only) */
/* -------------------------------------------------------------------------- */

function storageKey(userId: string): string {
  return `vimas_f04_wall_layouts:${userId || 'anonymous'}`;
}

export function sanitizeLayoutForStorage(raw: unknown): WallLayoutState | null {
  if (!raw || typeof raw !== 'object') return null;
  const obj = raw as Record<string, unknown>;
  if (obj.schemaVersion !== WALL_LAYOUT_SCHEMA_VERSION) return null;
  const preset = (['1', '4', '6', '9', 'custom'].includes(String(obj.preset))
    ? String(obj.preset)
    : '4') as LayoutPresetKey;
  if (!Array.isArray(obj.tiles) || obj.tiles.length === 0) return null;

  const sliced = obj.tiles.slice(0, MAX_LOGICAL_TILES);
  const columns = Math.max(
    1,
    Math.min(4, Math.floor(Number(obj.columns) || columnsForPreset(preset, sliced.length))),
  );
  const tiles: WallTileConfig[] = sliced.map((item, idx) => {
    const t = (item && typeof item === 'object' ? item : {}) as Record<string, unknown>;
    const rawPinned = t.pinnedVideo && typeof t.pinnedVideo === 'object'
      ? (t.pinnedVideo as Record<string, unknown>)
      : null;
    const pinnedVideo: PinnedWallVideo | null =
      rawPinned && typeof rawPinned.jobId === 'string' && rawPinned.jobId.trim()
        ? {
            jobId: rawPinned.jobId.slice(0, 64),
            title:
              typeof rawPinned.title === 'string' && rawPinned.title.trim()
                ? rawPinned.title.slice(0, 140)
                : 'Priority Video',
            eventId:
              typeof rawPinned.eventId === 'string' && rawPinned.eventId.trim()
                ? rawPinned.eventId.slice(0, 64)
                : null,
            seekSeconds:
              typeof rawPinned.seekSeconds === 'number' && Number.isFinite(rawPinned.seekSeconds) && rawPinned.seekSeconds >= 0
                ? rawPinned.seekSeconds
                : 0,
            severity:
              typeof rawPinned.severity === 'string' && rawPinned.severity.trim()
                ? rawPinned.severity.slice(0, 32)
                : null,
          }
        : null;
    const cameraInventoryId =
      typeof t.cameraInventoryId === 'string' && t.cameraInventoryId.trim()
        ? t.cameraInventoryId.slice(0, 64)
        : null;
    return {
      tileId: typeof t.tileId === 'string' && t.tileId.trim() ? t.tileId.slice(0, 64) : `tile-${idx + 1}`,
      cameraInventoryId,
      pinnedVideo: cameraInventoryId ? null : pinnedVideo,
      colSpan: Math.max(1, Math.min(columns, Math.floor(Number(t.colSpan) || 1))),
      rowSpan: Math.max(1, Math.min(MAX_ROW_SPAN, Math.floor(Number(t.rowSpan) || 1))),
      preferredProfile: t.preferredProfile === 'main' ? 'main' : 'substream',
    };
  });

  return {
    schemaVersion: WALL_LAYOUT_SCHEMA_VERSION,
    id: typeof obj.id === 'string' && obj.id.trim() ? obj.id.slice(0, 64) : `layout-${Date.now()}`,
    name: typeof obj.name === 'string' && obj.name.trim() ? obj.name.slice(0, 80) : 'Saved Layout',
    preset,
    columns,
    tiles,
    sidebarOpen: obj.sidebarOpen !== false,
    updatedAt: typeof obj.updatedAt === 'string' ? obj.updatedAt : new Date().toISOString(),
  };
}

export function loadSavedLayouts(storage: StorageLike | null, userId: string): SavedWallLayoutEntry[] {
  if (!storage) return [];
  try {
    const raw = storage.getItem(storageKey(userId));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const valid: SavedWallLayoutEntry[] = [];
    for (const item of parsed) {
      if (!item || typeof item !== 'object') continue;
      const entry = item as Record<string, unknown>;
      if (entry.schemaVersion !== WALL_LAYOUT_SCHEMA_VERSION) continue;
      const cleanLayout = sanitizeLayoutForStorage(entry.layout);
      if (!cleanLayout) continue;
      valid.push({
        schemaVersion: WALL_LAYOUT_SCHEMA_VERSION,
        id: typeof entry.id === 'string' && entry.id.trim() ? entry.id.slice(0, 64) : cleanLayout.id,
        name: typeof entry.name === 'string' && entry.name.trim() ? entry.name.slice(0, 80) : cleanLayout.name,
        layout: cleanLayout,
      });
    }
    return valid;
  } catch {
    return [];
  }
}

export function savePersonalLayout(
  storage: StorageLike | null,
  userId: string,
  name: string,
  layout: WallLayoutState,
): SavedWallLayoutEntry[] {
  const existing = loadSavedLayouts(storage, userId);
  const cleanName = name.trim().slice(0, 80) || 'Custom Layout';
  const id = `saved-${cleanName.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`;
  const cleanLayout = sanitizeLayoutForStorage({
    ...layout,
    id,
    name: cleanName,
    updatedAt: new Date().toISOString(),
  });
  if (!cleanLayout) return existing;

  const nextEntry: SavedWallLayoutEntry = {
    schemaVersion: WALL_LAYOUT_SCHEMA_VERSION,
    id,
    name: cleanName,
    layout: cleanLayout,
  };
  const filtered = existing.filter((e) => e.id !== id);
  const next = [nextEntry, ...filtered].slice(0, 12);
  if (storage) {
    try {
      storage.setItem(storageKey(userId), JSON.stringify(next));
    } catch {
      // ignore quota errors gracefully
    }
  }
  return next;
}

export function deletePersonalLayout(
  storage: StorageLike | null,
  userId: string,
  layoutId: string,
): SavedWallLayoutEntry[] {
  const next = loadSavedLayouts(storage, userId).filter((e) => e.id !== layoutId);
  if (storage) {
    try {
      storage.setItem(storageKey(userId), JSON.stringify(next));
    } catch {
      // ignore
    }
  }
  return next;
}

function activeLayoutKey(userId: string): string {
  return `vimas_f04_wall_active:${userId || 'anonymous'}`;
}

export function loadActiveWallLayout(
  storage: StorageLike | null,
  userId: string,
): WallLayoutState | null {
  if (!storage) return null;
  try {
    const raw = storage.getItem(activeLayoutKey(userId));
    if (!raw) return null;
    return sanitizeLayoutForStorage(JSON.parse(raw));
  } catch {
    return null;
  }
}

export function saveActiveWallLayout(
  storage: StorageLike | null,
  userId: string,
  layout: WallLayoutState,
): void {
  if (!storage) return;
  const clean = sanitizeLayoutForStorage(layout);
  if (!clean) return;
  try {
    storage.setItem(activeLayoutKey(userId), JSON.stringify(clean));
  } catch {
    // ignore storage quota errors
  }
}

export interface ImportedWallSlotInput {
  slot: number;
  camera_inventory_id?: string | null;
}

/**
 * Build a deterministic F04 WallLayoutState from Bulk Camera Import's relative placement plan.
 * Places cameras into their assigned relative positions (up to MAX_LOGICAL_TILES = 16).
 */
export function buildWallLayoutFromImportedSlots(
  slots: ImportedWallSlotInput[],
  recommendedPreset?: string,
  layoutName = 'Bulk Imported Cameras',
): WallLayoutState {
  const validSlots = slots
    .filter((s): s is { slot: number; camera_inventory_id: string } =>
      typeof s.camera_inventory_id === 'string' && s.camera_inventory_id.trim().length > 0,
    )
    .sort((a, b) => a.slot - b.slot)
    .slice(0, MAX_LOGICAL_TILES);

  const count = Math.max(1, validSlots.length);
  const presetCandidate = String(recommendedPreset ?? '');
  const preset: LayoutPresetKey = (['1', '4', '6', '9', 'custom'].includes(presetCandidate)
    ? presetCandidate
    : count <= 1
      ? '1'
      : count <= 4
        ? '4'
        : count <= 6
          ? '6'
          : count <= 9
            ? '9'
            : 'custom') as LayoutPresetKey;

  const base = createDefaultLayout(preset, count);
  const seen = new Set<string>();
  const tiles: WallTileConfig[] = base.tiles.map((tile, idx) => {
    const assigned = validSlots[idx];
    if (assigned && !seen.has(assigned.camera_inventory_id)) {
      seen.add(assigned.camera_inventory_id);
      return {
        ...tile,
        cameraInventoryId: assigned.camera_inventory_id,
        preferredProfile: 'substream',
      };
    }
    return tile;
  });

  return {
    ...base,
    id: `bulk-import-${Date.now()}`,
    name: layoutName.trim().slice(0, 80) || 'Bulk Imported Cameras',
    tiles,
    updatedAt: new Date().toISOString(),
  };
}
