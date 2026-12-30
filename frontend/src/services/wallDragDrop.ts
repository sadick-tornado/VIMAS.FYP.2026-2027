/**
 * Shared drag-and-drop payload helpers and visual video-identity utilities
 * for both the Multi-Video Analysis Wall and the Live Monitoring Camera Wall.
 */

export const MIME_ANALYSIS_JOB = 'application/x-vimas-analysis-job';
export const MIME_ANALYSIS_SLOT = 'application/x-vimas-analysis-slot';
export const MIME_PRIORITY_ITEM = 'application/x-vimas-priority-item';
export const MIME_LIVE_TILE = 'application/x-vimas-live-tile';

export interface PriorityDragPayload {
  eventId: string;
  title: string;
  severity: string;
  cameraInventoryId: string | null;
  jobId: string | null;
  seekSeconds: number;
}

export interface PriorityThumbnailCandidate {
  thumbnail_asset_id?: string | null;
  job_id?: string | null;
}

export interface DataTransferLike {
  types?: readonly string[] | DOMStringList;
  setData(format: string, data: string): void;
  getData(format: string): string;
  effectAllowed?: string;
  dropEffect?: string;
}

export function writeAnalysisJobDrag(
  dt: DataTransferLike | null | undefined,
  jobId: string,
): void {
  if (!dt) return;
  try {
    dt.effectAllowed = 'copyMove';
    dt.setData(MIME_ANALYSIS_JOB, jobId);
    dt.setData('text/plain', `vimas-job:${jobId}`);
  } catch {
    // Ignore restricted drag environments
  }
}

export function readAnalysisJobDrag(
  dt: DataTransferLike | null | undefined,
  fallbackJobId: string | null,
): string | null {
  if (dt) {
    try {
      const direct = dt.getData(MIME_ANALYSIS_JOB).trim();
      if (direct) return direct;
      const plain = dt.getData('text/plain').trim();
      if (plain.startsWith('vimas-job:')) {
        const parsed = plain.slice('vimas-job:'.length).trim();
        if (parsed) return parsed;
      }
    } catch {
      // Fallback to in-memory drag ref
    }
  }
  return fallbackJobId;
}

export function writeAnalysisSlotDrag(
  dt: DataTransferLike | null | undefined,
  slotIndexZeroBased: number,
): void {
  if (!dt) return;
  try {
    dt.effectAllowed = 'move';
    dt.setData(MIME_ANALYSIS_SLOT, String(slotIndexZeroBased));
    dt.setData('text/plain', `vimas-slot:${slotIndexZeroBased}`);
  } catch {
    // Ignore restricted drag environments
  }
}

export function readAnalysisSlotDrag(
  dt: DataTransferLike | null | undefined,
  fallbackSlotIndex: number | null,
): number | null {
  if (dt) {
    try {
      const direct = dt.getData(MIME_ANALYSIS_SLOT).trim();
      if (direct !== '' && Number.isInteger(Number(direct))) {
        return Number(direct);
      }
      const plain = dt.getData('text/plain').trim();
      if (plain.startsWith('vimas-slot:')) {
        const parsed = Number(plain.slice('vimas-slot:'.length).trim());
        if (Number.isInteger(parsed)) return parsed;
      }
    } catch {
      // Fallback to in-memory drag ref
    }
  }
  return fallbackSlotIndex;
}

export function writePriorityItemDrag(
  dt: DataTransferLike | null | undefined,
  payload: PriorityDragPayload,
): void {
  if (!dt) return;
  try {
    dt.effectAllowed = 'copyMove';
    const encoded = JSON.stringify(payload);
    dt.setData(MIME_PRIORITY_ITEM, encoded);
    dt.setData('text/plain', `vimas-priority:${payload.eventId}`);
  } catch {
    // Ignore restricted drag environments
  }
}

export function readPriorityItemDrag(
  dt: DataTransferLike | null | undefined,
  fallback: PriorityDragPayload | null,
): PriorityDragPayload | null {
  if (dt) {
    try {
      const raw = dt.getData(MIME_PRIORITY_ITEM).trim();
      if (raw) {
        const parsed = JSON.parse(raw) as Partial<PriorityDragPayload>;
        if (parsed && typeof parsed.eventId === 'string' && parsed.eventId.length > 0) {
          return {
            eventId: parsed.eventId,
            title: typeof parsed.title === 'string' ? parsed.title : 'Priority Video',
            severity: typeof parsed.severity === 'string' ? parsed.severity : 'medium',
            cameraInventoryId:
              typeof parsed.cameraInventoryId === 'string' && parsed.cameraInventoryId.length > 0
                ? parsed.cameraInventoryId
                : null,
            jobId:
              typeof parsed.jobId === 'string' && parsed.jobId.length > 0
                ? parsed.jobId
                : null,
            seekSeconds:
              typeof parsed.seekSeconds === 'number' && Number.isFinite(parsed.seekSeconds) && parsed.seekSeconds >= 0
                ? parsed.seekSeconds
                : 0,
          };
        }
      }
    } catch {
      // Fall back to React drag ref
    }
  }
  return fallback;
}

/**
 * Generates a short deterministic visual identity badge (e.g. "#04BC") plus
 * optional timestamp so videos sharing an identical filename remain immediately
 * distinguishable at a glance.
 */
export function formatDistinctVideoCode(id: string): string {
  const clean = (id || '').replace(/[^a-zA-Z0-9]/g, '').toUpperCase();
  if (!clean) return '#VID';
  return `#${clean.slice(0, 4)}`;
}

/**
 * Deterministic rich fallback gradient derived from a video/event ID when a
 * thumbnail frame is temporarily unavailable or fails to decode.
 */
const FALLBACK_BACKDROPS = [
  'linear-gradient(135deg, #1b2848 0%, #274060 55%, #162238 100%)',
  'linear-gradient(135deg, #2b1d42 0%, #43285e 55%, #1d1632 100%)',
  'linear-gradient(135deg, #16333c 0%, #1d5260 55%, #11242c 100%)',
  'linear-gradient(135deg, #3a1f2d 0%, #59293e 55%, #23141c 100%)',
  'linear-gradient(135deg, #1f3329 0%, #2a4d3c 55%, #15231d 100%)',
  'linear-gradient(135deg, #33271a 0%, #523d23 55%, #221912 100%)',
] as const;

export function deterministicVideoBackdrop(seed: string): string {
  let hash = 0;
  for (let i = 0; i < seed.length; i += 1) {
    hash = (hash * 31 + seed.charCodeAt(i)) >>> 0;
  }
  return FALLBACK_BACKDROPS[hash % FALLBACK_BACKDROPS.length];
}

/**
 * Resolves the best representative preview image URL for a Live Monitoring
 * Priority Alert card: prefers a real attached event snapshot asset, then falls
 * back to the linked analyzed video's cached opening-frame thumbnail.
 */
export function resolvePriorityCardThumbnailUrl(
  card: PriorityThumbnailCandidate,
  builders: {
    evidenceContentUrl: (assetId: string) => string;
    analysisThumbnailUrl: (jobId: string, variant?: 'source' | 'annotated') => string;
  },
): string | null {
  if (card.thumbnail_asset_id) {
    return builders.evidenceContentUrl(card.thumbnail_asset_id);
  }
  if (card.job_id) {
    return builders.analysisThumbnailUrl(card.job_id, 'source');
  }
  return null;
}
