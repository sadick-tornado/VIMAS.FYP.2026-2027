/**
 * Real-time Contextual Video Information Narration Engine for VIMAS Live Streaming.
 *
 * Converts incoming live WebSocket `detection.update` frames and `event` alerts into
 * human-readable, spatially aware, deduplicated `ContextualFeedItem[]` and
 * `ContextualSceneSnapshot[]` streams compatible with `<ContextualVideoOverlay />`.
 *
 * Works identically for Single-Camera Live Streaming (`LiveMonitor`) and Multi-Camera
 * Live Wall (`CameraWall`), with automatic Viewer plate masking (`T *** ABC`).
 */

import type {
  ContextualFeedItem,
  ContextualFeedResponse,
  ContextualSceneSnapshot,
} from './api.ts';

export interface LiveDetectionInput {
  class_id?: number;
  class_name?: string;
  confidence?: number;
  source_model?: string;
  tracking_id?: string | number | null;
  plate_text?: string | null;
  plate_confidence?: number | null;
  vehicle_color?: string | null;
  vehicle_type?: string | null;
  bbox?: {
    x1?: number;
    y1?: number;
    x2?: number;
    y2?: number;
  };
}

export interface LiveDetectionFrameInput {
  camera_id: string;
  camera_name?: string;
  detections: LiveDetectionInput[];
  frame_width?: number;
  frame_height?: number;
  timestamp?: string;
}

export interface LiveAlertEventInput {
  title?: string;
  event_type?: string;
  severity?: string;
  explanation?: string;
  occurred_at?: string;
  watchlist_label?: string;
  watchlist_category?: string;
}

export interface LiveCameraContextState {
  cameraId: string;
  cameraName: string;
  startedAtMs: number;
  latestElapsedSec: number;
  frameCount: number;
  frameWidth: number;
  frameHeight: number;
  itemSeq: number;
  prevCounts: Record<string, number>;
  prevTotal: number;
  seenTracks: string[];
  seenPlates: string[];
  lastActivityNarratedMs: number;
  lastHazardNarratedMs: number;
  quietAnnounced: boolean;
  items: ContextualFeedItem[];
  snapshots: ContextualSceneSnapshot[];
}

const VEHICLE_CLASSES = new Set(['car', 'truck', 'bus', 'motorcycle', 'van', 'suv', 'bicycle']);
const HAZARD_CLASSES = new Set(['fire', 'smoke']);
const MAX_ROLLING_ITEMS = 120;
const MAX_ROLLING_SNAPSHOTS = 120;

const PLURAL_MAP: Record<string, string> = {
  person: 'people',
  bus: 'buses',
  truck: 'trucks',
  car: 'cars',
  motorcycle: 'motorcycles',
  bicycle: 'bicycles',
  fire: 'fire spots',
  smoke: 'smoke plumes',
  'traffic light': 'traffic lights',
};

function pluralize(cls: string, count: number): string {
  const low = cls.trim().toLowerCase();
  if (count === 1) return low;
  if (PLURAL_MAP[low]) return PLURAL_MAP[low];
  if (/(s|x|ch|sh)$/.test(low)) return `${low}es`;
  return `${low}s`;
}

export function maskLivePlateForViewer(raw: string | null | undefined): string {
  const clean = String(raw || '').trim();
  if (!clean) return '';
  const parts = clean.split(/\s+/);
  if (parts.length >= 3) {
    return `${parts[0]} ${'*'.repeat(Math.max(3, parts[1].length))} ${parts.slice(2).join(' ')}`;
  }
  if (clean.length <= 3) return '***';
  return `${clean[0]}${'*'.repeat(Math.max(3, clean.length - 3))}${clean.slice(-2)}`;
}

