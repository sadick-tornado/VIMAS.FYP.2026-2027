import assert from 'node:assert/strict';
import test from 'node:test';

import {
  formatOverlayTime,
  loadContextualOverlayEnabled,
  persistContextualOverlayEnabled,
  resolveOverlayLayoutGeometry,
  selectSynchronizedContextualWindow,
} from '../src/services/contextualOverlay.ts';
import type { ContextualFeedItem, ContextualSceneSnapshot } from '../src/services/api.ts';
import type { StorageLike } from '../src/services/wallLayout.ts';
import { translateText } from '../src/services/i18n.ts';

function memoryStorage(): StorageLike {
  const m = new Map<string, string>();
  return {
    getItem: (k) => m.get(k) ?? null,
    setItem: (k, v) => {
      m.set(k, v);
    },
    removeItem: (k) => {
      m.delete(k);
    },
  };
}

test('resolveOverlayLayoutGeometry assigns portrait black side-rails vs non-obstructive landscape mode', () => {
  // Portrait 9:16 video in wide modal stage -> left & right side rails inside empty black gutters
  const portraitModal = resolveOverlayLayoutGeometry({
    videoWidth: 576,
    videoHeight: 1024,
    stageWidth: 1120,
    stageHeight: 680,
  });
  assert.equal(portraitModal.mode, 'portrait-side-rails');
  assert.equal(portraitModal.isPortrait, true);
  assert.ok(portraitModal.sideGutterPx >= 136 && portraitModal.sideGutterPx <= 340);

  // Portrait video zoomed full-width (no empty black gutter left) -> graceful fallback to landscape overlay
  const portraitZoomed = resolveOverlayLayoutGeometry({
    videoWidth: 576,
    videoHeight: 1024,
    stageWidth: 800,
    stageHeight: 600,
    renderedVideoWidth: 740,
  });
  assert.equal(portraitZoomed.mode, 'landscape-overlay');

  // Landscape 16:9 video -> non-obstructive landscape overlay, zero side gutters
  const landscape = resolveOverlayLayoutGeometry({
    videoWidth: 1280,
    videoHeight: 720,
    stageWidth: 1120,
    stageHeight: 680,
  });
  assert.equal(landscape.mode, 'landscape-overlay');
  assert.equal(landscape.isPortrait, false);
  assert.equal(landscape.sideGutterPx, 0);
});

test('selectSynchronizedContextualWindow stays strictly synced forward & backward without future spoilers', () => {
  const items: ContextualFeedItem[] = [
    {
      id: 'ctx-1',
      timestamp_s: 0.0,
      end_timestamp_s: 2.0,
      category: 'summary',
      severity: 'neutral',
      channel: 'left',
      headline: 'Quiet opening scene',
      detail: 'No objects detected at frame start.',
      meta_label: '00:00.0',
    },
    {
      id: 'ctx-2',
      timestamp_s: 2.5,
      end_timestamp_s: 5.0,
      category: 'plate',
      severity: 'info',
      channel: 'right',
      headline: 'Plate T 123 ABC spotted',
      detail: 'White car read as T 123 ABC.',
      meta_label: '00:02.5',
    },
    {
      id: 'ctx-3',
      timestamp_s: 6.0,
      end_timestamp_s: 9.0,
      category: 'hazard',
      severity: 'critical',
      channel: 'right',
      headline: 'Smoke detected',
      detail: 'Smoke visible on the right with high confidence.',
      meta_label: '00:06.0',
    },
  ];

  const snapshots: ContextualSceneSnapshot[] = [
    { timestamp_s: 0.0, frame: 0, total_objects: 0, class_counts: {}, active_plates: [], hazard_active: false, summary: 'No active objects' },
    { timestamp_s: 2.5, frame: 75, total_objects: 1, class_counts: { car: 1 }, active_plates: ['T 123 ABC'], hazard_active: false, summary: '1 car' },
    { timestamp_s: 6.0, frame: 180, total_objects: 2, class_counts: { car: 1, smoke: 1 }, active_plates: [], hazard_active: true, summary: '1 car, 1 smoke' },
  ];

  // At t=1.0s: only ctx-1 reached; future plate & smoke MUST NOT appear
  const at1 = selectSynchronizedContextualWindow(items, snapshots, 1.0);
  assert.deepEqual(at1.visibleItems.map((x) => x.id), ['ctx-1']);
  assert.equal(at1.activeSnapshot?.summary, 'No active objects');
  assert.equal(at1.latestItemId, 'ctx-1');

  // At t=3.0s: ctx-1 (left) and ctx-2 (right) visible; smoke at 6.0s still hidden
  const at3 = selectSynchronizedContextualWindow(items, snapshots, 3.0);
  assert.deepEqual(at3.leftItems.map((x) => x.id), ['ctx-1']);
  assert.deepEqual(at3.rightItems.map((x) => x.id), ['ctx-2']);
  assert.equal(at3.activeSnapshot?.active_plates[0], 'T 123 ABC');
  assert.equal(at3.latestItemId, 'ctx-2');

  // At t=6.5s: all three visible oldest -> newest (so newest rises from bottom)
  const at65 = selectSynchronizedContextualWindow(items, snapshots, 6.5);
  assert.deepEqual(at65.visibleItems.map((x) => x.id), ['ctx-1', 'ctx-2', 'ctx-3']);
  assert.equal(at65.activeSnapshot?.hazard_active, true);
  assert.equal(at65.latestItemId, 'ctx-3');

  // Scrubbing backward to t=2.6s immediately hides ctx-3 again
  const back = selectSynchronizedContextualWindow(items, snapshots, 2.6);
  assert.deepEqual(back.visibleItems.map((x) => x.id), ['ctx-1', 'ctx-2']);
  assert.equal(back.activeSnapshot?.hazard_active, false);
});

test('toggle persistence, time formatting, and Kiswahili translations work cleanly', () => {
  const storage = memoryStorage();
  assert.equal(loadContextualOverlayEnabled(storage, true), true);
  persistContextualOverlayEnabled(storage, false);
  assert.equal(loadContextualOverlayEnabled(storage, true), false);
  persistContextualOverlayEnabled(storage, true);
  assert.equal(loadContextualOverlayEnabled(storage, false), true);

  assert.equal(formatOverlayTime(0), '00:00');
  assert.equal(formatOverlayTime(75.8), '01:15');
  assert.equal(translateText('Context Overlay: On', 'sw'), 'Maelezo ya Video: Imewashwa');
  assert.equal(translateText('Context Overlay: Off', 'sw'), 'Maelezo ya Video: Imezimwa');
  assert.equal(translateText('Scene Activity', 'sw'), 'Shughuli za Tukio');
});
