import assert from 'node:assert/strict';
import test from 'node:test';

import {
  PRESET_LABELS,
  barPercent,
  buildSearchHandoffFilters,
  formatDurationSeconds,
} from '../src/services/reportHelpers.ts';

test('barPercent preserves honest zero baseline and clamps within 0..100', () => {
  assert.equal(barPercent(0, 100), 0);
  assert.equal(barPercent(50, 100), 50);
  assert.equal(barPercent(100, 100), 100);
  assert.equal(barPercent(10, 0), 0);
});

test('formatDurationSeconds handles null/missing honestly and formats units', () => {
  assert.equal(formatDurationSeconds(null), 'No data');
  assert.equal(formatDurationSeconds(undefined), 'No data');
  assert.equal(formatDurationSeconds(18.5), '18.5 s');
  assert.equal(formatDurationSeconds(125), '2m 5s');
  assert.equal(formatDurationSeconds(3720), '1h 2m');
});

test('buildSearchHandoffFilters maps clicked F07 chart segment into equivalent F06 filters', () => {
  const f = buildSearchHandoffFilters({
    timezone_name: 'Africa/Nairobi',
    from_utc: '2026-12-08T00:00:00Z',
    to_utc: '2026-12-14T23:59:59Z',
    site_id: 'site-wh',
    camera_id: 'cam-3',
    event_type: 'LINE_CROSSING',
    provenance_status: 'MODEL_PROPOSED',
    severity: 'HIGH',
  });
  assert.equal(f.site_id, 'site-wh');
  assert.equal(f.camera_id, 'cam-3');
  assert.deepEqual(f.event_types, ['line_crossing']);
  assert.deepEqual(f.provenance_statuses, ['MODEL_PROPOSED']);
  assert.deepEqual(f.severities, ['high']);
  assert.equal(f.from_time, '2026-12-08T00:00:00Z');
  assert.equal(f.timezone_name, 'Africa/Nairobi');
  assert.equal(PRESET_LABELS.last_7_days, 'Last 7 days');
});
