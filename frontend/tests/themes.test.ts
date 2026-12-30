import test from 'node:test';
import assert from 'node:assert/strict';

import {
  DEFAULT_DARK_THEME_ID,
  DEFAULT_LIGHT_THEME_ID,
  getThemeById,
  resolveEffectiveTheme,
  resolveInitialThemeId,
  themeToCssVars,
  VIMAS_THEMES,
} from '../src/services/themes.ts';

test('VIMAS_THEMES provides 28 unique linear-gradient themes (14 light + 14 dark)', () => {
  assert.ok(VIMAS_THEMES.length >= 28, `Expected >=28 themes, got ${VIMAS_THEMES.length}`);
  assert.equal(VIMAS_THEMES.length, 28);

  const ids = new Set<string>();
  let lightCount = 0;
  let darkCount = 0;

  for (const theme of VIMAS_THEMES) {
    assert.ok(!ids.has(theme.id), `Duplicate theme id: ${theme.id}`);
    ids.add(theme.id);
    assert.ok(theme.name.trim().length > 0);
    assert.ok(theme.tagline.trim().length > 0);

    if (theme.mode === 'light') lightCount += 1;
    if (theme.mode === 'dark') darkCount += 1;

    const gradientFields = [
      theme.swatchGradient,
      theme.accentGradient,
      theme.tokens.bgGradient,
      theme.tokens.sidebarGradient,
      theme.tokens.topbarGradient,
      theme.tokens.panelGradient,
      theme.tokens.surface2Gradient,
      theme.tokens.primaryGradient,
      theme.tokens.primaryGradientHover,
      theme.tokens.accentSoftGradient,
    ];
    for (const value of gradientFields) {
      assert.match(
        value,
        /^linear-gradient\(/,
        `Theme '${theme.id}' must use linear-gradient(...), got: ${value}`,
      );
    }
  }

  assert.equal(lightCount, 14);
  assert.equal(darkCount, 14);
});

test('live preview overrides committed theme immediately and reverts cleanly on null', () => {
  const committed = 'iris-silk';
  const hovered = 'volcanic-ember';

  const previewActive = resolveEffectiveTheme(committed, hovered);
  assert.equal(previewActive.id, 'volcanic-ember');
  assert.equal(previewActive.mode, 'dark');

  const reverted = resolveEffectiveTheme(committed, null);
  assert.equal(reverted.id, 'iris-silk');
  assert.equal(reverted.mode, 'light');

  const committedNew = resolveEffectiveTheme('emerald-abyss', null);
  assert.equal(committedNew.id, 'emerald-abyss');
  assert.equal(committedNew.mode, 'dark');
});

test('resolveInitialThemeId preserves saved theme IDs and migrates legacy light/dark preference', () => {
  assert.equal(resolveInitialThemeId('royal-amethyst', 'light'), 'royal-amethyst');
  assert.equal(resolveInitialThemeId(null, 'dark'), DEFAULT_DARK_THEME_ID);
  assert.equal(resolveInitialThemeId(null, 'light'), DEFAULT_LIGHT_THEME_ID);
  assert.equal(resolveInitialThemeId('unknown-removed-theme', null), DEFAULT_LIGHT_THEME_ID);
});

test('themeToCssVars exports complete gradient and semantic alias tokens', () => {
  const vars = themeToCssVars(getThemeById('obsidian-cyber'));
  for (const requiredKey of [
    '--bg',
    '--bg-gradient',
    '--sidebar-gradient',
    '--topbar-gradient',
    '--panel-gradient',
    '--surface-2-gradient',
    '--primary-gradient',
    '--primary-gradient-hover',
    '--accent-soft-gradient',
    '--border',
    '--text-muted',
    '--accent',
    '--surface-soft',
  ]) {
    assert.ok(vars[requiredKey], `Missing CSS custom property ${requiredKey}`);
  }
  assert.match(vars['--bg-gradient'], /^linear-gradient\(/);
  assert.match(vars['--primary-gradient'], /^linear-gradient\(/);
});
