/**
 * F04 Frontend Unit Tests (Node 22 built-in test runner, zero extra dependencies).
 *
 * Covers:
 * 1. Presets 1/4/6/9 and custom tile count bounds (1..16).
 * 2. Add/remove camera, deduplication, resize clamping, and reorder preserving tile identity.
 * 3. Per-user layout save/restore, schema-version validation, and archived/deleted camera pruning.
 * 4. Shared stream subscription coordinator (wall + sidebar sharing, cap=4, focus priority,
 *    resize stability, sidebar collapse safety, and route-exit releaseAll cleanup).
 */

import test from 'node:test';
import assert from 'node:assert/strict';

import {
  MAX_LOGICAL_TILES,
  MAX_ROW_SPAN,
  WALL_LAYOUT_SCHEMA_VERSION,
  addCameraToFirstOpenTile,
  applyPresetToLayout,
  assignCameraToTile,
  clampTileCount,
  createDefaultLayout,
  deletePersonalLayout,
  loadSavedLayouts,
  reconcileLayoutWithInventory,
  removeTileCamera,
  reorderTiles,
  resizeTile,
  savePersonalLayout,
  type StorageLike,
} from '../src/services/wallLayout.ts';

import {
  StreamSubscriptionCoordinator,
  computeStreamAllocationPlan,
  type StreamAllocationCandidate,
} from '../src/services/streamCoordinator.ts';

class MemoryStorage implements StorageLike {
  private map = new Map<string, string>();
  getItem(key: string): string | null {
    return this.map.get(key) ?? null;
  }
  setItem(key: string, value: string): void {
    this.map.set(key, value);
  }
  removeItem(key: string): void {
    this.map.delete(key);
  }
}

test('F04 layout presets 1/4/6/9 and custom bounds (1..16)', () => {
  assert.equal(createDefaultLayout('1').tiles.length, 1);
  assert.equal(createDefaultLayout('1').columns, 1);
  assert.equal(createDefaultLayout('4').tiles.length, 4);
  assert.equal(createDefaultLayout('4').columns, 2);
  assert.equal(createDefaultLayout('6').tiles.length, 6);
  assert.equal(createDefaultLayout('6').columns, 3);
  assert.equal(createDefaultLayout('9').tiles.length, 9);
  assert.equal(createDefaultLayout('9').columns, 3);

  assert.equal(clampTileCount(0), 1);
  assert.equal(clampTileCount(-5), 1);
  assert.equal(clampTileCount(25), MAX_LOGICAL_TILES);
  assert.equal(createDefaultLayout('custom', 12).tiles.length, 12);
  assert.equal(createDefaultLayout('custom', 12).columns, 4);
});

test('F04 tile assign, add/remove, resize clamping, and reorder preserve stable tileId', () => {
  let layout = createDefaultLayout('4');
  layout = assignCameraToTile(layout, 'tile-1', 'cam-a', 'substream');
  layout = assignCameraToTile(layout, 'tile-2', 'cam-b', 'main');

  // Assigning cam-a to tile-3 moves it cleanly without duplicating cam-a
  layout = assignCameraToTile(layout, 'tile-3', 'cam-a', 'substream');
  assert.equal(layout.tiles.find((t) => t.tileId === 'tile-1')?.cameraInventoryId, null);
  assert.equal(layout.tiles.find((t) => t.tileId === 'tile-3')?.cameraInventoryId, 'cam-a');

  // Resize clamps to valid [1..columns] and [1..MAX_ROW_SPAN] (never 0 or negative!)
  layout = resizeTile(layout, 'tile-2', 99, 99);
  assert.equal(layout.tiles.find((t) => t.tileId === 'tile-2')?.colSpan, 2);
  assert.equal(layout.tiles.find((t) => t.tileId === 'tile-2')?.rowSpan, MAX_ROW_SPAN);

  layout = resizeTile(layout, 'tile-2', -3, 0);
  assert.equal(layout.tiles.find((t) => t.tileId === 'tile-2')?.colSpan, 1);
  assert.equal(layout.tiles.find((t) => t.tileId === 'tile-2')?.rowSpan, 1);

  // Reorder moves tile-2 to index 0 keeping its tileId and cameraInventoryId intact
  const idx2 = layout.tiles.findIndex((t) => t.tileId === 'tile-2');
  layout = reorderTiles(layout, idx2, 0);
  assert.equal(layout.tiles[0].tileId, 'tile-2');
  assert.equal(layout.tiles[0].cameraInventoryId, 'cam-b');

  // Switching preset preserves assigned tiles and clamps oversized spans
  layout = resizeTile(layout, 'tile-2', 2, 2);
  layout = applyPresetToLayout(layout, '1');
  assert.equal(layout.tiles.length, 1);
  assert.equal(layout.tiles[0].colSpan, 1);
  assert.equal(layout.tiles[0].cameraInventoryId, 'cam-b');

  // Add camera expands custom layout when full, up to MAX_LOGICAL_TILES
  const added = addCameraToFirstOpenTile(layout, 'cam-c', 'substream');
  assert.equal(added.alreadyPresent, false);
  assert.equal(added.layout.tiles.length, 2);

  // Remove camera clears slot cleanly
  const cleared = removeTileCamera(added.layout, added.targetTileId);
  assert.equal(cleared.tiles.find((t) => t.tileId === added.targetTileId)?.cameraInventoryId, null);
});

