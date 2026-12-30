import assert from 'node:assert/strict';
import test from 'node:test';

import {
  computeContainRect,
  computeLineDirectionVector,
  displayToNormalized,
  normalizedToDisplay,
  nudgeVertex,
  polygonArea,
  swapLineEndpoints,
  validateDraftGeometry,
  type NormalizedPoint,
} from '../src/services/zoneGeometry.ts';

test('displayToNormalized & normalizedToDisplay handle 16:9 letterboxing inside 400x400 container', () => {
  const rect = computeContainRect(400, 400, 1920, 1080);
  assert.equal(rect.renderedWidth, 400);
  assert.equal(rect.renderedHeight, 225);
  assert.equal(rect.offsetY, 87.5);

  const center = displayToNormalized(200, 200, 400, 400, 1920, 1080);
  assert.ok(Math.abs(center[0] - 0.5) < 1e-5);
  assert.ok(Math.abs(center[1] - 0.5) < 1e-5);

  const topLeft = displayToNormalized(0, 87.5, 400, 400, 1920, 1080);
  assert.deepEqual(topLeft, [0, 0]);

  const back = normalizedToDisplay([0.25, 0.5], 400, 400, 1920, 1080);
  assert.ok(Math.abs(back.x - 100) < 1e-5);
  assert.ok(Math.abs(back.y - 200) < 1e-5);
});

test('validateDraftGeometry accepts valid polygon and rejects invalid/self-intersecting polygons', () => {
  const sq: NormalizedPoint[] = [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]];
  assert.equal(validateDraftGeometry('POLYGON', sq).valid, true);
  assert.ok(Math.abs(polygonArea(sq) - 0.36) < 1e-6);

  // Too few vertices
  assert.equal(validateDraftGeometry('POLYGON', [[0.1, 0.1], [0.9, 0.9]]).valid, false);
  // Duplicate consecutive vertices
  assert.equal(validateDraftGeometry('POLYGON', [[0.1, 0.1], [0.1, 0.1], [0.9, 0.1], [0.9, 0.9]]).valid, false);
  // Collinear zero area
  assert.equal(validateDraftGeometry('POLYGON', [[0.1, 0.5], [0.5, 0.5], [0.9, 0.5]]).valid, false);
  // Self-intersecting bowtie
  assert.equal(validateDraftGeometry('POLYGON', [[0.1, 0.1], [0.9, 0.9], [0.9, 0.1], [0.1, 0.9]]).valid, false);
  // Out of bounds
  assert.equal(validateDraftGeometry('POLYGON', [[-0.1, 0.1], [0.9, 0.1], [0.9, 0.9]]).valid, false);
});

test('validateDraftGeometry validates virtual lines, swapping endpoints, nudging and normal vector', () => {
  const line: NormalizedPoint[] = [[0.2, 0.5], [0.8, 0.5]];
  assert.equal(validateDraftGeometry('LINE', line).valid, true);
  assert.equal(validateDraftGeometry('LINE', [[0.5, 0.5], [0.5, 0.5]]).valid, false);
  assert.equal(validateDraftGeometry('LINE', [[0.2, 0.5]]).valid, false);

  const swapped = swapLineEndpoints(line);
  assert.deepEqual(swapped, [[0.8, 0.5], [0.2, 0.5]]);

  const nudged = nudgeVertex(line, 0, -0.5, 0.1);
  assert.deepEqual(nudged[0], [0, 0.6]); // clamped to [0, 1]

  const vec = computeLineDirectionVector([0.2, 0.5], [0.8, 0.5]);
  assert.deepEqual(vec.mid, [0.5, 0.5]);
  assert.ok(Math.abs(vec.normal[0]) < 1e-6);
  assert.ok(Math.abs(vec.normal[1] - 1) < 1e-6);
});
