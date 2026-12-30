/**
 * Central typed manifest for all VIMAS local visual assets.
 *
 * All files live under `frontend/public/assets/vimas/` (served at `/assets/vimas/...`).
 * Every entry in `VIMAS_ASSETS` MUST correspond to a real verified file on disk.
 * Do not add external URLs, base64 strings, or ungenerated paths here.
 *
 * Illustrative images communicate the physical environments VIMAS is intended to monitor;
 * they do not claim or imply that every illustrated scenario is autonomously detected.
 */

export type VimasAssetCategory = 'login' | 'scenarios' | 'sites';

export type VimasAssetKey =
  | 'home-monitoring'
  | 'office-monitoring'
  | 'mall-monitoring'
  | 'school-monitoring'
  | 'hospital-monitoring'
  | 'industrial-safety'
  | 'warehouse-monitoring'
  | 'parking-monitoring'
  | 'apartment-monitoring'
  | 'retail-monitoring'
  | 'transport-terminal'
  | 'security-operations'
  | 'fire-smoke-awareness'
  | 'entrance-monitoring';

export interface VimasVisualAsset {
  key: VimasAssetKey;
  /** Public URL path served from `frontend/public`. */
  src: string;
  /** Relative path beneath `frontend/public/assets/vimas/`. */
  relativePath: string;
  category: VimasAssetCategory;
  width: number;
  height: number;
  format: 'webp';
  alt: string;
  intendedUse: string;
}

export const VIMAS_ASSET_ROOT = '/assets/vimas';

