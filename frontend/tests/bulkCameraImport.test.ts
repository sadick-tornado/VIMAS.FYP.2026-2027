import assert from 'node:assert/strict';
import test from 'node:test';

import {
  detectFormatFromFilename,
  extractFailedEntriesScript,
} from '../src/services/bulkImportHelpers.ts';
import {
  WALL_LAYOUT_SCHEMA_VERSION,
  buildWallLayoutFromImportedSlots,
  loadActiveWallLayout,
  saveActiveWallLayout,
  type StorageLike,
} from '../src/services/wallLayout.ts';
import { translateText } from '../src/services/i18n.ts';

function memoryStorage(): StorageLike {
  const map = new Map<string, string>();
  return {
    getItem: (k) => map.get(k) ?? null,
    setItem: (k, v) => {
      map.set(k, v);
    },
    removeItem: (k) => {
      map.delete(k);
    },
  };
}

test('detectFormatFromFilename recognizes yaml, yml, json, csv, and falls back to auto', () => {
  assert.equal(detectFormatFromFilename('cameras.yaml'), 'yaml');
  assert.equal(detectFormatFromFilename('SITE-A.YML'), 'yaml');
  assert.equal(detectFormatFromFilename('fleet.json'), 'json');
  assert.equal(detectFormatFromFilename('export.csv'), 'csv');
  assert.equal(detectFormatFromFilename('notes.txt'), 'auto');
});

test('extractFailedEntriesScript isolates only failed JSON cameras while preserving defaults', () => {
  const raw = JSON.stringify({
    version: 1,
    defaults: { site_code: 'HQ-1' },
    cameras: [
      { code: 'CAM-1', name: 'Ok One', ip: '192.168.1.11' },
      { code: 'CAM-2', name: 'Bad IP', ip: '169.254.169.254' },
      { code: 'CAM-3', name: 'Ok Three', ip: '192.168.1.13' },
      { code: 'CAM-4', name: '', ip: '192.168.1.14' },
    ],
  });

  const out = extractFailedEntriesScript(raw, 'json', [2, 4]);
  assert.equal(out.supported, true);
  assert.equal(out.extractedCount, 2);
  const parsed = JSON.parse(out.script);
  assert.equal(parsed.defaults.site_code, 'HQ-1');
  assert.deepEqual(
    parsed.cameras.map((c: { code: string }) => c.code),
    ['CAM-2', 'CAM-4'],
  );
});

test('extractFailedEntriesScript isolates only failed CSV rows while keeping header', () => {
  const csv = [
    'code,name,ip,site_code',
    'CAM-1,Entrance,192.168.1.11,HQ',
    'CAM-2,Broken,999.999.1.1,HQ',
    'CAM-3,Dock,192.168.1.13,HQ',
  ].join('\n');

  const out = extractFailedEntriesScript(csv, 'csv', [2]);
  assert.equal(out.supported, true);
  assert.equal(out.extractedCount, 1);
  assert.equal(
    out.script.trim(),
    'code,name,ip,site_code\nCAM-2,Broken,999.999.1.1,HQ',
  );
});

test('extractFailedEntriesScript isolates only failed YAML items while keeping defaults header', () => {
  const yaml = `version: 1
defaults:
  site_code: HQ-MAIN
cameras:
  - code: CAM-1
    name: Good Cam
    ip: 192.168.10.11
  - code: CAM-2
    name: Bad Cam
    ip: 169.254.169.254
  - code: CAM-3
    name: Good Cam 2
    ip: 192.168.10.13
`;

  const out = extractFailedEntriesScript(yaml, 'yaml', [2]);
  assert.equal(out.supported, true);
  assert.equal(out.extractedCount, 1);
  assert.match(out.script, /site_code: HQ-MAIN/);
  assert.match(out.script, /CAM-2/);
  assert.doesNotMatch(out.script, /CAM-1/);
  assert.doesNotMatch(out.script, /CAM-3/);
});

test('buildWallLayoutFromImportedSlots arranges cameras deterministically and persists active layout', () => {
  const slots = [
    { slot: 3, camera_inventory_id: 'cam-c' },
    { slot: 1, camera_inventory_id: 'cam-a' },
    { slot: 2, camera_inventory_id: 'cam-b' },
  ];

  const layout = buildWallLayoutFromImportedSlots(slots, '4', 'Bulk Import · HQ');
  assert.equal(layout.schemaVersion, WALL_LAYOUT_SCHEMA_VERSION);
  assert.equal(layout.preset, '4');
  assert.equal(layout.columns, 2);
  assert.equal(layout.tiles.length, 4);
  assert.deepEqual(
    layout.tiles.map((t) => t.cameraInventoryId),
    ['cam-a', 'cam-b', 'cam-c', null],
  );

  const storage = memoryStorage();
  saveActiveWallLayout(storage, 'user-42', layout);
  const restored = loadActiveWallLayout(storage, 'user-42');
  assert.ok(restored);
  assert.deepEqual(
    restored.tiles.map((t) => t.cameraInventoryId),
    ['cam-a', 'cam-b', 'cam-c', null],
  );
  assert.equal(loadActiveWallLayout(storage, 'other-user'), null);
});

test('Bulk Import key labels have Kiswahili translations', () => {
  assert.notEqual(translateText('Bulk Import', 'sw'), 'Bulk Import');
  assert.notEqual(translateText('Validate Script', 'sw'), 'Validate Script');
  assert.notEqual(translateText('Import Cameras', 'sw'), 'Import Cameras');
});
