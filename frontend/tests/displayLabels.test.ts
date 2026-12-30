import test from 'node:test';
import assert from 'node:assert/strict';

import {
  formatProvenanceLabel,
  formatReviewStatusLabel,
  formatSourceTypeLabel,
  formatTimestampQuality,
} from '../src/services/displayLabels.ts';

test('formatProvenanceLabel translates raw backend provenance enums to plain English', () => {
  assert.equal(formatProvenanceLabel('MODEL_PROPOSED'), 'AI Detected');
  assert.equal(formatProvenanceLabel('HUMAN_VERIFIED'), 'Confirmed');
  assert.equal(formatProvenanceLabel('HUMAN_REJECTED'), 'Dismissed');
  assert.equal(formatProvenanceLabel('UNCERTAIN'), 'Needs Review');
  assert.equal(formatProvenanceLabel('MANUAL'), 'Manual Entry');
});

test('formatReviewStatusLabel translates review states cleanly', () => {
  assert.equal(formatReviewStatusLabel('UNREVIEWED'), 'Unreviewed');
  assert.equal(formatReviewStatusLabel('CONFIRMED'), 'Confirmed');
  assert.equal(formatReviewStatusLabel('REJECTED'), 'Dismissed');
  assert.equal(formatReviewStatusLabel('FALSE_POSITIVE'), 'False Alarm');
  assert.equal(formatReviewStatusLabel('CORRECTED'), 'Corrected');
});

test('formatSourceTypeLabel strips internal F02/F09 prefixes', () => {
  assert.equal(formatSourceTypeLabel('F02_EVENT'), 'Monitoring Event');
  assert.equal(formatSourceTypeLabel('F09_HEALTH_INCIDENT'), 'Camera Outage');
  assert.doesNotMatch(formatSourceTypeLabel('F02_EVENT'), /F02/);
  assert.doesNotMatch(formatSourceTypeLabel('F09_HEALTH_INCIDENT'), /F09/);
});

test('formatTimestampQuality flags approximate or unknown timing honestly', () => {
  assert.equal(formatTimestampQuality('EXACT_PTS').isApproximate, false);
  assert.equal(formatTimestampQuality('PACKET_PTS_TIME').isApproximate, false);
  assert.equal(formatTimestampQuality('NOMINAL_FPS_FALLBACK').isApproximate, true);
  assert.equal(formatTimestampQuality('UNKNOWN').isApproximate, true);
});
