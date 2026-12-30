/**
 * F05 — Pure camera-relative normalized [0.0, 1.0] geometry math & validation helpers.
 *
 * Matches backend ``app/services/analytics/geometry.py`` semantics:
 * - Normalized [0.0, 1.0] top-left image coordinates (+x right, +y down).
 * - Aspect-ratio / letterbox-aware ``object-fit: contain`` coordinate mapping.
 * - Strict polygon validation (3..64 vertices, non-duplicate consecutive vertices,
 *   non-zero area, non-self-intersecting) and virtual line validation (2 distinct points).
 */

export type NormalizedPoint = [number, number];
export type GeometryKind = 'POLYGON' | 'LINE';

export const MIN_POLYGON_VERTICES = 3;
export const MAX_POLYGON_VERTICES = 64;
export const MIN_SEGMENT_LENGTH = 1e-3;
export const MIN_POLYGON_AREA = 1e-5;
const EPS = 1e-9;

export interface ContainRect {
  offsetX: number;
  offsetY: number;
  renderedWidth: number;
  renderedHeight: number;
}

export function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(1, value));
}

export function roundCoord(value: number): number {
  return Math.round(clamp01(value) * 1_000_000) / 1_000_000;
}

/**
 * Compute the rendered image rectangle inside a container using ``object-fit: contain``.
 */
export function computeContainRect(
  containerWidth: number,
  containerHeight: number,
  imageWidth: number,
  imageHeight: number,
): ContainRect {
  if (containerWidth <= 0 || containerHeight <= 0 || imageWidth <= 0 || imageHeight <= 0) {
    return {
      offsetX: 0,
      offsetY: 0,
      renderedWidth: Math.max(1, containerWidth),
      renderedHeight: Math.max(1, containerHeight),
    };
  }
  const containerAspect = containerWidth / containerHeight;
  const imageAspect = imageWidth / imageHeight;

  if (imageAspect > containerAspect) {
    const renderedWidth = containerWidth;
    const renderedHeight = containerWidth / imageAspect;
    return {
      offsetX: 0,
      offsetY: (containerHeight - renderedHeight) / 2,
      renderedWidth,
      renderedHeight,
    };
  }
  const renderedHeight = containerHeight;
  const renderedWidth = containerHeight * imageAspect;
  return {
    offsetX: (containerWidth - renderedWidth) / 2,
    offsetY: 0,
    renderedWidth,
    renderedHeight,
  };
}

/**
 * Map a pointer location inside an ``object-fit: contain`` viewport to normalized [0, 1] image coords.
 */
export function displayToNormalized(
  clientX: number,
  clientY: number,
  containerWidth: number,
  containerHeight: number,
  imageWidth: number,
  imageHeight: number,
): NormalizedPoint {
  const rect = computeContainRect(containerWidth, containerHeight, imageWidth, imageHeight);
  const nx = (clientX - rect.offsetX) / Math.max(EPS, rect.renderedWidth);
  const ny = (clientY - rect.offsetY) / Math.max(EPS, rect.renderedHeight);
  return [roundCoord(nx), roundCoord(ny)];
}

/**
 * Map a normalized [0, 1] point back to pixel coordinates within an ``object-fit: contain`` container.
 */
export function normalizedToDisplay(
  point: NormalizedPoint,
  containerWidth: number,
  containerHeight: number,
  imageWidth: number,
  imageHeight: number,
): { x: number; y: number } {
  const rect = computeContainRect(containerWidth, containerHeight, imageWidth, imageHeight);
  return {
    x: rect.offsetX + clamp01(point[0]) * rect.renderedWidth,
    y: rect.offsetY + clamp01(point[1]) * rect.renderedHeight,
  };
}

function dist(a: NormalizedPoint, b: NormalizedPoint): number {
  return Math.hypot(b[0] - a[0], b[1] - a[1]);
}

function cross(o: NormalizedPoint, a: NormalizedPoint, b: NormalizedPoint): number {
  return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
}

function onSegment(p: NormalizedPoint, a: NormalizedPoint, b: NormalizedPoint): boolean {
  return (
    Math.abs(cross(a, b, p)) <= EPS &&
    p[0] >= Math.min(a[0], b[0]) - EPS &&
    p[0] <= Math.max(a[0], b[0]) + EPS &&
    p[1] >= Math.min(a[1], b[1]) - EPS &&
    p[1] <= Math.max(a[1], b[1]) + EPS
  );
}

