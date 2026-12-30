/**
 * VIMAS Boot & Stylesheet Readiness Coordinator
 *
 * Ensures the initial loading overlay stays visible until the next screen's
 * CSS cascade, theme tokens, and rendered layout are genuinely applied and
 * painted — eliminating any Flash of Unstyled Content (FOUC) without using
 * artificial fixed delays, while enforcing a hard safety timeout so startup
 * can never hang or loop infinitely.
 */

export type BootTargetScreen = 'auth' | 'dashboard';
export type BootDismissReason = 'ready' | 'timeout' | 'no-splash';

export const STYLES_READY_CSS_VAR = '--vimas-styles-ready';
export const DEFAULT_BOOT_MAX_WAIT_MS = 5000;
export const DEFAULT_FONT_WAIT_CAP_MS = 180;
export const BOOT_SPLASH_ELEMENT_ID = 'vimas-boot-splash';
export const BOOT_STATUS_ELEMENT_ID = 'vimas-boot-status';
export const BOOT_STYLE_ELEMENT_ID = 'vimas-boot-style';

export interface StylesheetLinkDescriptor {
  rel?: string | null;
  href?: string | null;
  media?: string | null;
  nonBlockingFont?: boolean;
  loaded?: boolean;
}

export interface BootReadinessSnapshot {
  stylesReadyToken: string;
  criticalLinksLoaded: boolean;
  themeApplied: boolean;
  targetScreen: BootTargetScreen;
  screenMounted: boolean;
  screenLayoutStyled: boolean;
}

export interface BootReadinessEvaluation {
  ready: boolean;
  missing: string[];
}

export interface BootReadinessResult {
  ready: boolean;
  reason: BootDismissReason;
  elapsedMs: number;
  missing: string[];
}

export interface WaitForBootReadinessOptions {
  targetScreen: BootTargetScreen;
  maxWaitMs?: number;
  fontWaitCapMs?: number;
  signal?: AbortSignal;
  collectSnapshot?: (target: BootTargetScreen) => BootReadinessSnapshot;
  waitFrames?: (count: number) => Promise<void>;
  waitFonts?: (capMs: number) => Promise<void>;
  subscribeLinkLoads?: (onLoad: () => void) => () => void;
  now?: () => number;
  pollIntervalMs?: number;
}

declare global {
  interface Window {
    __VIMAS_BOOT_FAILSAFE__?: number;
  }
}

/**
 * Determines whether a `<link>` element is a critical local application stylesheet
 * that must load before revealing the screen (excluding non-blocking external fonts).
 */
export function isCriticalStylesheetLink(link: StylesheetLinkDescriptor): boolean {
  const rel = (link.rel ?? '').toLowerCase();
  if (!rel.split(/\s+/).includes('stylesheet')) {
    return false;
  }
  if (link.nonBlockingFont) {
    return false;
  }
  const media = (link.media ?? '').trim().toLowerCase();
  if (media === 'print') {
    return false;
  }
  const href = (link.href ?? '').toLowerCase();
  if (
    href.includes('fonts.googleapis.com') ||
    href.includes('fonts.gstatic.com')
  ) {
    return false;
  }
  return true;
}

/**
 * Pure, deterministic evaluation of whether the target screen has all essential
 * styles, theme tokens, and styled layout rules actively applied.
 */
export function evaluateBootReadiness(
  snapshot: BootReadinessSnapshot,
): BootReadinessEvaluation {
  const missing: string[] = [];

  if (snapshot.stylesReadyToken.trim() !== '1') {
    missing.push('stylesheet-sentinel');
  }
  if (!snapshot.criticalLinksLoaded) {
    missing.push('critical-stylesheet-links');
  }
  if (!snapshot.themeApplied) {
    missing.push('theme-tokens');
  }
  if (!snapshot.screenMounted) {
    missing.push(`${snapshot.targetScreen}-dom`);
  }
  if (!snapshot.screenLayoutStyled) {
    missing.push(`${snapshot.targetScreen}-computed-layout`);
  }

  return {
    ready: missing.length === 0,
    missing,
  };
}

/**
 * Inspects the live browser DOM and CSSOM to verify that VIMAS stylesheets,
 * active linear-gradient theme tokens, and the target screen's styled layout
 * are genuinely computed and ready for paint.
 */