test('F04 personal layout save/restore validates schema version, user scope, and prunes archived cameras', () => {
  const storage = new MemoryStorage();
  let layout = createDefaultLayout('4');
  layout = assignCameraToTile(layout, 'tile-1', 'cam-live-1', 'substream');
  layout = assignCameraToTile(layout, 'tile-2', 'cam-archived-2', 'main');

  const saved = savePersonalLayout(storage, 'user-1', 'Dock Ops', layout);
  assert.equal(saved.length, 1);
  assert.equal(saved[0].schemaVersion, WALL_LAYOUT_SCHEMA_VERSION);

  // Isolated per user: user-2 cannot see user-1 personal layouts
  assert.equal(loadSavedLayouts(storage, 'user-2').length, 0);

  // Corrupt or outdated schema entries are safely ignored
  storage.setItem(
    'vimas_f04_wall_layouts:user-legacy',
    JSON.stringify([{ schemaVersion: 'old.v0', id: 'x', name: 'Old', layout }]),
  );
  assert.equal(loadSavedLayouts(storage, 'user-legacy').length, 0);

  // Reconciling restored layout clears deleted/archived camera gracefully
  const restored = loadSavedLayouts(storage, 'user-1')[0].layout;
  const { layout: reconciled, missingCameraIds } = reconcileLayoutWithInventory(
    restored,
    new Set(['cam-live-1']),
  );
  assert.deepEqual(missingCameraIds, ['cam-archived-2']);
  assert.equal(reconciled.tiles[0].cameraInventoryId, 'cam-live-1');
  assert.equal(reconciled.tiles[1].cameraInventoryId, null);

  // Delete personal layout
  assert.equal(deletePersonalLayout(storage, 'user-1', saved[0].id).length, 0);
});

test('F04 stream allocation enforces maxActiveStreams=4 across 9 tiles, prioritizes focus, and shares wall+sidebar', () => {
  const candidates: StreamAllocationCandidate[] = [];
  for (let i = 1; i <= 9; i += 1) {
    candidates.push({
      cameraInventoryId: `cam-${i}`,
      profile: 'substream',
      consumerId: `wall:tile-${i}`,
      priority: i === 7 ? 'focus' : 'wall',
      previewAvailable: true,
      userActivated: true,
      userPaused: false,
      connectionState: 'ONLINE',
    });
  }
  // Priority sidebar also references cam-7 (already in wall) -> MUST share, not count twice!
  candidates.push({
    cameraInventoryId: 'cam-7',
    profile: 'substream',
    consumerId: 'sidebar:evt-7',
    priority: 'sidebar',
    previewAvailable: true,
    userActivated: true,
    userPaused: false,
    connectionState: 'ONLINE',
  });

  const plan = computeStreamAllocationPlan(candidates, 4);
  assert.equal(plan.activeSessionKeys.length, 4);
  assert.equal(plan.capReached, true);
  // Focused cam-7 wins slot #1 and shares with sidebar
  assert.equal(plan.tileStates['wall:tile-7'], 'STREAMING');
  assert.equal(plan.tileStates['sidebar:evt-7'], 'STREAMING');
  assert.deepEqual(plan.sharedSubscribers['cam-7:substream'], ['wall:tile-7', 'sidebar:evt-7']);
  // Remaining 5 tiles get truthful PAUSED_RESOURCE_LIMIT state
  const capped = Object.values(plan.tileStates).filter((s) => s === 'PAUSED_RESOURCE_LIMIT');
  assert.equal(capped.length, 5);
});

test('F04 StreamSubscriptionCoordinator shares refs, resists sidebar collapse, and cleans up on route exit', () => {
  const coord = new StreamSubscriptionCoordinator(4);

  const wallSub = coord.subscribe('wall:tile-1', 'cam-1', 'substream');
  assert.equal(wallSub.granted, true);
  assert.equal(wallSub.needsBackendStart, true);

  // Sidebar subscribes to same camera/profile -> zero duplicate backend start!
  const sideSub = coord.subscribe('sidebar:evt-1', 'cam-1', 'substream');
  assert.equal(sideSub.granted, true);
  assert.equal(sideSub.needsBackendStart, false);
  assert.equal(coord.refCountFor('cam-1', 'substream'), 2);

  // Collapsing sidebar releases only sidebar ref; wall stream stays active
  const releasedSidebar = coord.releaseConsumer('sidebar:evt-1');
  assert.equal(releasedSidebar.length, 0);
  assert.equal(coord.refCountFor('cam-1', 'substream'), 1);

  // Fill remaining 3 slots (total 4)
  assert.equal(coord.subscribe('wall:tile-2', 'cam-2', 'substream').granted, true);
  assert.equal(coord.subscribe('wall:tile-3', 'cam-3', 'substream').granted, true);
  assert.equal(coord.subscribe('wall:tile-4', 'cam-4', 'substream').granted, true);
  // 5th distinct camera rejected by cap
  assert.equal(coord.subscribe('wall:tile-5', 'cam-5', 'substream').granted, false);

  // Navigating away releases all 4 active UI-owned streams cleanly
  const allReleased = coord.releaseAll();
  assert.equal(allReleased.length, 4);
  assert.equal(coord.activeSessionCount(), 0);
});