export function segmentsIntersect(
  a1: NormalizedPoint,
  a2: NormalizedPoint,
  b1: NormalizedPoint,
  b2: NormalizedPoint,
): boolean {
  const d1 = cross(b1, b2, a1);
  const d2 = cross(b1, b2, a2);
  const d3 = cross(a1, a2, b1);
  const d4 = cross(a1, a2, b2);

  if (((d1 > EPS && d2 < -EPS) || (d1 < -EPS && d2 > EPS)) && ((d3 > EPS && d4 < -EPS) || (d3 < -EPS && d4 > EPS))) {
    return true;
  }
  if (Math.abs(d1) <= EPS && onSegment(a1, b1, b2)) return true;
  if (Math.abs(d2) <= EPS && onSegment(a2, b1, b2)) return true;
  if (Math.abs(d3) <= EPS && onSegment(b1, a1, a2)) return true;
  if (Math.abs(d4) <= EPS && onSegment(b2, a1, a2)) return true;
  return false;
}

export function polygonArea(points: NormalizedPoint[]): number {
  if (points.length < 3) return 0;
  let sum = 0;
  for (let i = 0; i < points.length; i += 1) {
    const [x1, y1] = points[i];
    const [x2, y2] = points[(i + 1) % points.length];
    sum += x1 * y2 - x2 * y1;
  }
  return Math.abs(sum) * 0.5;
}

export interface GeometryValidationResult {
  valid: boolean;
  error: string | null;
}

export function validateDraftGeometry(
  geometryType: GeometryKind,
  points: NormalizedPoint[],
): GeometryValidationResult {
  for (const pt of points) {
    if (
      !Number.isFinite(pt[0]) ||
      !Number.isFinite(pt[1]) ||
      pt[0] < 0 ||
      pt[0] > 1 ||
      pt[1] < 0 ||
      pt[1] > 1
    ) {
      return { valid: false, error: 'All coordinates must remain within normalized [0.0, 1.0] bounds.' };
    }
  }

  if (geometryType === 'LINE') {
    if (points.length !== 2) {
      return { valid: false, error: 'A virtual line requires exactly 2 endpoints (Point A and Point B).' };
    }
    if (dist(points[0], points[1]) < MIN_SEGMENT_LENGTH) {
      return { valid: false, error: 'Virtual line endpoints must be distinct (non-zero length).' };
    }
    return { valid: true, error: null };
  }

  if (points.length < MIN_POLYGON_VERTICES) {
    return { valid: false, error: `A polygon requires at least ${MIN_POLYGON_VERTICES} vertices.` };
  }
  if (points.length > MAX_POLYGON_VERTICES) {
    return { valid: false, error: `A polygon cannot exceed ${MAX_POLYGON_VERTICES} vertices.` };
  }

  const n = points.length;
  for (let i = 0; i < n; i += 1) {
    if (dist(points[i], points[(i + 1) % n]) < MIN_SEGMENT_LENGTH) {
      return { valid: false, error: 'Consecutive polygon vertices cannot be duplicates or zero-length.' };
    }
  }

  if (polygonArea(points) < MIN_POLYGON_AREA) {
    return { valid: false, error: 'Polygon must enclose a non-zero area (points cannot be collinear).' };
  }

  // Non-self-intersection check across non-adjacent edges
  for (let i = 0; i < n; i += 1) {
    const a1 = points[i];
    const a2 = points[(i + 1) % n];
    for (let j = i + 1; j < n; j += 1) {
      const adjacent = j === i || j === (i + 1) % n || i === (j + 1) % n;
      if (adjacent) continue;
      if (segmentsIntersect(a1, a2, points[j], points[(j + 1) % n])) {
        return { valid: false, error: 'Polygon edges must not self-intersect.' };
      }
    }
  }

  return { valid: true, error: null };
}

export function swapLineEndpoints(points: NormalizedPoint[]): NormalizedPoint[] {
  if (points.length !== 2) return points;
  return [points[1], points[0]];
}

export function nudgeVertex(
  points: NormalizedPoint[],
  index: number,
  dx: number,
  dy: number,
): NormalizedPoint[] {
  if (index < 0 || index >= points.length) return points;
  return points.map((pt, i) =>
    i === index ? [roundCoord(pt[0] + dx), roundCoord(pt[1] + dy)] : pt,
  );
}

/**
 * Compute midpoint and unit normal vector for rendering directional A -> B arrow on a virtual line.
 */
export function computeLineDirectionVector(
  a: NormalizedPoint,
  b: NormalizedPoint,
): { mid: NormalizedPoint; normal: NormalizedPoint } {
  const mid: NormalizedPoint = [(a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5];
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const len = Math.hypot(dx, dy) || 1;
  // Matches backend signed_distance_to_line: positive side is (-dy, dx) / len
  return {
    mid,
    normal: [-dy / len, dx / len],
  };
}
