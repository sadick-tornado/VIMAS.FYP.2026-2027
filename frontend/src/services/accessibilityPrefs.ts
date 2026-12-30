export type FontScalePreset = '100' | '110' | '120';

export const FONT_SCALE_STORAGE_KEY = 'vimas_font_scale';
export const HIGH_CONTRAST_STORAGE_KEY = 'vimas_high_contrast';

export const FONT_SCALE_OPTIONS: { value: FontScalePreset; label: string; factor: string }[] = [
  { value: '100', label: 'Normal (100%)', factor: '1' },
  { value: '110', label: 'Comfortable (110%)', factor: '1.1' },
  { value: '120', label: 'Large (120%)', factor: '1.2' },
];

export function loadFontScale(): FontScalePreset {
  if (typeof window === 'undefined') {
    return '100';
  }
  try {
    const raw = window.localStorage.getItem(FONT_SCALE_STORAGE_KEY);
    if (raw === '110' || raw === '120' || raw === '100') {
      return raw;
    }
  } catch {
    // Ignore storage read errors.
  }
  return '100';
}

export function persistFontScale(scale: FontScalePreset): void {
  if (typeof window === 'undefined') {
    return;
  }
  try {
    window.localStorage.setItem(FONT_SCALE_STORAGE_KEY, scale);
  } catch {
    // Ignore storage write errors.
  }
}

export function applyFontScaleToDocument(scale: FontScalePreset): void {
  if (typeof document === 'undefined') {
    return;
  }
  const preset = FONT_SCALE_OPTIONS.find((item) => item.value === scale) ?? FONT_SCALE_OPTIONS[0];
  document.documentElement.setAttribute('data-font-scale', preset.value);
  document.documentElement.style.setProperty('--font-scale', preset.factor);
}

export function nextFontScale(current: FontScalePreset): FontScalePreset {
  if (current === '100') return '110';
  if (current === '110') return '120';
  return '100';
}

export function loadHighContrast(): boolean {
  if (typeof window === 'undefined') {
    return false;
  }
  try {
    return window.localStorage.getItem(HIGH_CONTRAST_STORAGE_KEY) === 'true';
  } catch {
    return false;
  }
}

export function persistHighContrast(enabled: boolean): void {
  if (typeof window === 'undefined') {
    return;
  }
  try {
    window.localStorage.setItem(HIGH_CONTRAST_STORAGE_KEY, enabled ? 'true' : 'false');
  } catch {
    // Ignore storage write errors.
  }
}

export function applyHighContrastToDocument(enabled: boolean): void {
  if (typeof document === 'undefined') {
    return;
  }
  if (enabled) {
    document.documentElement.setAttribute('data-contrast', 'high');
  } else {
    document.documentElement.removeAttribute('data-contrast');
  }
}
