/**
 * F07 — Pure frontend operational analytics helpers:
 * chart scaling with honest zero baselines, duration formatting, preset labels,
 * and lossless click-through handoff into F06 Event Search filters.
 */

import {
  createEmptyFilters,
  type SearchFilterState,
} from './searchHelpers.ts';

export type ReportPresetValue =
  | 'today'
  | 'yesterday'
  | 'last_7_days'
  | 'last_30_days'
  | 'this_week'
  | 'previous_week'
  | 'this_month'
  | 'previous_month'
  | 'daily'
  | 'weekly'
  | 'monthly'
  | 'custom';

export const PRESET_LABELS: Record<ReportPresetValue, string> = {
  today: 'Today',
  yesterday: 'Yesterday',
  last_7_days: 'Last 7 days',
  last_30_days: 'Last 30 days',
  this_week: 'This week',
  previous_week: 'Previous week',
  this_month: 'This month',
  previous_month: 'Previous month',
  daily: 'Daily report',
  weekly: 'Weekly report',
  monthly: 'Monthly report',
  custom: 'Custom range',
};

/**
 * Compute honest zero-baseline bar height/width percentage [0, 100].
 * Never fabricates non-zero bars for zero counts.
 */
export function barPercent(value: number, maxValue: number): number {
  if (!Number.isFinite(value) || value <= 0 || !Number.isFinite(maxValue) || maxValue <= 0) {
    return 0;
  }
  return Math.max(2, Math.min(100, Math.round((value / maxValue) * 1000) / 10));
}

export function formatDurationSeconds(sec: number | null | undefined): string {
  if (typeof sec !== 'number' || !Number.isFinite(sec) || sec < 0) return 'No data';
  if (sec < 60) return `${sec.toFixed(1)} s`;
  if (sec < 3600) {
    const m = Math.floor(sec / 60);
    const s = Math.round(sec % 60);
    return `${m}m ${s}s`;
  }
  const h = Math.floor(sec / 3600);
  const m = Math.round((sec % 3600) / 60);
  return `${h}h ${m}m`;
}

export interface DashboardClickthroughContext {
  timezone_name: string;
  from_utc: string;
  to_utc: string;
  site_id?: string | null;
  area_id?: string | null;
  zone_id?: string | null;
  analytics_region_id?: string | null;
  camera_id?: string | null;
  event_type?: string | null;
  provenance_status?: string | null;
  severity?: string | null;
  f05_rule_type?: string | null;
}

/**
 * Build an exact F06 SearchFilterState from a clicked F07 dashboard chart segment.
 */
export function buildSearchHandoffFilters(ctx: DashboardClickthroughContext): SearchFilterState {
  const base = createEmptyFilters(ctx.timezone_name || 'UTC');
  return {
    ...base,
    site_id: ctx.site_id || '',
    area_id: ctx.area_id || '',
    zone_id: ctx.zone_id || '',
    analytics_region_id: ctx.analytics_region_id || '',
    camera_id: ctx.camera_id || '',
    event_types: ctx.event_type ? [ctx.event_type.toLowerCase()] : [],
    f05_rule_types: ctx.f05_rule_type ? [ctx.f05_rule_type.toLowerCase()] : [],
    provenance_statuses: ctx.provenance_status ? [ctx.provenance_status.toUpperCase()] : [],
    severities: ctx.severity ? [ctx.severity.toLowerCase()] : [],
    from_time: ctx.from_utc,
    to_time: ctx.to_utc,
    timezone_name: ctx.timezone_name || 'UTC',
  };
}