export const VIMAS_ASSETS: Record<VimasAssetKey, VimasVisualAsset> = {
  'home-monitoring': {
    key: 'home-monitoring',
    src: `${VIMAS_ASSET_ROOT}/login/home-monitoring.webp`,
    relativePath: 'login/home-monitoring.webp',
    category: 'login',
    width: 1280,
    height: 720,
    format: 'webp',
    alt: 'Contemporary family home exterior at early evening with warm interior light, driveway, garden, and a discreet entrance camera.',
    intendedUse: 'Login carousel slide and Home / Residential site configuration preview.',
  },
  'office-monitoring': {
    key: 'office-monitoring',
    src: `${VIMAS_ASSET_ROOT}/login/office-monitoring.webp`,
    relativePath: 'login/office-monitoring.webp',
    category: 'login',
    width: 1280,
    height: 720,
    format: 'webp',
    alt: 'Modern multi-storey glass-and-concrete office building with a clear reception entrance and discreet exterior camera.',
    intendedUse: 'Login carousel slide and Office site configuration preview.',
  },
  'mall-monitoring': {
    key: 'mall-monitoring',
    src: `${VIMAS_ASSET_ROOT}/login/mall-monitoring.webp`,
    relativePath: 'login/mall-monitoring.webp',
    category: 'login',
    width: 1280,
    height: 720,
    format: 'webp',
    alt: 'Spacious multi-level shopping mall atrium with escalators, bright skylight roof, and a discreet ceiling-mounted camera.',
    intendedUse: 'Login carousel slide and Mall / Shopping Centre site configuration preview.',
  },
  'school-monitoring': {
    key: 'school-monitoring',
    src: `${VIMAS_ASSET_ROOT}/login/school-monitoring.webp`,
    relativePath: 'login/school-monitoring.webp',
    category: 'login',
    width: 1280,
    height: 720,
    format: 'webp',
    alt: 'Well-maintained contemporary school campus with academic buildings, landscaped courtyard, pedestrian paths, and an entrance camera.',
    intendedUse: 'Login carousel slide and School campus site configuration preview.',
  },
  'hospital-monitoring': {
    key: 'hospital-monitoring',
    src: `${VIMAS_ASSET_ROOT}/login/hospital-monitoring.webp`,
    relativePath: 'login/hospital-monitoring.webp',
    category: 'login',
    width: 1280,
    height: 720,
    format: 'webp',
    alt: 'Clean modern hospital reception corridor and organised waiting area with clear circulation space and a discreet ceiling camera.',
    intendedUse: 'Login carousel slide and Hospital / Healthcare site configuration preview.',
  },
  'industrial-safety': {
    key: 'industrial-safety',
    src: `${VIMAS_ASSET_ROOT}/login/industrial-safety.webp`,
    relativePath: 'login/industrial-safety.webp',
    category: 'login',
    width: 1280,
    height: 720,
    format: 'webp',
    alt: 'Organised modern industrial production floor with steel beams, clean marked walkways, and a column-mounted camera.',
    intendedUse: 'Login carousel slide and Factory / Industrial site configuration preview.',
  },
  'warehouse-monitoring': {
    key: 'warehouse-monitoring',
    src: `${VIMAS_ASSET_ROOT}/login/warehouse-monitoring.webp`,
    relativePath: 'login/warehouse-monitoring.webp',
    category: 'login',
    width: 1280,
    height: 720,
    format: 'webp',
    alt: 'Large logistics warehouse interior with tall storage racks, central aisle perspective, and a column-mounted camera.',
    intendedUse: 'Login carousel slide and Warehouse site configuration preview.',
  },
  'parking-monitoring': {
    key: 'parking-monitoring',
    src: `${VIMAS_ASSET_ROOT}/login/parking-monitoring.webp`,
    relativePath: 'login/parking-monitoring.webp',
    category: 'login',
    width: 1280,
    height: 720,
    format: 'webp',
    alt: 'Clean modern commercial parking facility with clear vehicle lanes, boom barriers, parked vehicles, and column-mounted cameras.',
    intendedUse: 'Login carousel slide and Parking Facility site configuration preview.',
  },
  'apartment-monitoring': {
    key: 'apartment-monitoring',
    src: `${VIMAS_ASSET_ROOT}/login/apartment-monitoring.webp`,
    relativePath: 'login/apartment-monitoring.webp',
    category: 'login',
    width: 1280,
    height: 720,
    format: 'webp',
    alt: 'Contemporary apartment complex courtyard with landscaped pedestrian walkways, balconies, and a shared entrance camera.',
    intendedUse: 'Login carousel slide and residential complex visual asset.',
  },
  'retail-monitoring': {
    key: 'retail-monitoring',
    src: `${VIMAS_ASSET_ROOT}/login/retail-monitoring.webp`,
    relativePath: 'login/retail-monitoring.webp',
    category: 'login',
    width: 1280,
    height: 720,
    format: 'webp',
    alt: 'Organised modern retail interior with clean product aisles, checkout counters, and a discreet ceiling-mounted camera.',
    intendedUse: 'Login carousel slide and retail visual asset.',
  },
  'transport-terminal': {
    key: 'transport-terminal',
    src: `${VIMAS_ASSET_ROOT}/login/transport-terminal.webp`,
    relativePath: 'login/transport-terminal.webp',
    category: 'login',
    width: 1280,
    height: 720,
    format: 'webp',
    alt: 'Spacious modern urban bus terminal concourse with sheltered platforms, steel roof structure, and an overhead security camera.',
    intendedUse: 'Login carousel slide and Traffic / Road & Transport Hub site configuration preview.',
  },
  'security-operations': {
    key: 'security-operations',
    src: `${VIMAS_ASSET_ROOT}/login/security-operations.webp`,
    relativePath: 'login/security-operations.webp',
    category: 'login',
    width: 1280,
    height: 720,
    format: 'webp',
    alt: 'Calm security operations room showing an operator from behind viewing a curved wall of soft-focus monitoring displays.',
    intendedUse: 'Login carousel slide illustrating human-in-the-loop operations monitoring.',
  },
  'fire-smoke-awareness': {
    key: 'fire-smoke-awareness',
    src: `${VIMAS_ASSET_ROOT}/scenarios/fire-smoke-awareness.webp`,
    relativePath: 'scenarios/fire-smoke-awareness.webp',
    category: 'scenarios',
    width: 1280,
    height: 720,
    format: 'webp',
    alt: 'Clean electrical utility room with a ceiling camera and a faint early wisp of smoke near background equipment being visually verified.',
    intendedUse: 'Login storytelling slide illustrating early visual fire & smoke awareness.',
  },
  'entrance-monitoring': {
    key: 'entrance-monitoring',
    src: `${VIMAS_ASSET_ROOT}/scenarios/entrance-monitoring.webp`,
    relativePath: 'scenarios/entrance-monitoring.webp',
    category: 'scenarios',
    width: 1280,
    height: 720,
    format: 'webp',
    alt: 'Contemporary commercial facility glass entrance, reception lobby, pedestrian walkway, and a discreet canopy-mounted camera.',
    intendedUse: 'Shared-access scenario visual and neutral generic-site fallback asset.',
  },
};

