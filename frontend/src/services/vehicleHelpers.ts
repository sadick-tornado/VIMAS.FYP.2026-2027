/**
 * Pure client-side helpers for F11 Vehicle Intelligence & ANPR UI.
 * Tested directly in Node (`frontend/tests/vehicleIntelligence.test.ts`).
 */

export type BadgeTone = 'neutral' | 'good' | 'warn' | 'bad' | 'blue';

export interface FormatBadgeMeta {
  shortLabel: string;
  tone: BadgeTone;
}

export function plateFormatBadge(formatClass: string): FormatBadgeMeta {
  switch ((formatClass || '').toUpperCase()) {
    case 'TZ_ORDINARY':
      return { shortLabel: 'TZ Ordinary', tone: 'good' };
    case 'TZ_ORDINARY_SUSPECT':
      return { shortLabel: 'TZ Check I/O', tone: 'warn' };
    case 'TZ_MOTORCYCLE':
      return { shortLabel: 'TZ Motorcycle', tone: 'blue' };
    case 'TZ_GOVERNMENT':
      return { shortLabel: 'TZ Gov / Public', tone: 'blue' };
    case 'TZ_DIPLOMATIC':
      return { shortLabel: 'TZ Diplomatic', tone: 'blue' };
    case 'TZ_ZANZIBAR':
      return { shortLabel: 'Zanzibar', tone: 'blue' };
    case 'GENERIC_INTERNATIONAL':
      return { shortLabel: 'International', tone: 'neutral' };
    case 'UNRECOGNIZED_FORMAT':
      return { shortLabel: 'Unrecognized', tone: 'warn' };
    default:
      return { shortLabel: 'No Plate', tone: 'neutral' };
  }
}

export function reviewStatusBadge(status: string): { label: string; tone: BadgeTone } {
  switch ((status || '').toUpperCase()) {
    case 'CONFIRMED':
      return { label: 'Human Verified', tone: 'good' };
    case 'CORRECTED':
      return { label: 'Human Corrected', tone: 'blue' };
    case 'REJECTED':
      return { label: 'Rejected', tone: 'bad' };
    case 'UNCERTAIN':
      return { label: 'Uncertain', tone: 'warn' };
    default:
      return { label: 'Awaiting Verification', tone: 'warn' };
  }
}

export function watchlistCategoryBadge(category: string | null | undefined): {
  label: string;
  tone: BadgeTone;
} {
  switch ((category || '').toUpperCase()) {
    case 'AUTHORIZED':
      return { label: 'Authorized', tone: 'good' };
    case 'VISITOR':
      return { label: 'Visitor', tone: 'blue' };
    case 'ATTENTION_ALERT':
      return { label: 'Attention Alert', tone: 'bad' };
    default:
      return { label: 'Watchlist', tone: 'neutral' };
  }
}

export function formatConfidencePercent(conf: number | null | undefined): string {
  if (conf === null || conf === undefined || Number.isNaN(Number(conf))) {
    return '—';
  }
  const pct = Math.max(0, Math.min(100, Math.round(Number(conf) * 100)));
  return `${pct}%`;
}

export function formatLatencyMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || Number.isNaN(Number(ms))) {
    return '—';
  }
  const val = Number(ms);
  if (val >= 1000) {
    return `${(val / 1000).toFixed(2)} s`;
  }
  return `${val.toFixed(1)} ms`;
}

export function buildVehicleAppearanceSummary(input: {
  color?: string | null;
  type?: string | null;
  make?: string | null;
  model?: string | null;
}): string {
  const parts: string[] = [];
  if (input.color) {
    parts.push(input.color.charAt(0).toUpperCase() + input.color.slice(1));
  }
  if (input.make) {
    parts.push(input.make);
  }
  if (input.model) {
    parts.push(input.model);
  }
  if (input.type && !input.model) {
    parts.push(input.type.toUpperCase());
  }
  return parts.length > 0 ? parts.join(' ') : 'Unclassified vehicle';
}
