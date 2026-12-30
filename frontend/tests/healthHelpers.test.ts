import test from 'node:test';
import assert from 'node:assert/strict';

import {
  formatEvidenceAge,
  formatLatencyMs,
  formatOutageDuration,
  healthStatusMeta,
  recordingStatusMeta,
} from '../src/services/healthHelpers.ts';

test('healthStatusMeta never renders stale or unknown status as healthy', () => {
  const staleHealthy = healthStatusMeta('HEALTHY', true);
  assert.equal(staleHealthy.label, 'Unknown (stale)');
  assert.equal(staleHealthy.tone, 'muted');

  assert.equal(healthStatusMeta('UNKNOWN', false).tone, 'muted');
  assert.equal(healthStatusMeta('DISABLED', true).label, 'Disabled');
  assert.equal(healthStatusMeta('HEALTHY', false).tone, 'ok');
  assert.equal(healthStatusMeta('DEGRADED', false).tone, 'warn');
  assert.equal(healthStatusMeta('OFFLINE', false).tone, 'danger');
});

test('recordingStatusMeta distinguishes all five F09 recording availability states', () => {
  assert.equal(recordingStatusMeta('RECORDING_FOUND').tone, 'ok');
  assert.equal(recordingStatusMeta('NO_RECORDING_FOUND').tone, 'warn');
  assert.equal(recordingStatusMeta('CHECK_FAILED').tone, 'danger');
  assert.equal(recordingStatusMeta('NOT_SUPPORTED').label, 'Not supported');
  assert.equal(recordingStatusMeta('NOT_CHECKED').label, 'Not checked');
});

test('formatEvidenceAge, formatLatencyMs, and formatOutageDuration handle missing/uncertain values honestly', () => {
  assert.equal(formatEvidenceAge(null), 'Never checked');
  assert.equal(formatEvidenceAge(45), '45s ago');
  assert.equal(formatEvidenceAge(185), '3m ago');
  assert.equal(formatLatencyMs(null), '—');
  assert.equal(formatLatencyMs(240), '240 ms');
  assert.equal(formatLatencyMs(1450), '1.45 s');
  assert.equal(formatOutageDuration(null, false), '— (uncertain or ongoing)');
  assert.equal(formatOutageDuration(90, true), '— (uncertain or ongoing)');
  assert.equal(formatOutageDuration(125, false), '2m 5s');
});
