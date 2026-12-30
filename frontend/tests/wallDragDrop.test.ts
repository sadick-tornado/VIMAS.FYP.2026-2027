import assert from 'node:assert/strict';
import test from 'node:test';

import {
  addVideoToFirstOpenTile,
  assignCameraToTile,
  assignVideoToTile,
  createDefaultLayout,
  removeTileCamera,
  sanitizeLayoutForStorage,
} from '../src/services/wallLayout.ts';
import {
  deterministicVideoBackdrop,
  formatDistinctVideoCode,
  readAnalysisJobDrag,
  readAnalysisSlotDrag,
  readPriorityItemDrag,
  resolvePriorityCardThumbnailUrl,
  writeAnalysisJobDrag,
  writeAnalysisSlotDrag,
  writePriorityItemDrag,
  type DataTransferLike,
  type PriorityDragPayload,
} from '../src/services/wallDragDrop.ts';
import { translateText } from '../src/services/i18n.ts';

function createMemoryDataTransfer(): DataTransferLike {
  const store = new Map<string, string>();
  return {
    effectAllowed: 'all',
    dropEffect: 'none',
    setData(format: string, data: string) {
      store.set(format, data);
    },
    getData(format: string) {
      return store.get(format) ?? '';
    },
  };
}

test('analysis job and slot drag payloads serialize and deserialize cleanly with fallback support', () => {
  const dtJob = createMemoryDataTransfer();
  writeAnalysisJobDrag(dtJob, '04bc3496-783a-47f1-8d23-f6acf5ec3d87');
  assert.equal(readAnalysisJobDrag(dtJob, null), '04bc3496-783a-47f1-8d23-f6acf5ec3d87');
  assert.equal(readAnalysisJobDrag(null, 'fallback-job-id'), 'fallback-job-id');

  const dtSlot = createMemoryDataTransfer();
  writeAnalysisSlotDrag(dtSlot, 2);
  assert.equal(readAnalysisSlotDrag(dtSlot, null), 2);
  assert.equal(readAnalysisSlotDrag(null, 3), 3);
});

test('live monitoring priority item drag payload roundtrips camera and critical video metadata', () => {
  const dt = createMemoryDataTransfer();
  const payload: PriorityDragPayload = {
    eventId: 'ev-169bb765',
    title: 'Proposed fire activity (clip.mp4)',
    severity: 'critical',
    cameraInventoryId: null,
    jobId: '04bc3496-783a-47f1-8d23-f6acf5ec3d87',
    seekSeconds: 16.5,
  };
  writePriorityItemDrag(dt, payload);
  const parsed = readPriorityItemDrag(dt, null);
  assert.deepEqual(parsed, payload);
  assert.deepEqual(readPriorityItemDrag(null, payload), payload);
});

test('assignVideoToTile pins critical videos onto Live Wall cubes without disturbing other tiles', () => {
  let layout = createDefaultLayout('4', 4);
  layout = assignCameraToTile(layout, 'tile-1', 'cam-gate-01', 'substream');

  // Drop critical video into tile-2 -> tile-1 live camera must remain untouched!
  layout = assignVideoToTile(layout, 'tile-2', {
    jobId: 'job-fire-01',
    title: 'Proposed fire activity (same_name.mp4)',
    eventId: 'ev-01',
    seekSeconds: 12,
    severity: 'critical',
  });
  assert.equal(layout.tiles[0].cameraInventoryId, 'cam-gate-01');
  assert.equal(layout.tiles[0].pinnedVideo, null);
  assert.equal(layout.tiles[1].cameraInventoryId, null);
  assert.equal(layout.tiles[1].pinnedVideo?.jobId, 'job-fire-01');

  // Dropping a second alert onto tile-3 via addVideoToFirstOpenTile picks tile-3 (first open)
  const added = addVideoToFirstOpenTile(layout, {
    jobId: 'job-smoke-02',
    title: 'Proposed smoke activity (same_name.mp4)',
    eventId: 'ev-02',
    seekSeconds: 4,
    severity: 'high',
  });
  assert.equal(added.targetTileId, 'tile-3');
  assert.equal(added.layout.tiles[0].cameraInventoryId, 'cam-gate-01');
  assert.equal(added.layout.tiles[1].pinnedVideo?.jobId, 'job-fire-01');
  assert.equal(added.layout.tiles[2].pinnedVideo?.jobId, 'job-smoke-02');

  // Assigning a live camera onto tile-2 replaces its pinned video cleanly
  const replaced = assignCameraToTile(added.layout, 'tile-2', 'cam-dock-02', 'main');
  assert.equal(replaced.tiles[1].cameraInventoryId, 'cam-dock-02');
  assert.equal(replaced.tiles[1].pinnedVideo, null);

  // Sanitization for localStorage preserves pinned videos safely
  const sanitized = sanitizeLayoutForStorage(replaced);
  assert.ok(sanitized);
  assert.equal(sanitized.tiles[2].pinnedVideo?.jobId, 'job-smoke-02');
  assert.equal(sanitized.tiles[2].pinnedVideo?.seekSeconds, 4);

  // Removing clears pinned video as well as camera
  const cleared = removeTileCamera(replaced, 'tile-3');
  assert.equal(cleared.tiles[2].cameraInventoryId, null);
  assert.equal(cleared.tiles[2].pinnedVideo, null);
});

test('distinct video codes, fallback backdrops, and priority thumbnail URL resolution distinguish duplicate filenames', () => {
  const codeA = formatDistinctVideoCode('04bc3496-783a-47f1-8d23-f6acf5ec3d87');
  const codeB = formatDistinctVideoCode('2a3e0336-833f-4c8a-b5bd-8317a94c1897');
  assert.equal(codeA, '#04BC');
  assert.equal(codeB, '#2A3E');
  assert.notEqual(codeA, codeB);
  assert.ok(deterministicVideoBackdrop('04bc3496').startsWith('linear-gradient('));

  const builders = {
    evidenceContentUrl: (id: string) => `/api/observations/evidence/${id}/content`,
    analysisThumbnailUrl: (id: string) => `/api/analysis/${id}/thumbnail`,
  };
  assert.equal(
    resolvePriorityCardThumbnailUrl({ thumbnail_asset_id: 'asset-1', job_id: 'job-1' }, builders),
    '/api/observations/evidence/asset-1/content',
  );
  assert.equal(
    resolvePriorityCardThumbnailUrl({ thumbnail_asset_id: null, job_id: 'job-1' }, builders),
    '/api/analysis/job-1/thumbnail',
  );
  assert.equal(
    resolvePriorityCardThumbnailUrl({ thumbnail_asset_id: null, job_id: null }, builders),
    null,
  );

  // Kiswahili i18n coverage
  assert.equal(translateText('Drop into Cube 2', 'sw'), 'Achilia kwenye Kisanduku 2');
  assert.equal(translateText('Drop to replace Box 4', 'sw'), 'Achilia kubadilisha Kisanduku 4');
  assert.equal(translateText('Analyzed Videos (9)', 'sw'), 'Video Zilizochambuliwa (9)');
});
