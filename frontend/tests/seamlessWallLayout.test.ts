import assert from 'node:assert/strict';
import test from 'node:test';

import {
  DEFAULT_ASPECT_RATIO,
  aspectRatioChangedSignificantly,
  classifyOrientation,
  computeFullscreenCoverageLayout,
  computeFullscreenUncroppedLayout,
  computeSeamlessWallRows,
  flattenSeamlessRowsToRects,
  resolveSafeAspectRatio,
} from '../src/services/seamlessWallLayout.ts';
import { resolveGlobalShortcut } from '../src/services/shortcuts.ts';
import { translateText } from '../src/services/i18n.ts';

test('resolveSafeAspectRatio and classifyOrientation handle landscape, portrait, square, and clamps', () => {
  assert.equal(classifyOrientation(16 / 9), 'landscape');
  assert.equal(classifyOrientation(9 / 16), 'portrait');
  assert.equal(classifyOrientation(1.0), 'square');

  assert.ok(Math.abs(resolveSafeAspectRatio(1920, 1080) - 16 / 9) < 0.001);
  assert.ok(Math.abs(resolveSafeAspectRatio(576, 1024) - 9 / 16) < 0.001);
  assert.equal(resolveSafeAspectRatio(null, null), DEFAULT_ASPECT_RATIO);
  // Clamps extreme pathological ratios safely
  assert.ok(resolveSafeAspectRatio(100, 10000) >= 0.42);
  assert.ok(resolveSafeAspectRatio(10000, 100) <= 2.6);
});

test('mixed 1 landscape + 8 portrait videos pack flush edge-to-edge with zero distortion or overflow', () => {
  const items = [
    { id: 'land-1', width: 1280, height: 720 },
    ...Array.from({ length: 8 }, (_, idx) => ({
      id: `port-${idx + 1}`,
      width: 576,
      height: 1024,
    })),
  ];

  const containerWidth = 1200;
  const result = computeSeamlessWallRows(items, containerWidth, {
    availableHeight: 720,
    gapPx: 0,
  });

  assert.equal(result.orientationCounts.landscape, 1);
  assert.equal(result.orientationCounts.portrait, 8);
  assert.ok(result.rows.length >= 2 && result.rows.length <= 3, `Expected 2-3 balanced rows, got ${result.rows.length}`);

  let placedCount = 0;
  for (const row of result.rows) {
    assert.ok(row.rowWidthPx <= containerWidth + 0.5, 'Row must never overflow containerWidth');
    if (row.justified) {
      const sumW = row.tiles.reduce((acc, t) => acc + t.widthPx, 0);
      assert.ok(Math.abs(sumW - containerWidth) < 0.5, `Justified row sum ${sumW} must equal ${containerWidth}`);
    }
    for (const tile of row.tiles) {
      placedCount += 1;
      const renderedRatio = tile.widthPx / tile.heightPx;
      assert.ok(
        Math.abs(renderedRatio - tile.aspectRatio) < 0.001,
        `Tile ${tile.id} aspect ratio distorted: ${renderedRatio} vs ${tile.aspectRatio}`,
      );
      assert.ok(tile.widthPx >= 100 && tile.heightPx >= 110, 'Tile should remain legible');
    }
  }
  assert.equal(placedCount, 9);
});

test('single portrait video clamps height safely without vertical overflow or aspect distortion', () => {
  const result = computeSeamlessWallRows(
    [{ id: 'single-portrait', width: 720, height: 1280 }],
    1280,
    { availableHeight: 680, gapPx: 0 },
  );

  assert.equal(result.rows.length, 1);
  const row = result.rows[0];
  assert.equal(row.justified, false);
  assert.ok(row.heightPx <= 680 + 0.5);
  const tile = row.tiles[0];
  assert.ok(Math.abs(tile.widthPx / tile.heightPx - 9 / 16) < 0.001);
  assert.ok(tile.widthPx < 1280);
});

test('dynamic orientation updates and edit-mode gaps preserve exact container bounds', () => {
  assert.equal(aspectRatioChangedSignificantly(16 / 9, 9 / 16), true);
  assert.equal(aspectRatioChangedSignificantly(9 / 16, 576 / 1024), false);

  const items = [
    { id: 'a', width: 1920, height: 1080 },
    { id: 'b', width: 1080, height: 1920 },
    { id: 'c', width: 1024, height: 768 },
    { id: 'd', width: 720, height: 1280 },
  ];
  const gapPx = 10;
  const containerWidth = 1000;
  const result = computeSeamlessWallRows(items, containerWidth, {
    availableHeight: 700,
    gapPx,
  });

  for (const row of result.rows) {
    const tilesW = row.tiles.reduce((acc, t) => acc + t.widthPx, 0);
    const totalWithGaps = tilesW + Math.max(0, row.tiles.length - 1) * gapPx;
    assert.ok(totalWithGaps <= containerWidth + 0.5, `Row with gaps overflowed: ${totalWithGaps} > ${containerWidth}`);
  }
});

