/* Pre-paint theme, accessibility, locale hydration & catastrophic boot failsafe.
 * Served as a static self-hosted script so index.html requires zero inline <script>
 * tags and operates cleanly under strict Content-Security-Policy: script-src 'self'.
 */
(function () {
  var root = document.documentElement;
  root.dataset.bootState = 'loading';
  try {
    var savedMode = localStorage.getItem('vimas_theme');
    var savedThemeId = localStorage.getItem('vimas_theme_id');
    var bootRaw = localStorage.getItem('vimas_theme_boot');
    var bootSnap = bootRaw ? JSON.parse(bootRaw) : null;
    var mode =
      bootSnap && (bootSnap.mode === 'dark' || bootSnap.mode === 'light')
        ? bootSnap.mode
        : savedMode === 'dark'
          ? 'dark'
          : 'light';

    root.dataset.theme = mode;
    root.style.colorScheme = mode;
    if (savedThemeId) {
      root.dataset.themeId = savedThemeId;
    }

    if (bootSnap && typeof bootSnap === 'object') {
      if (bootSnap.bg) root.style.setProperty('--boot-bg', String(bootSnap.bg));
      if (bootSnap.bgGradient) root.style.setProperty('--boot-bg-gradient', String(bootSnap.bgGradient));
      if (bootSnap.primary) root.style.setProperty('--boot-primary', String(bootSnap.primary));
      if (bootSnap.primaryGradient) root.style.setProperty('--boot-primary-gradient', String(bootSnap.primaryGradient));
      if (bootSnap.text) root.style.setProperty('--boot-text', String(bootSnap.text));
      if (bootSnap.muted) root.style.setProperty('--boot-muted', String(bootSnap.muted));
    }

    var metaTheme = document.querySelector('meta[name="theme-color"]');
    if (metaTheme) {
      metaTheme.setAttribute(
        'content',
        (bootSnap && bootSnap.bg) || (mode === 'dark' ? '#0d101b' : '#eef0f8'),
      );
    }

    var fontScale = localStorage.getItem('vimas_font_scale');
    if (fontScale === '100' || fontScale === '110' || fontScale === '120') {
      root.setAttribute('data-font-scale', fontScale);
      root.style.setProperty('--font-scale', fontScale === '120' ? '1.2' : fontScale === '110' ? '1.1' : '1');
    }

    if (localStorage.getItem('vimas_high_contrast') === 'true') {
      root.setAttribute('data-contrast', 'high');
    }

    var savedLocale = localStorage.getItem('vimas_language');
    if (savedLocale === 'sw' || savedLocale === 'en') {
      root.lang = savedLocale;
      root.dataset.locale = savedLocale;
    }
  } catch (_) {
    root.dataset.theme = 'light';
  }

  function hydrateBootStatusText() {
    try {
      var statusEl = document.getElementById('vimas-boot-status');
      if (!statusEl) return;
      var locale = root.dataset.locale || localStorage.getItem('vimas_language');
      statusEl.textContent = locale === 'sw' ? 'Inaandaa mfumo…' : 'Preparing interface…';
    } catch (_) {
      // Keep default status text
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', hydrateBootStatusText, { once: true });
  } else {
    hydrateBootStatusText();
  }

  // Catastrophic failsafe: never allow the boot loader to remain stuck if JS fails to boot.
  window.__VIMAS_BOOT_FAILSAFE__ = window.setTimeout(function () {
    if (root.dataset.bootState === 'loading') {
      root.dataset.bootState = 'ready-fallback';
      var splash = document.getElementById('vimas-boot-splash');
      if (splash) {
        splash.classList.add('is-dismissing');
        window.setTimeout(function () {
          if (splash.parentNode) splash.parentNode.removeChild(splash);
        }, 300);
      }
    }
  }, 8000);
})();
