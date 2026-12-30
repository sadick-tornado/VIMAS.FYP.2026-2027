import assert from 'node:assert/strict';
import test from 'node:test';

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
} from '../src/services/analysisWallLayout.ts';
import type { StorageLike } from '../src/services/wallLayout.ts';
import { translateText } from '../src/services/i18n.ts';

function createMemoryStorage(): StorageLike {
  const store = new Map<string, string>();
  return {
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => {
      store.set(k, v);
    },
    removeItem: (k) => {
      store.delete(k);
    },
  };
}

test('createAnalysisWallLayout supports 1/2/4/6/9 presets and clamps custom tile counts', () => {
  const p1 = createAnalysisWallLayout('1');
  assert.equal(p1.tiles.length, 1);
  assert.equal(p1.columns, 1);

  const p2 = createAnalysisWallLayout('2');
  assert.equal(p2.tiles.length, 2);
  assert.equal(p2.columns, 2);

  const p4 = createAnalysisWallLayout('4');
  assert.equal(p4.tiles.length, 4);
  assert.equal(p4.columns, 2);
  assert.equal(p4.globalMode, 'analyzed');
  assert.equal(p4.maxConcurrentPlaying, DEFAULT_MAX_CONCURRENT_PLAYING);

  const p6 = createAnalysisWallLayout('6');
  assert.equal(p6.tiles.length, 6);
  assert.equal(p6.columns, 3);

  const p9 = createAnalysisWallLayout('9');
  assert.equal(p9.tiles.length, 9);
  assert.equal(p9.columns, 3);

  const customHigh = createAnalysisWallLayout('custom', 99);
  assert.equal(customHigh.tiles.length, MAX_ANALYSIS_WALL_TILES);
  assert.equal(customHigh.columns, 4);

  const customLow = createAnalysisWallLayout('custom', 0);
  assert.equal(customLow.tiles.length, 1);
  assert.equal(customLow.columns, 1);
});

test('strict slot-locked mode switching keeps Box k bound to identical jobId with honest fallback', () => {
  const base = populateWallFromJobs(createAnalysisWallLayout('4'), ['job-a', 'job-b', 'job-c']);
  assert.deepEqual(
    base.tiles.map((t) => [t.slotIndex, t.jobId]),
    [
      [1, 'job-a'],
      [2, 'job-b'],
      [3, 'job-c'],
      [4, null],
    ],
  );

  // Global switch to Original preserves exact Box 1..4 jobId bindings
  const origWall = setGlobalVideoMode(base, 'original');
  assert.equal(origWall.globalMode, 'original');
  assert.deepEqual(
    origWall.tiles.map((t) => [t.slotIndex, t.jobId]),
    [
      [1, 'job-a'],
      [2, 'job-b'],
      [3, 'job-c'],
      [4, null],
    ],
  );

  // Per-tile override flips Box 1 back to Analyzed without affecting Box 2
  const overridden = toggleTileModeOverride(origWall, origWall.tiles[0].slotId);
  assert.equal(overridden.tiles[0].jobId, 'job-a');
  assert.equal(overridden.tiles[0].modeOverride, 'analyzed');
  assert.deepEqual(
    resolveEffectiveTileMode(overridden.globalMode, overridden.tiles[0].modeOverride, true),
    { mode: 'analyzed', fallbackApplied: false },
  );
  assert.deepEqual(
    resolveEffectiveTileMode(overridden.globalMode, overridden.tiles[1].modeOverride, true),
    { mode: 'original', fallbackApplied: false },
  );

  // Honest fallback when annotated video does not exist on disk
  assert.deepEqual(resolveEffectiveTileMode('analyzed', null, false), {
    mode: 'original',
    fallbackApplied: true,
  });
});

test('swapWallSlots and assignJobToSlot preserve slotIndex numbering while swapping jobs cleanly', () => {
  const populated = populateWallFromJobs(createAnalysisWallLayout('4'), ['job-1', 'job-2', 'job-3']);
  const swapped = swapWallSlots(populated, 0, 2);

  assert.deepEqual(
    swapped.tiles.map((t) => [t.slotIndex, t.jobId]),
    [
      [1, 'job-3'],
      [2, 'job-2'],
      [3, 'job-1'],
      [4, null],
    ],
  );

  const reassigned = assignJobToSlot(swapped, swapped.tiles[3].slotId, 'job-4');
  assert.equal(reassigned.tiles[3].jobId, 'job-4');
});

test('enforcePlaybackConcurrency applies LRU eviction when exceeding CPU playback cap', () => {
  const r1 = enforcePlaybackConcurrency(['s1', 's2', 's3', 's4'], 's5', 4);
  assert.deepEqual(r1.nextPlaying, ['s2', 's3', 's4', 's5']);
  assert.deepEqual(r1.evictedSlotIds, ['s1']);

  // Activating an already-playing slot promotes it without evicting anything
  const r2 = enforcePlaybackConcurrency(['s2', 's3', 's4', 's5'], 's2', 4);
  assert.deepEqual(r2.nextPlaying, ['s3', 's4', 's5', 's2']);
  assert.deepEqual(r2.evictedSlotIds, []);
});

test('saved analysis wall sets persist per user and delete cleanly', () => {
  const storage = createMemoryStorage();
  const state = populateWallFromJobs(createAnalysisWallLayout('4'), ['job-10', 'job-20']);

  const savedList = saveAnalysisWallSet(storage, 'user-a', 'Gate Fire Investigation', state);
  assert.equal(savedList.length, 1);
  assert.equal(savedList[0].name, 'Gate Fire Investigation');
  assert.deepEqual(savedList[0].jobIds, ['job-10', 'job-20']);

  // Isolated by userId
  assert.equal(loadSavedAnalysisWallSets(storage, 'user-b').length, 0);
  const loaded = loadSavedAnalysisWallSets(storage, 'user-a');
  assert.equal(loaded.length, 1);
  assert.equal(loaded[0].id, savedList[0].id);

  const afterDelete = deleteAnalysisWallSet(storage, 'user-a', savedList[0].id);
  assert.equal(afterDelete.length, 0);
  assert.equal(loadSavedAnalysisWallSets(storage, 'user-a').length, 0);
});

test('Kiswahili i18n translates Multi-Video Analysis Wall labels and dynamic badges', () => {
  assert.equal(translateText('Multi-Video Wall', 'sw'), 'Ukuta wa Video Nyingi');
  assert.equal(translateText('Analyzed Videos', 'sw'), 'Video Zilizochambuliwa');
  assert.equal(translateText('Original Videos', 'sw'), 'Video Asili');
  assert.equal(translateText('Jump All to First Match', 'sw'), 'Ruka Zote kwa Mechi ya Kwanza');
  assert.equal(translateText('Open in Analysis Wall (3)', 'sw'), 'Fungua kwenye Ukuta wa Uchambuzi (3)');
  assert.equal(translateText('Box 2', 'sw'), 'Kisanduku 2');
  assert.equal(translateText('Matching Videos (5)', 'sw'), 'Video Zinazolingana (5)');
});