export function collectBrowserReadinessSnapshot(
  targetScreen: BootTargetScreen,
): BootReadinessSnapshot {
  if (typeof document === 'undefined' || typeof window === 'undefined') {
    return {
      stylesReadyToken: '1',
      criticalLinksLoaded: true,
      themeApplied: true,
      targetScreen,
      screenMounted: true,
      screenLayoutStyled: true,
    };
  }

  const root = document.documentElement;
  const rootStyle = window.getComputedStyle(root);
  const stylesReadyToken = rootStyle.getPropertyValue(STYLES_READY_CSS_VAR).trim();
  const bgGradient = rootStyle.getPropertyValue('--bg-gradient').trim();
  const themeApplied = Boolean(root.dataset.themeId) && bgGradient.length > 0;

  const linkElements = Array.from(
    document.querySelectorAll<HTMLLinkElement>('link[rel="stylesheet"]'),
  );
  let criticalLinksLoaded = true;
  for (const linkEl of linkElements) {
    const isCritical = isCriticalStylesheetLink({
      rel: linkEl.rel,
      href: linkEl.getAttribute('href'),
      media: linkEl.media,
      nonBlockingFont: linkEl.dataset.nonblockingFont === 'true',
      loaded: Boolean(linkEl.sheet),
    });
    if (isCritical && !linkEl.sheet) {
      criticalLinksLoaded = false;
      break;
    }
  }

  const appRoot = document.getElementById('root') ?? document.body;
  let screenMounted = false;
  let screenLayoutStyled = false;

  if (targetScreen === 'auth') {
    const authContainer = appRoot?.querySelector<HTMLElement>('.auth-fullscreen');
    const authContent = appRoot?.querySelector<HTMLElement>(
      '.auth-portal, .auth-card, .auth-shell',
    );
    screenMounted = Boolean(authContainer && authContent);
    if (authContainer && authContent) {
      const containerStyle = window.getComputedStyle(authContainer);
      const rect = authContent.getBoundingClientRect();
      screenLayoutStyled =
        containerStyle.display === 'flex' && rect.width > 0 && rect.height > 0;
    }
  } else {
    const shell = appRoot?.querySelector<HTMLElement>('.app-shell');
    const sidebarWrap = appRoot?.querySelector<HTMLElement>('.sidebar-wrap');
    const mainShell = appRoot?.querySelector<HTMLElement>('.main-shell');
    screenMounted = Boolean(shell && sidebarWrap && mainShell);
    if (shell && sidebarWrap && mainShell) {
      const sidebarStyle = window.getComputedStyle(sidebarWrap);
      const mainStyle = window.getComputedStyle(mainShell);
      const mainRect = mainShell.getBoundingClientRect();
      screenLayoutStyled =
        sidebarStyle.position === 'fixed' &&
        mainStyle.display === 'flex' &&
        mainRect.width > 0 &&
        mainRect.height > 0;
    }
  }

  return {
    stylesReadyToken,
    criticalLinksLoaded,
    themeApplied,
    targetScreen,
    screenMounted,
    screenLayoutStyled,
  };
}

function defaultWaitFrames(count: number): Promise<void> {
  if (typeof window === 'undefined' || typeof window.requestAnimationFrame !== 'function') {
    return Promise.resolve();
  }
  return new Promise((resolve) => {
    let remaining = Math.max(1, count);
    const step = () => {
      remaining -= 1;
      if (remaining <= 0) {
        resolve();
      } else {
        window.requestAnimationFrame(step);
      }
    };
    window.requestAnimationFrame(step);
  });
}

function defaultWaitFonts(capMs: number): Promise<void> {
  if (
    capMs <= 0 ||
    typeof document === 'undefined' ||
    !('fonts' in document) ||
    !document.fonts?.ready
  ) {
    return Promise.resolve();
  }
  return new Promise((resolve) => {
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      resolve();
    };
    const timer = setTimeout(finish, capMs);
    document.fonts.ready.then(
      () => {
        clearTimeout(timer);
        finish();
      },
      () => {
        clearTimeout(timer);
        finish();
      },
    );
  });
}

function defaultSubscribeLinkLoads(onLoad: () => void): () => void {
  if (typeof document === 'undefined') {
    return () => {};
  }
  const links = Array.from(
    document.querySelectorAll<HTMLLinkElement>('link[rel="stylesheet"]'),
  ).filter((linkEl) =>
    isCriticalStylesheetLink({
      rel: linkEl.rel,
      href: linkEl.getAttribute('href'),
      media: linkEl.media,
      nonBlockingFont: linkEl.dataset.nonblockingFont === 'true',
      loaded: Boolean(linkEl.sheet),
    }),
  );

  for (const linkEl of links) {
    linkEl.addEventListener('load', onLoad, { once: true });
    linkEl.addEventListener('error', onLoad, { once: true });
  }
  return () => {
    for (const linkEl of links) {
      linkEl.removeEventListener('load', onLoad);
      linkEl.removeEventListener('error', onLoad);
    }
  };
}

/**
 * Waits dynamically for real CSS, theme, and target screen layout readiness,
 * then waits two paint frames before resolving. Always resolves cleanly within
 * `maxWaitMs` so initial boot can never get stuck in an infinite loop.
 */
