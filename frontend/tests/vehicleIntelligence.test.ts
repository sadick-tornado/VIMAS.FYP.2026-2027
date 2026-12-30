import assert from 'node:assert/strict';
import test from 'node:test';

import {
  buildVehicleAppearanceSummary,
  formatConfidencePercent,
  formatLatencyMs,
  plateFormatBadge,
  reviewStatusBadge,
  watchlistCategoryBadge,
} from '../src/services/vehicleHelpers.ts';
import { translateText } from '../src/services/i18n.ts';

test('plateFormatBadge classifies Tanzanian ordinary, suspect I/O, special, and generic formats', () => {
  assert.deepEqual(plateFormatBadge('TZ_ORDINARY'), { shortLabel: 'TZ Ordinary', tone: 'good' });
  assert.deepEqual(plateFormatBadge('TZ_ORDINARY_SUSPECT'), { shortLabel: 'TZ Check I/O', tone: 'warn' });
  assert.deepEqual(plateFormatBadge('TZ_MOTORCYCLE'), { shortLabel: 'TZ Motorcycle', tone: 'blue' });
  assert.deepEqual(plateFormatBadge('TZ_GOVERNMENT'), { shortLabel: 'TZ Gov / Public', tone: 'blue' });
  assert.deepEqual(plateFormatBadge('TZ_DIPLOMATIC'), { shortLabel: 'TZ Diplomatic', tone: 'blue' });
  assert.deepEqual(plateFormatBadge('TZ_ZANZIBAR'), { shortLabel: 'Zanzibar', tone: 'blue' });
  assert.deepEqual(plateFormatBadge('NO_PLATE_READ'), { shortLabel: 'No Plate', tone: 'neutral' });
});

test('reviewStatusBadge and watchlistCategoryBadge preserve human verification semantics', () => {
  assert.deepEqual(reviewStatusBadge('UNREVIEWED'), { label: 'Awaiting Verification', tone: 'warn' });
  assert.deepEqual(reviewStatusBadge('CONFIRMED'), { label: 'Human Verified', tone: 'good' });
  assert.deepEqual(reviewStatusBadge('CORRECTED'), { label: 'Human Corrected', tone: 'blue' });
  assert.deepEqual(reviewStatusBadge('REJECTED'), { label: 'Rejected', tone: 'bad' });

  assert.deepEqual(watchlistCategoryBadge('ATTENTION_ALERT'), { label: 'Attention Alert', tone: 'bad' });
  assert.deepEqual(watchlistCategoryBadge('AUTHORIZED'), { label: 'Authorized', tone: 'good' });
  assert.deepEqual(watchlistCategoryBadge('VISITOR'), { label: 'Visitor', tone: 'blue' });
});

test('formatConfidencePercent, formatLatencyMs, and buildVehicleAppearanceSummary format cleanly', () => {
  assert.equal(formatConfidencePercent(0.956), '96%');
  assert.equal(formatConfidencePercent(null), '—');
  assert.equal(formatLatencyMs(131.44), '131.4 ms');
  assert.equal(formatLatencyMs(7775.55), '7.78 s');
  assert.equal(
    buildVehicleAppearanceSummary({ color: 'white', type: 'suv', make: 'Toyota', model: 'Land Cruiser' }),
    'White Toyota Land Cruiser',
  );
  assert.equal(buildVehicleAppearanceSummary({}), 'Unclassified vehicle');
});

test('Vehicle Intelligence & ANPR labels have Kiswahili translations', () => {
  assert.notEqual(translateText('Vehicles & ANPR', 'sw'), 'Vehicles & ANPR');
  assert.notEqual(translateText('Plate Watchlist', 'sw'), 'Plate Watchlist');
  assert.notEqual(translateText('Confirm Reading', 'sw'), 'Confirm Reading');
});
