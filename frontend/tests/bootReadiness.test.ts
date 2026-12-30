import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';

import {
  evaluateBootReadiness,
  isCriticalStylesheetLink,
  STYLES_READY_CSS_VAR,
  waitForBootReadiness,
  type BootReadinessSnapshot,
} from '../src/services/bootReadiness.ts';

test('isCriticalStylesheetLink distinguishes critical app CSS from non-blocking font stylesheets', () => {
  assert.equal(
    isCriticalStylesheetLink({
      rel: 'stylesheet',
      href: '/assets/index-BK1vlW3Y.css',
      media: 'all',
      nonBlockingFont: false,
    }),
    true,
  );

  // Non-blocking Google Fonts link must never block initial boot dismissal
  assert.equal(
    isCriticalStylesheetLink({
      rel: 'stylesheet',
      href: 'https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;600&display=swap',
      media: 'print',
      nonBlockingFont: true,
    }),
    false,
  );

  assert.equal(
    isCriticalStylesheetLink({
      rel: 'stylesheet',
      href: 'https://fonts.googleapis.com/css2?family=Manrope:wght@600&display=swap',
      media: 'all',
    }),
    false,
  );

  assert.equal(
    isCriticalStylesheetLink({
      rel: 'preload',
      href: '/assets/vimas/login/home-monitoring.webp',
    }),
    false,
  );
});

test('evaluateBootReadiness gates dismissal until stylesheet sentinel, links, theme, and target screen layout are all active', () => {
  const unstyledAuth: BootReadinessSnapshot = {
    stylesReadyToken: '',
    criticalLinksLoaded: false,
    themeApplied: false,
    targetScreen: 'auth',
    screenMounted: true,
    screenLayoutStyled: false,
  };
  const eval1 = evaluateBootReadiness(unstyledAuth);
  assert.equal(eval1.ready, false);
  assert.deepEqual(eval1.missing, [
    'stylesheet-sentinel',
    'critical-stylesheet-links',
    'theme-tokens',
    'auth-computed-layout',
  ]);

  // Stylesheet parsed, but Dashboard layout not computed yet
  const partialDashboard: BootReadinessSnapshot = {
    stylesReadyToken: '1',
    criticalLinksLoaded: true,
    themeApplied: true,
    targetScreen: 'dashboard',
    screenMounted: true,
    screenLayoutStyled: false,
  };
  const eval2 = evaluateBootReadiness(partialDashboard);
  assert.equal(eval2.ready, false);
  assert.deepEqual(eval2.missing, ['dashboard-computed-layout']);

  // Fully styled Auth & Dashboard both pass immediately
  assert.equal(
    evaluateBootReadiness({
      stylesReadyToken: '1',
      criticalLinksLoaded: true,
      themeApplied: true,
      targetScreen: 'auth',
      screenMounted: true,
      screenLayoutStyled: true,
    }).ready,
    true,
  );
  assert.equal(
    evaluateBootReadiness({
      stylesReadyToken: '1',
      criticalLinksLoaded: true,
      themeApplied: true,
      targetScreen: 'dashboard',
      screenMounted: true,
      screenLayoutStyled: true,
    }).ready,
    true,
  );
});

test('waitForBootReadiness dynamically waits for real readiness and paints 2 frames without fixed delay', async () => {
  let checks = 0;
  let waitedFrames = 0;
  let waitedFontsCap = -1;

  const result = await waitForBootReadiness({
    targetScreen: 'auth',
    maxWaitMs: 2000,
    fontWaitCapMs: 120,
    pollIntervalMs: 5,
    collectSnapshot: (target) => {
      checks += 1;
      const styled = checks >= 3;
      return {
        stylesReadyToken: styled ? '1' : '',
        criticalLinksLoaded: styled,
        themeApplied: true,
        targetScreen: target,
        screenMounted: true,
        screenLayoutStyled: styled,
      };
    },
    waitFonts: async (capMs) => {
      waitedFontsCap = capMs;
    },
    waitFrames: async (count) => {
      waitedFrames = count;
    },
    subscribeLinkLoads: () => () => {},
  });

  assert.equal(result.ready, true);
  assert.equal(result.reason, 'ready');
  assert.equal(checks, 3);
  assert.equal(waitedFontsCap, 120);
  assert.equal(waitedFrames, 2);
  assert.deepEqual(result.missing, []);
});

test('waitForBootReadiness enforces safety timeout fallback so loading can never hang infinitely', async () => {
  const result = await waitForBootReadiness({
    targetScreen: 'dashboard',
    maxWaitMs: 45,
    pollIntervalMs: 10,
    collectSnapshot: (target) => ({
      stylesReadyToken: '',
      criticalLinksLoaded: false,
      themeApplied: true,
      targetScreen: target,
      screenMounted: true,
      screenLayoutStyled: false,
    }),
    waitFrames: async () => {},
    waitFonts: async () => {},
    subscribeLinkLoads: () => () => {},
  });

  assert.equal(result.ready, false);
  assert.equal(result.reason, 'timeout');
  assert.ok(result.missing.includes('stylesheet-sentinel'));
  assert.ok(result.missing.includes('dashboard-computed-layout'));
});

test('styles.css has no render-blocking external @import and defines boot readiness sentinel at the end', () => {
  const stylesPath = path.resolve(import.meta.dirname, '../src/styles.css');
  const css = fs.readFileSync(stylesPath, 'utf8');

  assert.equal(
    /@import\s+url\(['"]?https?:\/\//i.test(css),
    false,
    'styles.css must not contain external @import url(...) rules that stall stylesheet activation',
  );

  const tail = css.slice(-600);
  assert.ok(
    tail.includes(`${STYLES_READY_CSS_VAR}: 1;`),
    `styles.css must declare ${STYLES_READY_CSS_VAR}: 1 at the end of the stylesheet`,
  );

  const indexHtmlPath = path.resolve(import.meta.dirname, '../index.html');
  const html = fs.readFileSync(indexHtmlPath, 'utf8');
  assert.ok(html.includes('id="vimas-boot-splash"'), 'index.html must include inline boot splash');
  assert.equal(
    /fonts\.googleapis\.com|fonts\.gstatic\.com|https?:\/\//i.test(html),
    false,
    'index.html must not contain external CDN or Google Fonts URLs (VIMAS-AUD-PRV-004)',
  );
  assert.equal(
    /\sonload\s*=/i.test(html),
    false,
    'index.html must not contain inline onload event handlers (VIMAS-AUD-SEC-015)',
  );
  assert.ok(
    html.includes('<script src="/boot-init.js"></script>'),
    'index.html must load self-hosted /boot-init.js cleanly under script-src self',
  );
  const bootInitPath = path.resolve(import.meta.dirname, '../public/boot-init.js');
  const bootInit = fs.readFileSync(bootInitPath, 'utf8');
  assert.ok(
    bootInit.includes('__VIMAS_BOOT_FAILSAFE__'),
    'public/boot-init.js must include catastrophic failsafe timeout',
  );
});
