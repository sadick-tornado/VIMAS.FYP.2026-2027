import assert from 'node:assert/strict';
import test from 'node:test';

import {
  buildActiveFilterChips,
  buildSearchFilterPayload,
  createEmptyFilters,
  evidenceAvailabilityMeta,
  filtersFromParsedSpec,
  formatSeconds,
  removeFilterChip,
} from '../src/services/searchHelpers.ts';

test('buildActiveFilterChips and removeFilterChip preserve AND filter state cleanly', () => {
  const f = {
    ...createEmptyFilters('Africa/Nairobi'),
    site_id: 'site-1',
    camera_id: 'cam-3',
    object_classes: ['fire', 'smoke'],
    f05_rule_types: ['line_crossing'],
    review_statuses: ['UNREVIEWED'],
    has_evidence: 'true' as const,
  };

  const chips = buildActiveFilterChips(f, {
    sites: { 'site-1': 'Central Warehouse' },
    cameras: { 'cam-3': 'Camera 3' },
  });
  assert.equal(chips.length, 7);
  assert.equal(chips.find((c) => c.field === 'site_id')?.value, 'Central Warehouse');

  const smokeChip = chips.find((c) => c.itemValue === 'smoke')!;
  const afterRemoveSmoke = removeFilterChip(f, smokeChip);
  assert.deepEqual(afterRemoveSmoke.object_classes, ['fire']);
  assert.equal(afterRemoveSmoke.site_id, 'site-1');

  const siteChip = chips.find((c) => c.field === 'site_id')!;
  const afterRemoveSite = removeFilterChip(afterRemoveSmoke, siteChip);
  assert.equal(afterRemoveSite.site_id, '');
});

test('filtersFromParsedSpec and buildSearchFilterPayload roundtrip cleanly', () => {
  const parsed = {
    site_id: 's-wh',
    object_classes: ['smoke'],
    f05_rule_types: ['entry'],
    from_time: '2026-12-13T00:00:00Z',
    to_time: '2026-12-13T23:59:59Z',
    timezone_name: 'UTC',
    has_evidence: true,
  };
  const state = filtersFromParsedSpec(parsed, 'UTC');
  assert.equal(state.site_id, 's-wh');
  assert.deepEqual(state.object_classes, ['smoke']);
  assert.equal(state.has_evidence, 'true');

  const payload = buildSearchFilterPayload(state);
  assert.equal(payload.site_id, 's-wh');
  assert.deepEqual(payload.object_classes, ['smoke']);
  assert.equal(payload.has_evidence, true);
});

test('evidenceAvailabilityMeta and formatSeconds report truthful availability states', () => {
  assert.equal(evidenceAvailabilityMeta('PLAYABLE_VIDEO').tone, 'good');
  assert.equal(evidenceAvailabilityMeta('IMAGE_PREVIEW').tone, 'blue');
  assert.equal(evidenceAvailabilityMeta('MISSING_ON_DISK').tone, 'warn');
  assert.equal(evidenceAvailabilityMeta('UNAVAILABLE').label, 'No playable evidence');

  assert.equal(formatSeconds(42.25), '00:42.25');
  assert.equal(formatSeconds(125.5), '02:05.50');
  assert.equal(formatSeconds(null), '—');
});