export async function waitForBootReadiness(
  options: WaitForBootReadinessOptions,
): Promise<BootReadinessResult> {
  const {
    targetScreen,
    maxWaitMs = DEFAULT_BOOT_MAX_WAIT_MS,
    fontWaitCapMs = DEFAULT_FONT_WAIT_CAP_MS,
    signal,
    collectSnapshot = collectBrowserReadinessSnapshot,
    waitFrames = defaultWaitFrames,
    waitFonts = defaultWaitFonts,
    subscribeLinkLoads = defaultSubscribeLinkLoads,
    now = () => Date.now(),
    pollIntervalMs = 24,
  } = options;

  const startedAt = now();

  return new Promise<BootReadinessResult>((resolve) => {
    let finished = false;
    let frameHandle: number | null = null;
    let pollHandle: ReturnType<typeof setTimeout> | null = null;
    let timeoutHandle: ReturnType<typeof setTimeout> | null = null;
    let lastMissing: string[] = [];

    const cleanup = () => {
      if (frameHandle !== null && typeof window !== 'undefined' && typeof window.cancelAnimationFrame === 'function') {
        window.cancelAnimationFrame(frameHandle);
        frameHandle = null;
      }
      if (pollHandle !== null) {
        clearTimeout(pollHandle);
        pollHandle = null;
      }
      if (timeoutHandle !== null) {
        clearTimeout(timeoutHandle);
        timeoutHandle = null;
      }
      unsubscribeLinks();
      signal?.removeEventListener('abort', handleAbort);
    };

    const finalize = (result: BootReadinessResult) => {
      if (finished) return;
      finished = true;
      cleanup();
      resolve(result);
    };

    const handleAbort = () => {
      finalize({
        ready: false,
        reason: 'no-splash',
        elapsedMs: Math.max(0, now() - startedAt),
        missing: lastMissing,
      });
    };

    const checkNow = () => {
      if (finished || signal?.aborted) return;

      const snapshot = collectSnapshot(targetScreen);
      const evaluation = evaluateBootReadiness(snapshot);
      lastMissing = evaluation.missing;

      if (evaluation.ready) {
        // Stop waiting timers and commit fonts (bounded) + 2 paint frames so
        // the fully styled screen is rasterized before fading out the loader.
        cleanup();
        finished = true;
        void (async () => {
          await waitFonts(fontWaitCapMs);
          if (signal?.aborted) {
            resolve({
              ready: false,
              reason: 'no-splash',
              elapsedMs: Math.max(0, now() - startedAt),
              missing: [],
            });
            return;
          }
          await waitFrames(2);
          resolve({
            ready: true,
            reason: 'ready',
            elapsedMs: Math.max(0, now() - startedAt),
            missing: [],
          });
        })();
        return;
      }

      if (now() - startedAt >= maxWaitMs) {
        finalize({
          ready: false,
          reason: 'timeout',
          elapsedMs: Math.max(0, now() - startedAt),
          missing: lastMissing,
        });
        return;
      }

      if (typeof window !== 'undefined' && typeof window.requestAnimationFrame === 'function') {
        frameHandle = window.requestAnimationFrame(() => {
          frameHandle = null;
          checkNow();
        });
      } else {
        pollHandle = setTimeout(() => {
          pollHandle = null;
          checkNow();
        }, pollIntervalMs);
      }
    };

    const unsubscribeLinks = subscribeLinkLoads(() => {
      if (!finished) {
        checkNow();
      }
    });

    if (signal?.aborted) {
      handleAbort();
      return;
    }
    signal?.addEventListener('abort', handleAbort, { once: true });

    timeoutHandle = setTimeout(() => {
      finalize({
        ready: false,
        reason: 'timeout',
        elapsedMs: Math.max(0, now() - startedAt),
        missing: lastMissing,
      });
    }, Math.max(0, maxWaitMs));

    checkNow();
  });
}

export function hasActiveBootSplash(): boolean {
  if (typeof document === 'undefined') {
    return false;
  }
  return (
    Boolean(document.getElementById(BOOT_SPLASH_ELEMENT_ID)) &&
    document.documentElement.dataset.bootState === 'loading'
  );
}

export function updateBootSplashStatus(message: string): void {
  if (typeof document === 'undefined') {
    return;
  }
  const el = document.getElementById(BOOT_STATUS_ELEMENT_ID);
  if (el && el.textContent !== message) {
    el.textContent = message;
  }
}

export function dismissBootSplash(reason: 'ready' | 'timeout' = 'ready'): void {
  if (typeof document === 'undefined' || typeof window === 'undefined') {
    return;
  }

  if (typeof window.__VIMAS_BOOT_FAILSAFE__ === 'number') {
    window.clearTimeout(window.__VIMAS_BOOT_FAILSAFE__);
    window.__VIMAS_BOOT_FAILSAFE__ = undefined;
  }

  const root = document.documentElement;
  if (root.dataset.bootState !== 'ready' && root.dataset.bootState !== 'ready-fallback') {
    root.dataset.bootState = reason === 'ready' ? 'ready' : 'ready-fallback';
  }

  const splash = document.getElementById(BOOT_SPLASH_ELEMENT_ID);
  if (!splash) {
    const bootStyle = document.getElementById(BOOT_STYLE_ELEMENT_ID);
    bootStyle?.parentNode?.removeChild(bootStyle);
    return;
  }

  if (splash.classList.contains('is-dismissing')) {
    return;
  }

  splash.setAttribute('aria-busy', 'false');
  splash.classList.add('is-dismissing');

  window.setTimeout(() => {
    splash.parentNode?.removeChild(splash);
    const bootStyle = document.getElementById(BOOT_STYLE_ELEMENT_ID);
    bootStyle?.parentNode?.removeChild(bootStyle);
  }, 300);
}