export interface LoginStorySlide {
  id: string;
  assetKey: VimasAssetKey;
  /** Local browser-playable H.264 MP4 showcase clip (<= 10 seconds). */
  videoSrc: string;
  /** Exact clip duration in seconds (strictly <= 10s). */
  durationSec: number;
  eyebrow: string;
  title: string;
  caption: string;
}

export const LOGIN_CAROUSEL_INTERVAL_MS = 8000;

export const LOGIN_STORY_SLIDES: LoginStorySlide[] = [
  {
    id: 'fire-smoke-alert',
    assetKey: 'fire-smoke-awareness',
    videoSrc: `${VIMAS_ASSET_ROOT}/videos/01-fire-smoke-alert.mp4`,
    durationSec: 8,
    eyebrow: 'FIRE & SMOKE DETECTION',
    title: 'Early smoke hazard lock & rapid alert',
    caption: 'Dual-model AI locks onto smoke plumes and personnel, saves clip evidence, and dispatches high-priority alerts.',
  },
  {
    id: 'car-parking-bay',
    assetKey: 'parking-monitoring',
    videoSrc: `${VIMAS_ASSET_ROOT}/videos/02-car-parking-bay.mp4`,
    durationSec: 8,
    eyebrow: 'PARKING BAY MONITORING',
    title: 'Vehicle tracking & bay occupancy alerts',
    caption: 'Detects parked cars across defined bay polygons, tracks live occupancy counts, and notifies when thresholds fill.',
  },
  {
    id: 'plate-zoom-capture',
    assetKey: 'parking-monitoring',
    videoSrc: `${VIMAS_ASSET_ROOT}/videos/03-plate-zoom-capture.mp4`,
    durationSec: 8,
    eyebrow: 'PLATE CAPTURE PREVIEW',
    title: 'Zoom-out vehicle & plate capture workflow',
    caption: 'Illustrative preview showing plate-region lock, smooth zoom-out to full vehicle context, and logged gate alert.',
  },
  {
    id: 'entrance-line-crossing',
    assetKey: 'entrance-monitoring',
    videoSrc: `${VIMAS_ASSET_ROOT}/videos/04-entrance-line-crossing.mp4`,
    durationSec: 8,
    eyebrow: 'VIRTUAL LINE CROSSING',
    title: 'Directional entry counting at main doors',
    caption: 'Tracks pedestrians crossing camera-relative virtual tripwires and fires instant directional entry alerts.',
  },
  {
    id: 'warehouse-forklift-zone',
    assetKey: 'warehouse-monitoring',
    videoSrc: `${VIMAS_ASSET_ROOT}/videos/05-warehouse-forklift-zone.mp4`,
    durationSec: 8,
    eyebrow: 'RESTRICTED ZONE & PROXIMITY',
    title: 'Forklift & worker aisle safety alerting',
    caption: 'Highlights restricted storage aisles, tracks worker-equipment proximity, and dispatches safety alerts immediately.',
  },
  {
    id: 'retail-dwell-counter',
    assetKey: 'retail-monitoring',
    videoSrc: `${VIMAS_ASSET_ROOT}/videos/06-retail-dwell-counter.mp4`,
    durationSec: 8,
    eyebrow: 'ZONE DWELL INTELLIGENCE',
    title: 'Extended dwell timer & distinct track counts',
    caption: 'Measures continuous dwell duration per tracked person inside monitored aisles and flags threshold breaches.',
  },
  {
    id: 'industrial-safety-walkway',
    assetKey: 'industrial-safety',
    videoSrc: `${VIMAS_ASSET_ROOT}/videos/07-industrial-safety-walkway.mp4`,
    durationSec: 8,
    eyebrow: 'DUAL-MODEL INDUSTRIAL SAFETY',
    title: 'Simultaneous walkway & smoke watch',
    caption: 'Runs general object detection alongside Fire/Smoke ONNX on CPU to keep plant floors monitored locally.',
  },
  {
    id: 'transit-bus-crowd-count',
    assetKey: 'transport-terminal',
    videoSrc: `${VIMAS_ASSET_ROOT}/videos/08-transit-bus-crowd-count.mp4`,
    durationSec: 8,
    eyebrow: 'TRANSIT & CROWD COUNTS',
    title: 'Multi-class bus & commuter activity alerts',
    caption: 'Counts distinct buses and pedestrians across concourses to surface peak-activity alerts in real time.',
  },
  {
    id: 'home-perimeter-night',
    assetKey: 'home-monitoring',
    videoSrc: `${VIMAS_ASSET_ROOT}/videos/09-home-perimeter-night.mp4`,
    durationSec: 8,
    eyebrow: 'SCHEDULED HOME PERIMETER',
    title: 'Night-schedule driveway & porch alerts',
    caption: 'Arms driveway polygons and porch entry lines on custom schedules, saving snapshots locally on triggers.',
  },
  {
    id: 'operator-alert-dispatch',
    assetKey: 'security-operations',
    videoSrc: `${VIMAS_ASSET_ROOT}/videos/10-operator-alert-dispatch.mp4`,
    durationSec: 8,
    eyebrow: 'PRIORITY ALERT DISPATCH',
    title: 'Explainable priority routing to operators',
    caption: 'Packages snapshots and clips into prioritized operator alerts, separating AI proposals from human review.',
  },
];

