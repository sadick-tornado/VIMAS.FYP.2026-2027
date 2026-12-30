/**
 * F06 — Pure frontend search filter state, active-filter chips, pagination,
 * and honest evidence availability display helpers.
 */

export type SearchSortValue = 'occurred_at_desc' | 'occurred_at_asc' | 'severity_desc';

export type EvidenceAvailabilityValue =
  | 'PLAYABLE_VIDEO'
  | 'IMAGE_PREVIEW'
  | 'DOWNLOAD_ONLY'
  | 'MISSING_ON_DISK'
  | 'UNAVAILABLE';

export interface SearchFilterState {
  site_id: string;
  area_id: string;
  zone_id: string;
  analytics_region_id: string;
  camera_id: string;
  track_id: string;
  source_type: string;
  event_types: string[];
  f05_rule_types: string[];
  object_classes: string[];
  severities: string[];
  provenance_statuses: string[];
  review_statuses: string[];
  lifecycle_statuses: string[];
  from_time: string;
  to_time: string;
  timezone_name: string;
  text_query: string;
  has_evidence: '' | 'true' | 'false';
}

export interface FilterChip {
  key: string;
  label: string;
  value: string;
  field: keyof SearchFilterState;
  itemValue?: string;
}

export interface EntityLabelMaps {
  sites?: Record<string, string>;
  areas?: Record<string, string>;
  zones?: Record<string, string>;
  regions?: Record<string, string>;
  cameras?: Record<string, string>;
}

export function detectLocalTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  } catch {
    return 'UTC';
  }
}

export function createEmptyFilters(tz?: string): SearchFilterState {
  return {
    site_id: '',
    area_id: '',
    zone_id: '',
    analytics_region_id: '',
    camera_id: '',
    track_id: '',
    source_type: '',
    event_types: [],
    f05_rule_types: [],
    object_classes: [],
    severities: [],
    provenance_statuses: [],
    review_statuses: [],
    lifecycle_statuses: [],
    from_time: '',
    to_time: '',
    timezone_name: tz || detectLocalTimezone(),
    text_query: '',
    has_evidence: '',
  };
}

/**
 * Convert UI SearchFilterState into the strict backend SearchFilterSpec payload.
 */
export function buildSearchFilterPayload(state: SearchFilterState): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    timezone_name: state.timezone_name || 'UTC',
  };
  if (state.site_id) payload.site_id = state.site_id;
  if (state.area_id) payload.area_id = state.area_id;
  if (state.zone_id) payload.zone_id = state.zone_id;
  if (state.analytics_region_id) payload.analytics_region_id = state.analytics_region_id;
  if (state.camera_id) payload.camera_id = state.camera_id;
  if (state.track_id) payload.track_id = state.track_id;
  if (state.source_type) payload.source_type = state.source_type;
  if (state.event_types.length > 0) payload.event_types = state.event_types;
  if (state.f05_rule_types.length > 0) payload.f05_rule_types = state.f05_rule_types;
  if (state.object_classes.length > 0) payload.object_classes = state.object_classes;
  if (state.severities.length > 0) payload.severities = state.severities;
  if (state.provenance_statuses.length > 0) payload.provenance_statuses = state.provenance_statuses;
  if (state.review_statuses.length > 0) payload.review_statuses = state.review_statuses;
  if (state.lifecycle_statuses.length > 0) payload.lifecycle_statuses = state.lifecycle_statuses;
  if (state.from_time) payload.from_time = state.from_time;
  if (state.to_time) payload.to_time = state.to_time;
  if (state.text_query.trim()) payload.text_query = state.text_query.trim();
  if (state.has_evidence === 'true') payload.has_evidence = true;
  if (state.has_evidence === 'false') payload.has_evidence = false;
  return payload;
}

/**
 * Hydrate UI SearchFilterState from a backend ParsedQueryProposal.filters object.
 */
export function filtersFromParsedSpec(
  raw: Record<string, unknown>,
  fallbackTz?: string,
): SearchFilterState {
  const base = createEmptyFilters(
    typeof raw.timezone_name === 'string' && raw.timezone_name ? raw.timezone_name : fallbackTz,
  );
  const str = (v: unknown) => (typeof v === 'string' ? v : '');
  const strArr = (v: unknown) => (Array.isArray(v) ? v.map((x) => String(x)).filter(Boolean) : []);
  const trimIsoForInput = (v: unknown) => {
    if (typeof v !== 'string' || !v) return '';
    return v;
  };
  return {
    ...base,
    site_id: str(raw.site_id),
    area_id: str(raw.area_id),
    zone_id: str(raw.zone_id),
    analytics_region_id: str(raw.analytics_region_id),
    camera_id: str(raw.camera_id),
    track_id: str(raw.track_id),
    source_type: str(raw.source_type),
    event_types: strArr(raw.event_types),
    f05_rule_types: strArr(raw.f05_rule_types),
    object_classes: strArr(raw.object_classes),
    severities: strArr(raw.severities),
    provenance_statuses: strArr(raw.provenance_statuses),
    review_statuses: strArr(raw.review_statuses),
    lifecycle_statuses: strArr(raw.lifecycle_statuses),
    from_time: trimIsoForInput(raw.from_time),
    to_time: trimIsoForInput(raw.to_time),
    text_query: str(raw.text_query),
    has_evidence:
      raw.has_evidence === true ? 'true' : raw.has_evidence === false ? 'false' : '',
  };
}