test('Kiswahili translations cover seamless wall Edit Layout and Done Editing controls', () => {
  assert.equal(translateText('Edit Layout', 'sw'), 'Hariri Mpangilio');
  assert.equal(translateText('Done Editing', 'sw'), 'Maliza Kuhariri');
  assert.equal(translateText('Hide Filters', 'sw'), 'Ficha Vichujio');
  assert.equal(translateText('Full Screen (F)', 'sw'), 'Skrini Kamili (F)');
  assert.equal(translateText('Exit Full Screen (F)', 'sw'), 'Toka Skrini Kamili (F)');
  assert.equal(translateText('Auto-Fill Wall (4)', 'sw'), 'Jaza Ukuta Otomatiki (4)');
  assert.equal(translateText('Load All Matches (9)', 'sw'), 'Pakia Zote Zinazolingana (9)');
});

test('computeFullscreenCoverageLayout covers 100% of W x H with zero overlap and zero black space', () => {
  const scenarios = [
    // 4 standard 16:9 cameras on 1366x768
    Array.from({ length: 4 }, (_, i) => ({ id: `cam-${i}`, width: 1280, height: 720 })),
    // 1 landscape + 8 portrait TikTok videos on 1366x768
    [
      { id: 'land-0', width: 1280, height: 720 },
      ...Array.from({ length: 8 }, (_, i) => ({ id: `port-${i}`, width: 576, height: 1024 })),
    ],
    // 1 portrait + 2 landscape mixed feeds
    [
      { id: 'p0', width: 720, height: 1280 },
      { id: 'l1', width: 1920, height: 1080 },
      { id: 'l2', width: 1920, height: 1080 },
    ],
    // 6 mixed feeds (landscape, 4:3, square, portrait)
    [
      { id: 'm1', width: 1920, height: 1080 },
      { id: 'm2', width: 1024, height: 768 },
      { id: 'm3', width: 720, height: 1280 },
      { id: 'm4', width: 1080, height: 1080 },
      { id: 'm5', width: 576, height: 1024 },
      { id: 'm6', width: 1280, height: 720 },
    ],
  ];

  const W = 1366;
  const H = 768;

  for (const items of scenarios) {
    const res = computeFullscreenCoverageLayout(items, W, H);
    assert.equal(res.tiles.length, items.length);
    // Exact 100% area coverage (0% black space!)
    assert.ok(
      Math.abs(res.coverageRatio - 1.0) < 0.002,
      `Expected 100% coverage, got ${(res.coverageRatio * 100).toFixed(3)}%`,
    );

    // Zero overflow & zero overlap between any pair of tiles
    for (let i = 0; i < res.tiles.length; i += 1) {
      const a = res.tiles[i];
      assert.ok(a.xPx >= -0.1 && a.yPx >= -0.1);
      assert.ok(a.xPx + a.widthPx <= W + 0.5);
      assert.ok(a.yPx + a.heightPx <= H + 0.5);
      assert.ok(a.widthPx > 1 && a.heightPx > 1);
      for (let j = i + 1; j < res.tiles.length; j += 1) {
        const b = res.tiles[j];
        const overlapX = Math.min(a.xPx + a.widthPx, b.xPx + b.widthPx) - Math.max(a.xPx, b.xPx);
        const overlapY = Math.min(a.yPx + a.heightPx, b.yPx + b.heightPx) - Math.max(a.yPx, b.yPx);
        assert.ok(
          overlapX <= 0.5 || overlapY <= 0.5,
          `Tiles ${a.id} and ${b.id} overlap (${overlapX}x${overlapY})`,
        );
      }
    }
  }
});

