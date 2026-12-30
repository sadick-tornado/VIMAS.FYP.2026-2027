import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  GENERIC_SITE_FALLBACK_KEY,
  LOGIN_CAROUSEL_INTERVAL_MS,
  LOGIN_STORY_SLIDES,
  VIMAS_ASSETS,
  computeCircularCountdown,
  getAssetByKey,
  nextSlideIndex,
  prevSlideIndex,
  resolveSiteTypeAsset,
  shouldAutoAdvanceCarousel,
} from '../src/services/visualAssets.ts';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PUBLIC_DIR = path.resolve(__dirname, '..', 'public');

test('every manifest asset exists on disk as a valid local WebP file without external URLs or base64', () => {
  const entries = Object.values(VIMAS_ASSETS);
  assert.equal(entries.length, 14);

  const seenPaths = new Set<string>();
  for (const asset of entries) {
    assert.ok(asset.src.startsWith('/assets/vimas/'), `Expected local asset path: ${asset.src}`);
    assert.doesNotMatch(asset.src, /^https?:\/\//i);
    assert.doesNotMatch(asset.src, /^data:/i);
    assert.equal(asset.format, 'webp');
    assert.equal(asset.width, 1280);
    assert.equal(asset.height, 720);
    assert.ok(asset.alt.trim().length >= 20, `Expected descriptive alt text for ${asset.key}`);
    assert.ok(!seenPaths.has(asset.src), `Duplicate asset path in manifest: ${asset.src}`);
    seenPaths.add(asset.src);

    const diskPath = path.join(PUBLIC_DIR, asset.src.replace(/^\//, ''));
    assert.ok(fs.existsSync(diskPath), `Missing asset file on disk: ${diskPath}`);
    const header = fs.readFileSync(diskPath).subarray(0, 12);
    assert.equal(header.subarray(0, 4).toString('ascii'), 'RIFF', `Invalid RIFF header: ${diskPath}`);
    assert.equal(header.subarray(8, 12).toString('ascii'), 'WEBP', `Invalid WEBP signature: ${diskPath}`);
  }
});

test('login showcase videos exist on disk as valid <=10s local MP4s with grounded captions', () => {
  assert.ok(LOGIN_STORY_SLIDES.length >= 10);
  assert.ok(LOGIN_CAROUSEL_INTERVAL_MS >= 5000 && LOGIN_CAROUSEL_INTERVAL_MS <= 10000);

  const ids = new Set<string>();
  const videoPaths = new Set<string>();
  for (const slide of LOGIN_STORY_SLIDES) {
    assert.ok(!ids.has(slide.id), `Duplicate slide id: ${slide.id}`);
    ids.add(slide.id);

    const asset = getAssetByKey(slide.assetKey);
    assert.ok(asset, `Unknown asset key on slide ${slide.id}`);
    assert.ok(slide.durationSec > 0 && slide.durationSec <= 10, `Clip duration must be <= 10s: ${slide.id}`);
    assert.ok(slide.videoSrc.startsWith('/assets/vimas/videos/'), `Expected local video path: ${slide.videoSrc}`);
    assert.doesNotMatch(slide.videoSrc, /^https?:\/\//i);
    assert.ok(!videoPaths.has(slide.videoSrc), `Duplicate video path: ${slide.videoSrc}`);
    videoPaths.add(slide.videoSrc);

    const diskPath = path.join(PUBLIC_DIR, slide.videoSrc.replace(/^\//, ''));
    assert.ok(fs.existsSync(diskPath), `Missing showcase video on disk: ${diskPath}`);
    const header = fs.readFileSync(diskPath).subarray(0, 12);
    assert.equal(header.subarray(4, 8).toString('ascii'), 'ftyp', `Invalid MP4 header: ${diskPath}`);

    assert.ok(slide.title.trim().length > 0);
    assert.ok(slide.caption.trim().length > 0);
    assert.doesNotMatch(
      `${slide.title} ${slide.caption}`,
      /facial recognition|biometric identification/i,
      'Captions must not claim unsupported biometric or facial recognition capabilities',
    );
  }
});

test('computeCircularCountdown computes accurate seconds and SVG stroke dashOffset', () => {
  const start = computeCircularCountdown(0, 8000, 18);
  assert.equal(start.remainingSec, 8);
  assert.equal(start.remainingRatio, 1);
  assert.ok(Math.abs(start.dashOffset) < 0.001);

  const mid = computeCircularCountdown(4000, 8000, 18);
  assert.equal(mid.remainingSec, 4);
  assert.ok(Math.abs(mid.remainingRatio - 0.5) < 0.001);
  assert.ok(Math.abs(mid.dashOffset - mid.circumference / 2) < 0.01);

  const end = computeCircularCountdown(7800, 8000, 18);
  assert.equal(end.remainingSec, 1);
  assert.ok(end.dashOffset > end.circumference * 0.9);
});

test('known backend SiteType values resolve to representative local images', () => {
  const expected: Array<[string, string]> = [
    ['HOME', '/assets/vimas/login/home-monitoring.webp'],
    ['OFFICE', '/assets/vimas/login/office-monitoring.webp'],
    ['MALL', '/assets/vimas/login/mall-monitoring.webp'],
    ['SCHOOL', '/assets/vimas/login/school-monitoring.webp'],
    ['HOSPITAL', '/assets/vimas/login/hospital-monitoring.webp'],
    ['FACTORY', '/assets/vimas/login/industrial-safety.webp'],
    ['WAREHOUSE', '/assets/vimas/login/warehouse-monitoring.webp'],
    ['PARKING_FACILITY', '/assets/vimas/login/parking-monitoring.webp'],
    ['TRAFFIC_ROAD', '/assets/vimas/login/transport-terminal.webp'],
    ['APARTMENT', '/assets/vimas/login/apartment-monitoring.webp'],
    [' home ', '/assets/vimas/login/home-monitoring.webp'],
    ['parking facility', '/assets/vimas/login/parking-monitoring.webp'],
  ];

  for (const [siteType, expectedSrc] of expected) {
    const resolved = resolveSiteTypeAsset(siteType);
    assert.equal(resolved.asset.src, expectedSrc, `Wrong image for siteType=${siteType}`);
    assert.equal(resolved.isFallback, false, `Expected direct match for siteType=${siteType}`);
  }
});

test('OTHER, unmapped categories, null, and unknown site types resolve safely to the neutral generic fallback', () => {
  const fallbackAsset = getAssetByKey(GENERIC_SITE_FALLBACK_KEY);

  for (const input of ['OTHER', 'STADIUM', 'FARM', 'UNKNOWN_CATEGORY', '', null, undefined]) {
    const resolved = resolveSiteTypeAsset(input);
    assert.equal(resolved.asset.src, fallbackAsset.src);
    assert.equal(resolved.isFallback, true);
  }
});

test('carousel stepping and prefers-reduced-motion auto-advance guard work deterministically', () => {
  assert.equal(nextSlideIndex(0, 13), 1);
  assert.equal(nextSlideIndex(12, 13), 0);
  assert.equal(prevSlideIndex(0, 13), 12);
  assert.equal(prevSlideIndex(5, 13), 4);
  assert.equal(nextSlideIndex(0, 1), 0);

  // Reduced motion ALWAYS disables automatic slide movement
  assert.equal(shouldAutoAdvanceCarousel(true, false, 13), false);
  assert.equal(shouldAutoAdvanceCarousel(true, true, 13), false);
  // Hover/focus or manual pause disables auto-advance
  assert.equal(shouldAutoAdvanceCarousel(false, true, 13), false);
  // Normal state with >1 slide auto-advances
  assert.equal(shouldAutoAdvanceCarousel(false, false, 13), true);
  assert.equal(shouldAutoAdvanceCarousel(false, false, 1), false);
});
