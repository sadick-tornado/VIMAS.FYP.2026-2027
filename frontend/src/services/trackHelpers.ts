/**
 * F08 — Pure frontend helpers for Object & Track Intelligence.
 *
 * Enforces honest image-relative labels, uncertain-timestamp handling,
 * gap-broken SVG trajectory segments (never bridging across discontinuities),
 * and F08 -> F06 Event Search handoff.
 */

import { createEmptyFilters, type SearchFilterState } from './searchHelpers.ts';

export const IMAGE_DIRECTION_LABELS: Record<string, string> = {
  stationary_in_image: 'Stationary (in image)',
  left_to_right: 'Left → Right (image)',
  right_to_left: 'Right → Left (image)',
  top_to_bottom: 'Top → Bottom (image)',
  bottom_to_top: 'Bottom → Top (image)',
  top_left_to_bottom_right: 'Top-Left → Bottom-Right (image)',
  top_right_to_bottom_left: 'Top-Right → Bottom-Left (image)',
  bottom_left_to_top_right: 'Bottom-Left → Top-Right (image)',
  bottom_right_to_top_left: 'Bottom-Right → Top-Left (image)',
  insufficient_observations: 'Insufficient observations',
};

export interface ContinuityBadgeMeta {
  label: string;
  tone: 'ok' | 'warn' | 'muted';
  explanation: string;
}

export function continuityMeta(status: string): ContinuityBadgeMeta {
  switch (status) {
    case 'continuous':
      return {
        label: 'Continuous',
        tone: 'ok',
        explanation: 'All consecutive observations stay within the configured time gap threshold with authoritative timestamps.',
      };
    case 'fragmented_with_gaps':
      return {
        label: 'Fragmented (gaps)',
        tone: 'warn',
        explanation: 'Contains one or more time gaps exceeding threshold; trajectory is intentionally broken across gaps.',
      };
    case 'uncertain_timeline':
      return {
        label: 'Uncertain timestamps',
        tone: 'warn',
        explanation: 'Contains missing, non-monotonic, or fallback timestamps; authoritative duration is withheld.',
      };
    case 'single_observation':
      return {
        label: 'Single observation',
        tone: 'muted',
        explanation: 'Only one persisted observation exists; duration and movement direction cannot be measured.',
      };
    default:
      return {
        label: 'No observations',
        tone: 'muted',
        explanation: 'No track observations were loaded for this track.',
      };
  }
}

export function formatTrackDuration(
  durationS: number | null | undefined,
  durationStatus?: string,
): string {
  if (durationS === null || durationS === undefined || !Number.isFinite(durationS)) {
    if (durationStatus === 'uncertain_timestamps') return '— (uncertain timestamps)';
    if (durationStatus === 'non_monotonic_timestamps') return '— (non-monotonic timestamps)';
    if (durationStatus === 'single_or_no_observation') return '— (single obs)';
    return '—';
  }
  if (durationS < 60) return `${durationS.toFixed(2)}s`;
  const mins = Math.floor(durationS / 60);
  const rem = durationS - mins * 60;
  return `${mins}m ${rem.toFixed(1)}s`;
}

export interface TrajectorySegmentLike {
  segment_index: number;
  timestamp_uncertain: boolean;
  points: Array<{
    sequence_index: number;
    source_timestamp_s: number | null;
    centroid: { x: number; y: number };
  }>;
}

export interface SvgTrajectoryRenderData {
  segments: Array<{
    segmentIndex: number;
    uncertain: boolean;
    polylinePoints: string;
    coords: Array<{ x: number; y: number; seq: number; ts: number | null }>;
  }>;
  gapConnectors: Array<{
    x1: number;
    y1: number;
    x2: number;
    y2: number;
  }>;
}

/**
 * Project normalized [0..1] x [0..1] trajectory segments into SVG viewport coordinates.
 * Produces SEPARATE polylines per continuous segment and explicit dashed gap connectors
 * between segments so discontinuities are never misrepresented as continuous motion.
 */
export function buildTrajectorySvgData(
  segments: TrajectorySegmentLike[],
  width = 480,
  height = 270,
): SvgTrajectoryRenderData {
  const clamp01 = (v: number) => Math.max(0, Math.min(1, Number.isFinite(v) ? v : 0));
  const renderedSegments = segments.map((seg) => {
    const coords = seg.points.map((pt) => ({
      x: Number((clamp01(pt.centroid.x) * width).toFixed(2)),
      y: Number((clamp01(pt.centroid.y) * height).toFixed(2)),
      seq: pt.sequence_index,
      ts: pt.source_timestamp_s,
    }));
    const polylinePoints = coords.map((c) => `${c.x},${c.y}`).join(' ');
    return {
      segmentIndex: seg.segment_index,
      uncertain: seg.timestamp_uncertain,
      polylinePoints,
      coords,
    };
  });

  const gapConnectors: Array<{ x1: number; y1: number; x2: number; y2: number }> = [];
  for (let i = 1; i < renderedSegments.length; i += 1) {
    const prevCoords = renderedSegments[i - 1].coords;
    const nextCoords = renderedSegments[i].coords;
    if (prevCoords.length > 0 && nextCoords.length > 0) {
      const lastPrev = prevCoords[prevCoords.length - 1];
      const firstNext = nextCoords[0];
      gapConnectors.push({
        x1: lastPrev.x,
        y1: lastPrev.y,
        x2: firstNext.x,
        y2: firstNext.y,
      });
    }
  }

  return { segments: renderedSegments, gapConnectors };
}

/**
 * Build an F06 SearchFilterState pre-populated to inspect all events & evidence linked to one track.
 */
export function buildTrackToSearchHandoff(
  trackId: string,
  opts: { siteId?: string | null; cameraId?: string | null; timezoneName?: string } = {},
): SearchFilterState {
  const base = createEmptyFilters(opts.timezoneName);
  return {
    ...base,
    track_id: trackId,
    site_id: opts.siteId || '',
    camera_id: opts.cameraId || '',
  };
}
