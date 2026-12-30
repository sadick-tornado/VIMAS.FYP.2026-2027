import test from 'node:test';
import assert from 'node:assert/strict';

import {
  IMAGE_DIRECTION_LABELS,
  buildTrackToSearchHandoff,
  buildTrajectorySvgData,
  continuityMeta,
  formatTrackDuration,
} from '../src/services/trackHelpers.ts';
import { buildSearchFilterPayload } from '../src/services/searchHelpers.ts';

test('formatTrackDuration and continuityMeta disclose uncertain timestamps honestly', () => {
  assert.equal(formatTrackDuration(null, 'uncertain_timestamps'), '— (uncertain timestamps)');
  assert.equal(formatTrackDuration(null, 'single_or_no_observation'), '— (single obs)');
  assert.equal(formatTrackDuration(12.345, 'authoritative'), '12.35s');
  assert.equal(formatTrackDuration(125.4, 'authoritative'), '2m 5.4s');

  assert.equal(continuityMeta('fragmented_with_gaps').tone, 'warn');
  assert.equal(continuityMeta('uncertain_timeline').tone, 'warn');
  assert.equal(continuityMeta('continuous').tone, 'ok');
  assert.match(IMAGE_DIRECTION_LABELS.left_to_right, /image/i);
});

test('buildTrajectorySvgData keeps discontinuous segments separate and emits explicit gap connectors', () => {
  const svg = buildTrajectorySvgData(
    [
      {
        segment_index: 0,
        timestamp_uncertain: false,
        points: [
          { sequence_index: 0, source_timestamp_s: 0.0, centroid: { x: 0.1, y: 0.5 } },
          { sequence_index: 1, source_timestamp_s: 1.0, centroid: { x: 0.3, y: 0.5 } },
        ],
      },
      {
        segment_index: 1,
        timestamp_uncertain: false,
        points: [
          { sequence_index: 2, source_timestamp_s: 6.0, centroid: { x: 0.7, y: 0.5 } },
          { sequence_index: 3, source_timestamp_s: 7.0, centroid: { x: 0.9, y: 0.5 } },
        ],
      },
    ],
    400,
    200,
  );

  assert.equal(svg.segments.length, 2);
  assert.equal(svg.segments[0].polylinePoints, '40,100 120,100');
  assert.equal(svg.segments[1].polylinePoints, '280,100 360,100');
  assert.equal(svg.gapConnectors.length, 1);
  assert.deepEqual(svg.gapConnectors[0], { x1: 120, y1: 100, x2: 280, y2: 100 });
});

test('buildTrackToSearchHandoff produces valid F06 payload scoped to exact track_id', () => {
  const filters = buildTrackToSearchHandoff('track-uuid-123', {
    siteId: 'site-1',
    cameraId: 'cam-1',
    timezoneName: 'UTC',
  });
  const payload = buildSearchFilterPayload(filters);
  assert.equal(payload.track_id, 'track-uuid-123');
  assert.equal(payload.site_id, 'site-1');
  assert.equal(payload.camera_id, 'cam-1');
});