/**
 * Neutral generic-site fallback used for `OTHER`, unmapped backend types
 * (such as `STADIUM` or `FARM` until dedicated images exist), and unknown inputs.
 */
export const GENERIC_SITE_FALLBACK_KEY: VimasAssetKey = 'entrance-monitoring';

/**
 * Maps real VIMAS backend `SiteType` values (and common aliases) to verified local assets.
 * Reuses existing library files by reference rather than duplicating binaries across folders.
 */
export const SITE_TYPE_ASSET_KEYS: Record<string, VimasAssetKey> = {
  HOME: 'home-monitoring',
  RESIDENTIAL: 'home-monitoring',
  OFFICE: 'office-monitoring',
  MALL: 'mall-monitoring',
  RETAIL: 'retail-monitoring',
  SCHOOL: 'school-monitoring',
  HOSPITAL: 'hospital-monitoring',
  FACTORY: 'industrial-safety',
  INDUSTRIAL: 'industrial-safety',
  WAREHOUSE: 'warehouse-monitoring',
  PARKING_FACILITY: 'parking-monitoring',
  PARKING: 'parking-monitoring',
  APARTMENT: 'apartment-monitoring',
  TRAFFIC_ROAD: 'transport-terminal',
  TRANSPORT_HUB: 'transport-terminal',
  TRANSPORT_TERMINAL: 'transport-terminal',
};

export interface ResolvedSiteAsset {
  asset: VimasVisualAsset;
  isFallback: boolean;
  normalizedType: string;
}

export function getAssetByKey(key: VimasAssetKey): VimasVisualAsset {
  return VIMAS_ASSETS[key];
}

export function resolveSiteTypeAsset(siteType?: string | null): ResolvedSiteAsset {
  const normalizedType = (siteType ?? '').trim().toUpperCase().replace(/[\s-]+/g, '_');
  const mappedKey = normalizedType ? SITE_TYPE_ASSET_KEYS[normalizedType] : undefined;
  if (mappedKey) {
    return {
      asset: VIMAS_ASSETS[mappedKey],
      isFallback: false,
      normalizedType,
    };
  }
  return {
    asset: VIMAS_ASSETS[GENERIC_SITE_FALLBACK_KEY],
    isFallback: true,
    normalizedType: normalizedType || 'OTHER',
  };
}

export function nextSlideIndex(current: number, total: number): number {
  if (total <= 1) return 0;
  return (current + 1) % total;
}

export function prevSlideIndex(current: number, total: number): number {
  if (total <= 1) return 0;
  return (current - 1 + total) % total;
}

export function shouldAutoAdvanceCarousel(
  prefersReducedMotion: boolean,
  isPaused: boolean,
  slideCount: number,
): boolean {
  return !prefersReducedMotion && !isPaused && slideCount > 1;
}

export interface CircularCountdownMetrics {
  remainingSec: number;
  remainingRatio: number;
  circumference: number;
  dashOffset: number;
}

/**
 * Computes SVG stroke offset and integer seconds countdown for the circular timer.
 */
export function computeCircularCountdown(
  elapsedMs: number,
  durationMs: number,
  radius = 18,
): CircularCountdownMetrics {
  const safeDuration = Math.max(1000, durationMs);
  const clampedElapsed = Math.max(0, Math.min(elapsedMs, safeDuration));
  const remainingMs = Math.max(0, safeDuration - clampedElapsed);
  const remainingRatio = remainingMs / safeDuration;
  const remainingSec = remainingMs <= 50 ? 1 : Math.ceil(remainingMs / 1000);
  const circumference = 2 * Math.PI * radius;
  const dashOffset = circumference * (1 - remainingRatio);
  return {
    remainingSec,
    remainingRatio,
    circumference,
    dashOffset,
  };
}