test('F shortcut toggles full-screen wall ONLY on multi-view screens and never inside editable inputs', () => {
  const baseEvent = {
    key: 'f',
    ctrlKey: false,
    metaKey: false,
    altKey: false,
    shiftKey: false,
    target: { tagName: 'DIV' },
  };

  // Non-multi-view screens -> MUST NOT trigger
  assert.equal(resolveGlobalShortcut(baseEvent, { isMultiViewActive: false }), null);
  assert.equal(resolveGlobalShortcut(baseEvent), null);

  // Multi-view screens -> triggers cleanly
  assert.deepEqual(resolveGlobalShortcut(baseEvent, { isMultiViewActive: true }), {
    action: 'toggle-wall-fullscreen',
  });
  assert.deepEqual(
    resolveGlobalShortcut({ ...baseEvent, key: 'F', shiftKey: true }, { isMultiViewActive: true }),
    { action: 'toggle-wall-fullscreen' },
  );

  // Ctrl+F (browser find) MUST NOT be hijacked even on multi-view screens
  assert.equal(
    resolveGlobalShortcut({ ...baseEvent, ctrlKey: true }, { isMultiViewActive: true }),
    null,
  );

  // Typing 'f' inside search input on multi-view screen MUST NOT trigger
  assert.equal(
    resolveGlobalShortcut({ ...baseEvent, target: { tagName: 'INPUT' } }, { isMultiViewActive: true }),
    null,
  );
});

test('flattenSeamlessRowsToRects maps every tile to non-overlapping coordinates for zero-remount rendering', () => {
  const layout = computeSeamlessWallRows(
    [
      { id: 'slot-1', width: 1280, height: 720 },
      { id: 'slot-2', width: 576, height: 1024 },
      { id: 'slot-3', width: 576, height: 1024 },
      { id: 'slot-4', width: 576, height: 1024 },
    ],
    1200,
    { availableHeight: 700, gapPx: 0 },
  );
  const rects = flattenSeamlessRowsToRects(layout, 0);
  assert.equal(rects.size, 4);
  for (const r of rects.values()) {
    assert.ok(r.leftPx >= 0 && r.topPx >= 0);
    assert.ok(r.leftPx + r.widthPx <= 1200.5);
    assert.ok(r.widthPx > 100 && r.heightPx > 100);
  }
});

test('computeFullscreenUncroppedLayout preserves exact 1.000 native aspect ratio (0% zoom/crop) with high coverage', () => {
  const W = 1366;
  const H = 768;

  // Scenario A: 1 landscape + 8 portrait (exact user mixed orientation set)
  const mixed9 = [
    { id: 'land-1', width: 1280, height: 720 },
    ...Array.from({ length: 8 }, (_, i) => ({ id: `port-${i + 1}`, width: 576, height: 1024 })),
  ];
  const res9 = computeFullscreenUncroppedLayout(mixed9, W, H);
  assert.equal(res9.tiles.length, 9);
  assert.equal(res9.maxAspectDistortion, 1.0);
  assert.ok(
    res9.coverageRatio >= 0.88,
    `Expected >=88% uncropped screen coverage for 1+8 mixed wall, got ${(res9.coverageRatio * 100).toFixed(1)}%`,
  );

  // Every single tile MUST keep exact native aspect ratio (0% zoom, 0% cut-off!) with zero overlap/overflow
  for (let i = 0; i < res9.tiles.length; i += 1) {
    const a = res9.tiles[i];
    const actualRatio = a.widthPx / a.heightPx;
    assert.ok(
      Math.abs(actualRatio - a.aspectRatio) < 0.002,
      `Tile ${a.id} zoomed/distorted: ${actualRatio} vs ${a.aspectRatio}`,
    );
    assert.ok(a.xPx >= -0.1 && a.yPx >= -0.1);
    assert.ok(a.xPx + a.widthPx <= W + 0.5);
    assert.ok(a.yPx + a.heightPx <= H + 0.5);
    for (let j = i + 1; j < res9.tiles.length; j += 1) {
      const b = res9.tiles[j];
      const ox = Math.min(a.xPx + a.widthPx, b.xPx + b.widthPx) - Math.max(a.xPx, b.xPx);
      const oy = Math.min(a.yPx + a.heightPx, b.yPx + b.heightPx) - Math.max(a.yPx, b.yPx);
      assert.ok(ox <= 0.5 || oy <= 0.5, `Tiles ${a.id} and ${b.id} overlap`);
    }
  }

  // Scenario B: 4 standard 16:9 videos hit ~100% coverage with 0% zoom
  const fourLand = Array.from({ length: 4 }, (_, i) => ({ id: `cam-${i}`, width: 1280, height: 720 }));
  const res4 = computeFullscreenUncroppedLayout(fourLand, W, H);
  assert.ok(res4.coverageRatio >= 0.99, `Expected >=99% coverage for 4x 16:9, got ${res4.coverageRatio}`);
});