/**
 * Extract readable active filter chips for display and individual removal.
 */
export function buildActiveFilterChips(
  state: SearchFilterState,
  labels: EntityLabelMaps = {},
): FilterChip[] {
  const chips: FilterChip[] = [];
  if (state.site_id) {
    chips.push({
      key: `site:${state.site_id}`,
      label: 'Site',
      value: labels.sites?.[state.site_id] || state.site_id,
      field: 'site_id',
    });
  }
  if (state.area_id) {
    chips.push({
      key: `area:${state.area_id}`,
      label: 'Area',
      value: labels.areas?.[state.area_id] || state.area_id,
      field: 'area_id',
    });
  }
  if (state.zone_id) {
    chips.push({
      key: `zone:${state.zone_id}`,
      label: 'Zone',
      value: labels.zones?.[state.zone_id] || state.zone_id,
      field: 'zone_id',
    });
  }
  if (state.track_id) {
    chips.push({
      key: `track:${state.track_id}`,
      label: 'Track',
      value: state.track_id.slice(0, 12),
      field: 'track_id',
    });
  }
  if (state.analytics_region_id) {
    chips.push({
      key: `region:${state.analytics_region_id}`,
      label: 'F05 Region',
      value: labels.regions?.[state.analytics_region_id] || state.analytics_region_id,
      field: 'analytics_region_id',
    });
  }
  if (state.camera_id) {
    chips.push({
      key: `camera:${state.camera_id}`,
      label: 'Camera',
      value: labels.cameras?.[state.camera_id] || state.camera_id,
      field: 'camera_id',
    });
  }
  if (state.source_type) {
    chips.push({
      key: `source:${state.source_type}`,
      label: 'Source',
      value: state.source_type.replace(/_/g, ' '),
      field: 'source_type',
    });
  }
  for (const v of state.object_classes) {
    chips.push({ key: `cls:${v}`, label: 'Class', value: v, field: 'object_classes', itemValue: v });
  }
  for (const v of state.f05_rule_types) {
    chips.push({ key: `rule:${v}`, label: 'F05 Rule', value: v.replace(/_/g, ' '), field: 'f05_rule_types', itemValue: v });
  }
  for (const v of state.event_types) {
    chips.push({ key: `etype:${v}`, label: 'Event Type', value: v.replace(/_/g, ' '), field: 'event_types', itemValue: v });
  }
  for (const v of state.severities) {
    chips.push({ key: `sev:${v}`, label: 'Severity', value: v, field: 'severities', itemValue: v });
  }
  for (const v of state.provenance_statuses) {
    chips.push({ key: `prov:${v}`, label: 'Provenance', value: v.replace(/_/g, ' '), field: 'provenance_statuses', itemValue: v });
  }
  for (const v of state.review_statuses) {
    chips.push({ key: `rev:${v}`, label: 'Review', value: v.replace(/_/g, ' '), field: 'review_statuses', itemValue: v });
  }
  for (const v of state.lifecycle_statuses) {
    chips.push({ key: `life:${v}`, label: 'Lifecycle', value: v, field: 'lifecycle_statuses', itemValue: v });
  }
  if (state.from_time) {
    chips.push({ key: 'from_time', label: 'From', value: state.from_time, field: 'from_time' });
  }
  if (state.to_time) {
    chips.push({ key: 'to_time', label: 'To', value: state.to_time, field: 'to_time' });
  }
  if (state.text_query.trim()) {
    chips.push({ key: 'text_query', label: 'Keyword', value: state.text_query.trim(), field: 'text_query' });
  }
  if (state.has_evidence) {
    chips.push({
      key: 'has_evidence',
      label: 'Evidence',
      value: state.has_evidence === 'true' ? 'With evidence' : 'Without evidence',
      field: 'has_evidence',
    });
  }
  return chips;
}

export function removeFilterChip(state: SearchFilterState, chip: FilterChip): SearchFilterState {
  const current = state[chip.field];
  if (Array.isArray(current) && chip.itemValue !== undefined) {
    return {
      ...state,
      [chip.field]: current.filter((v) => v !== chip.itemValue),
    };
  }
  return {
    ...state,
    [chip.field]: '',
  };
}

export function evidenceAvailabilityMeta(
  availability: string,
): { label: string; tone: 'neutral' | 'good' | 'warn' | 'bad' | 'blue' } {
  switch (availability) {
    case 'PLAYABLE_VIDEO':
      return { label: 'Playable video', tone: 'good' };
    case 'IMAGE_PREVIEW':
      return { label: 'Snapshot preview', tone: 'blue' };
    case 'DOWNLOAD_ONLY':
      return { label: 'Metadata / download only', tone: 'neutral' };
    case 'MISSING_ON_DISK':
      return { label: 'Evidence file missing', tone: 'warn' };
    case 'UNAVAILABLE':
    default:
      return { label: 'No playable evidence', tone: 'neutral' };
  }
}

export function formatSeconds(sec?: number | null): string {
  if (typeof sec !== 'number' || !Number.isFinite(sec) || sec < 0) return '—';
  const mins = Math.floor(sec / 60);
  const rem = sec - mins * 60;
  return `${String(mins).padStart(2, '0')}:${rem.toFixed(2).padStart(5, '0')}`;
}