function formatClock(ms: number): string {
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return 'LIVE';
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function confidencePhrase(conf: number): string {
  if (conf >= 0.85) return 'high confidence';
  if (conf >= 0.6) return 'moderate confidence';
  return 'low confidence';
}

function spatialPhrase(bbox?: LiveDetectionInput['bbox'], fw = 0, fh = 0): string {
  if (!bbox) return '';
  const x1 = Number(bbox.x1);
  const y1 = Number(bbox.y1);
  const x2 = Number(bbox.x2);
  const y2 = Number(bbox.y2);
  if (!Number.isFinite(x1) || !Number.isFinite(y1) || !Number.isFinite(x2) || !Number.isFinite(y2)) {
    return '';
  }
  if (x2 <= x1 || y2 <= y1) return '';
  let cx = (x1 + x2) / 2;
  let cy = (y1 + y2) / 2;
  if (x2 > 1.5 || y2 > 1.5) {
    if (fw > 0 && fh > 0) {
      cx /= fw;
      cy /= fh;
    } else {
      return '';
    }
  }
  const horiz = cx < 0.34 ? 'on the left' : cx > 0.66 ? 'on the right' : 'near the center';
  const vert = cy < 0.32 ? 'in the background' : cy > 0.7 ? 'in the foreground' : '';
  if (vert && horiz === 'near the center') return vert;
  if (vert) return `${horiz}, ${vert}`;
  return horiz;
}

function describeCounts(counts: Record<string, number>, maxParts = 3): string {
  const entries = Object.entries(counts)
    .filter(([, c]) => c > 0)
    .sort((a, b) => b[1] - a[1]);
  if (entries.length === 0) return 'No active objects';
  return entries
    .slice(0, maxParts)
    .map(([cls, c]) => `${c} ${pluralize(cls, c)}`)
    .join(', ');
}

function titleCase(s: string): string {
  if (!s) return '';
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function createLiveCameraContextState(
  cameraId: string,
  cameraName = '',
  startedAtMs = Date.now(),
): LiveCameraContextState {
  return {
    cameraId,
    cameraName: cameraName || `Camera ${cameraId}`,
    startedAtMs,
    latestElapsedSec: 0,
    frameCount: 0,
    frameWidth: 0,
    frameHeight: 0,
    itemSeq: 0,
    prevCounts: {},
    prevTotal: 0,
    seenTracks: [],
    seenPlates: [],
    lastActivityNarratedMs: -10000,
    lastHazardNarratedMs: -10000,
    quietAnnounced: false,
    items: [],
    snapshots: [],
  };
}

/**
 * Ingest a live WebSocket detection frame into rolling human-readable contextual narration.
 */
export function ingestLiveDetectionFrame(
  prev: LiveCameraContextState,
  frame: LiveDetectionFrameInput,
  options: { maskPlates?: boolean; nowMs?: number } = {},
): LiveCameraContextState {
  const parsedTs = frame.timestamp ? Date.parse(frame.timestamp) : Number.NaN;
  const nowMs = Number.isFinite(parsedTs) ? parsedTs : (options.nowMs ?? Date.now());
  const startedAtMs = prev.frameCount === 0 ? Math.min(prev.startedAtMs, nowMs) : prev.startedAtMs;
  const elapsedSec = Number(Math.max(prev.latestElapsedSec, (nowMs - startedAtMs) / 1000).toFixed(2));
  const frameNum = prev.frameCount + 1;
  const maskPlates = Boolean(options.maskPlates);

  const fw = typeof frame.frame_width === 'number' && frame.frame_width > 0 ? frame.frame_width : prev.frameWidth;
  const fh = typeof frame.frame_height === 'number' && frame.frame_height > 0 ? frame.frame_height : prev.frameHeight;

  const dets = Array.isArray(frame.detections) ? frame.detections : [];
  const counts: Record<string, number> = {};
  const activePlates: string[] = [];
  const hazardDets: LiveDetectionInput[] = [];
  const vehicleDets: LiveDetectionInput[] = [];
  const personDets: LiveDetectionInput[] = [];

  const seenTrackSet = new Set(prev.seenTracks);
  const seenPlateSet = new Set(prev.seenPlates);
  const newTrackClasses: string[] = [];

  const nextItems = [...prev.items];
  let seq = prev.itemSeq;
  const clockStr = formatClock(nowMs);

  const pushItem = (item: Omit<ContextualFeedItem, 'id'>) => {
    seq += 1;
    nextItems.push({ ...item, id: `live-${prev.cameraId}-${seq}` });
  };

  for (const d of dets) {
    const cname = String(d.class_name || 'object').trim().toLowerCase();
    counts[cname] = (counts[cname] || 0) + 1;

    if (d.tracking_id !== undefined && d.tracking_id !== null && String(d.tracking_id) !== '') {
      const tkey = `${cname}:${d.tracking_id}`;
      if (!seenTrackSet.has(tkey)) {
        seenTrackSet.add(tkey);
        newTrackClasses.push(cname);
      }
    }

    const rawPlate = String(d.plate_text || '').trim();
    if (rawPlate) {
      const shownPlate = maskPlates ? maskLivePlateForViewer(rawPlate) : rawPlate;
      if (shownPlate) {
        if (!activePlates.includes(shownPlate)) activePlates.push(shownPlate);
        const plateKey = shownPlate.toUpperCase();
        if (!seenPlateSet.has(plateKey)) {
          seenPlateSet.add(plateKey);
          const vcol = String(d.vehicle_color || '').trim().toLowerCase();
          const vtyp = String(d.vehicle_type || cname).trim().toLowerCase();
          const vdesc = vcol ? `${titleCase(vcol)} ${vtyp}` : titleCase(vtyp);
          const where = spatialPhrase(d.bbox, fw, fh);
          const pconf =
            typeof d.plate_confidence === 'number' && Number.isFinite(d.plate_confidence)
              ? ` · ${Math.round(d.plate_confidence * 100)}%`
              : '';
          pushItem({
            timestamp_s: elapsedSec,
            end_timestamp_s: elapsedSec + 3.0,
            category: 'plate',
            severity: 'info',
            channel: 'right',
            headline: `License plate ${shownPlate}`,
            detail: `${vdesc} ${where || 'in view'} read as ${shownPlate} (live model-proposed read).`,
            meta_label: `${clockStr}${pconf}`,
          });
        }
      }
    }

    if (HAZARD_CLASSES.has(cname) || d.source_model === 'fire_smoke') {
      hazardDets.push(d);
    } else if (VEHICLE_CLASSES.has(cname)) {
      vehicleDets.push(d);
    } else if (cname === 'person') {
      personDets.push(d);
    }
  }

  const totalNow = Object.values(counts).reduce((a, b) => a + b, 0);
  const summary = describeCounts(counts, 3);

  const nextSnapshots: ContextualSceneSnapshot[] = [
    ...prev.snapshots,
    {
      timestamp_s: elapsedSec,
      frame: frameNum,
      total_objects: totalNow,
      class_counts: counts,
      active_plates: activePlates.slice(0, 4),
      hazard_active: hazardDets.length > 0,
      summary,
    },
  ].slice(-MAX_ROLLING_SNAPSHOTS);

  let lastHazardNarratedMs = prev.lastHazardNarratedMs;
  let lastActivityNarratedMs = prev.lastActivityNarratedMs;
  let quietAnnounced = prev.quietAnnounced;

  // 1. Live Hazard Narration (Fire / Smoke prioritized immediately)
  const newHazardClass = Array.from(HAZARD_CLASSES).some(
    (c) => (counts[c] || 0) > 0 && !(prev.prevCounts[c] > 0),
  );
  if (hazardDets.length > 0 && (nowMs - lastHazardNarratedMs >= 2200 || newHazardClass)) {
    const topH = hazardDets.reduce((best, cur) =>
      (cur.confidence || 0) > (best.confidence || 0) ? cur : best,
    );
    const hCls = String(topH.class_name || 'hazard').toLowerCase();
    const hConf = Number(topH.confidence || 0);
    const hCount = counts[hCls] || 1;
    const where = spatialPhrase(topH.bbox, fw, fh);
    pushItem({
      timestamp_s: elapsedSec,
      end_timestamp_s: elapsedSec + 3.0,
      category: 'hazard',
      severity: hCls === 'fire' ? 'critical' : 'warn',
      channel: 'right',
      headline: hCount === 1 ? `${titleCase(hCls)} detected live` : `${hCount} ${pluralize(hCls, hCount)} detected`,
      detail: `${titleCase(hCls)} spotted ${where || 'in camera view'} with ${confidencePhrase(hConf)} (${Math.round(hConf * 100)}%).`,
      meta_label: `${clockStr} · Live`,
    });
    lastHazardNarratedMs = nowMs;
  }

  // 2. Live Scene Transitions & Human-Readable Activity Narration
  if (totalNow === 0) {
    if (prev.prevTotal > 0 && !quietAnnounced) {
      pushItem({
        timestamp_s: elapsedSec,
        end_timestamp_s: elapsedSec + 2.0,
        category: 'summary',
        severity: 'neutral',
        channel: 'left',
        headline: 'Scene cleared',
        detail: 'Tracked objects left the live view; monitored area is currently clear.',
        meta_label: clockStr,
      });
      quietAnnounced = true;
    } else if (prev.frameCount === 0) {
      pushItem({
        timestamp_s: elapsedSec,
        end_timestamp_s: elapsedSec + 2.0,
        category: 'summary',
        severity: 'neutral',
        channel: 'left',
        headline: 'Live stream active',
        detail: 'Monitoring live feed — area is currently quiet with no detections.',
        meta_label: clockStr,
      });
      quietAnnounced = true;
    }
  } else {
    quietAnnounced = false;
    const prevKeys = Object.keys(prev.prevCounts).sort().join(',');
    const curKeys = Object.keys(counts).sort().join(',');
    const meaningfulDelta =
      prev.frameCount === 0 ||
      prev.prevTotal === 0 ||
      Math.abs(totalNow - prev.prevTotal) >= 2 ||
      newTrackClasses.length > 0 ||
      prevKeys !== curKeys;

    if (meaningfulDelta && (nowMs - lastActivityNarratedMs >= 1500 || prev.frameCount === 0)) {
      let headline = '';
      let detail = '';
      let category = 'summary';

      if (vehicleDets.length > 0 && personDets.length > 0) {
        const vCnt = vehicleDets.length;
        const pCnt = personDets.length;
        const topV = vehicleDets.reduce((b, c) => ((c.confidence || 0) > (b.confidence || 0) ? c : b));
        const vcol = String(topV.vehicle_color || '').trim().toLowerCase();
        const vname = String(topV.class_name || 'vehicle').toLowerCase();
        const where = spatialPhrase(topV.bbox, fw, fh);
        headline = `${vCnt} ${pluralize('vehicle', vCnt)} & ${pCnt} ${pluralize('person', pCnt)}`;
        detail = `Live activity — ${vcol ? `${vcol} ` : ''}${vname} ${where || 'in view'} alongside ${pCnt} ${pluralize('person', pCnt)}.`;
        category = 'vehicle';
      } else if (vehicleDets.length > 0) {
        const vCnt = vehicleDets.length;
        const topV = vehicleDets.reduce((b, c) => ((c.confidence || 0) > (b.confidence || 0) ? c : b));
        const vcol = String(topV.vehicle_color || '').trim().toLowerCase();
        const vname = String(topV.class_name || 'vehicle').toLowerCase();
        const where = spatialPhrase(topV.bbox, fw, fh);
        if (vCnt === 1) {
          headline = `${vcol ? `${titleCase(vcol)} ` : ''}${titleCase(vname)} in view`;
          detail = `A ${vcol ? `${vcol} ` : ''}${vname} is moving ${where || 'through the camera view'} (${Math.round((topV.confidence || 0) * 100)}% confidence).`;
        } else {
          const vc: Record<string, number> = {};
          for (const v of vehicleDets) {
            const k = String(v.class_name || 'vehicle').toLowerCase();
            vc[k] = (vc[k] || 0) + 1;
          }
          headline = `${vCnt} vehicles in view`;
          detail = `Live traffic: ${describeCounts(vc, 3)} moving across the frame.`;
        }
        category = 'vehicle';
      } else if (personDets.length > 0) {
        const pCnt = personDets.length;
        const topP = personDets.reduce((b, c) => ((c.confidence || 0) > (b.confidence || 0) ? c : b));
        const where = spatialPhrase(topP.bbox, fw, fh);
        headline = pCnt === 1 ? 'Person spotted' : `${pCnt} people in view`;
        detail =
          (prev.prevCounts.person || 0) === 0
            ? `${pCnt === 1 ? 'A person' : `${pCnt} people`} entered view ${where || 'in frame'}.`
            : `${pCnt === 1 ? '1 person' : `${pCnt} people`} tracked ${where || 'across frame'}.`;
        category = 'person';
      } else {
        const topO = dets.reduce((b, c) => ((c.confidence || 0) > (b.confidence || 0) ? c : b));
        const oname = String(topO.class_name || 'object').toLowerCase();
        const where = spatialPhrase(topO.bbox, fw, fh);
        headline = `${titleCase(oname)} detected`;
        detail = `${titleCase(describeCounts(counts, 3))} visible ${where || 'in view'}.`;
        category = 'summary';
      }

      const topConf = dets.reduce((m, d) => Math.max(m, Number(d.confidence || 0)), 0);
      pushItem({
        timestamp_s: elapsedSec,
        end_timestamp_s: elapsedSec + 2.5,
        category,
        severity: totalNow >= 4 ? 'info' : 'neutral',
        channel: 'left',
        headline,
        detail: detail.replace(/\s+/g, ' ').trim(),
        meta_label: `${clockStr} · ${Math.round(topConf * 100)}%`,
      });
      lastActivityNarratedMs = nowMs;
    }
  }

  return {
    cameraId: prev.cameraId,
    cameraName: frame.camera_name || prev.cameraName,
    startedAtMs,
    latestElapsedSec: elapsedSec,
    frameCount: frameNum,
    frameWidth: fw,
    frameHeight: fh,
    itemSeq: seq,
    prevCounts: counts,
    prevTotal: totalNow,
    seenTracks: Array.from(seenTrackSet).slice(-200),
    seenPlates: Array.from(seenPlateSet).slice(-100),
    lastActivityNarratedMs,
    lastHazardNarratedMs,
    quietAnnounced,
    items: nextItems.slice(-MAX_ROLLING_ITEMS),
    snapshots: nextSnapshots,
  };
}

/**
 * Ingest a live rule/watchlist/spatial alert event into the right-side highlights stream.
 */
export function ingestLiveAlertEvent(
  prev: LiveCameraContextState,
  ev: LiveAlertEventInput,
  nowMs = Date.now(),
): LiveCameraContextState {
  const elapsedSec = Number(Math.max(prev.latestElapsedSec, (nowMs - prev.startedAtMs) / 1000).toFixed(2));
  const seq = prev.itemSeq + 1;
  const sevRaw = String(ev.severity || '').toLowerCase();
  const severity =
    sevRaw === 'critical' || sevRaw === 'high'
      ? 'critical'
      : sevRaw === 'medium' || ev.watchlist_category === 'ATTENTION_ALERT'
        ? 'warn'
        : 'info';
  const headline =
    ev.title ||
    (ev.watchlist_label ? `Watchlist match: ${ev.watchlist_label}` : null) ||
    ev.event_type ||
    'Live monitoring alert';
  const detail =
    ev.explanation ||
    'Real-time monitoring alert triggered — verify directly on live camera feed.';

  const item: ContextualFeedItem = {
    id: `live-ev-${prev.cameraId}-${seq}`,
    timestamp_s: elapsedSec,
    end_timestamp_s: elapsedSec + 4.0,
    category: ev.watchlist_label ? 'plate' : 'event',
    severity,
    channel: 'right',
    headline: headline.slice(0, 72),
    detail: detail.slice(0, 160),
    meta_label: `${formatClock(nowMs)} · Alert`,
  };

  return {
    ...prev,
    latestElapsedSec: elapsedSec,
    itemSeq: seq,
    items: [...prev.items, item].slice(-MAX_ROLLING_ITEMS),
  };
}

export function toLiveContextualFeedResponse(
  state: LiveCameraContextState,
  plateMasked: boolean,
): ContextualFeedResponse {
  const orientation =
    state.frameWidth > 0 && state.frameHeight > 0 && state.frameHeight > state.frameWidth
      ? 'portrait'
      : 'landscape';
  return {
    job_id: `live:${state.cameraId}`,
    source_filename: state.cameraName,
    source_artifact: 'live_stream',
    model_name: 'Live Multi-Model Pipeline',
    duration_seconds: state.latestElapsedSec,
    width: state.frameWidth || null,
    height: state.frameHeight || null,
    orientation,
    plate_masked: plateMasked,
    total_items: state.items.length,
    items: state.items,
    snapshots: state.snapshots,
  };
}

export function buildLiveSessionExportPayload(
  state: LiveCameraContextState,
  activeModelNames: string[],
): Record<string, unknown> {
  return {
    export_format: 'vimas-live-session-json',
    exported_at: new Date().toISOString(),
    camera_id: state.cameraId,
    camera_name: state.cameraName,
    active_models: activeModelNames,
    frame_dimensions:
      state.frameWidth > 0 && state.frameHeight > 0
        ? { width: state.frameWidth, height: state.frameHeight }
        : null,
    telemetry_frames_observed: state.frameCount,
    elapsed_seconds: state.latestElapsedSec,
    contextual_timeline: state.items,
    scene_snapshots: state.snapshots,
  };
}
