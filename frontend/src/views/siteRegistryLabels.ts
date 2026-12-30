/**
 * Centralised, localisation-ready labels for the Sites & cameras (F01) screens.
 * The backend stores stable machine values only; these maps provide display text.
 * Replace this module with the app's i18n layer when localisation is introduced.
 */

export const siteTypeLabels: Record<string, string> = {
  HOME: 'Home',
  OFFICE: 'Office',
  WAREHOUSE: 'Warehouse',
  STADIUM: 'Stadium',
  HOSPITAL: 'Hospital',
  SCHOOL: 'School',
  TRAFFIC_ROAD: 'Traffic / road',
  FACTORY: 'Factory',
  FARM: 'Farm',
  MALL: 'Mall',
  PARKING_FACILITY: 'Parking facility',
  OTHER: 'Other',
};

export const useCaseLabels: Record<string, string> = {
  GENERAL_MONITORING: 'General monitoring',
  FIRE_SMOKE_MONITORING: 'Fire & smoke monitoring',
  ENTRY_EXIT_MONITORING: 'Entry / exit monitoring',
  PEOPLE_COUNTING: 'People counting',
  VEHICLE_COUNTING: 'Vehicle counting',
  TRAFFIC_MONITORING: 'Traffic monitoring',
  CROWD_MONITORING: 'Crowd monitoring',
  PARKING_MONITORING: 'Parking monitoring',
  RESTRICTED_ZONE_MONITORING: 'Restricted-zone monitoring',
};

export const areaTypeLabels: Record<string, string> = {
  BUILDING: 'Building',
  FLOOR: 'Floor',
  PARKING: 'Parking',
  ENTRANCE: 'Entrance',
  OUTDOOR_AREA: 'Outdoor area',
  WAREHOUSE_SECTION: 'Warehouse section',
  PRODUCTION_AREA: 'Production area',
  CORRIDOR: 'Corridor',
  OTHER: 'Other',
};

export const zoneTypeLabels: Record<string, string> = {
  ENTRANCE: 'Entrance',
  EXIT: 'Exit',
  RECEPTION: 'Reception',
  PARKING: 'Parking area',
  WAREHOUSE_FLOOR: 'Warehouse floor',
  RESTRICTED_STORAGE: 'Restricted storage',
  PRODUCTION_LINE: 'Production line',
  PERIMETER: 'Perimeter',
  PUBLIC_CORRIDOR: 'Public corridor',
  OTHER: 'Other',
};

export const priorityLabels: Record<string, string> = {
  LOW: 'Low',
  NORMAL: 'Normal',
  HIGH: 'High',
  CRITICAL: 'Critical',
};

export const cameraPurposeLabels: Record<string, string> = {
  ENTRANCE: 'Entrance monitoring',
  EXIT: 'Exit monitoring',
  PARKING: 'Parking monitoring',
  PERIMETER: 'Perimeter monitoring',
  CORRIDOR: 'Corridor monitoring',
  WAREHOUSE: 'Warehouse monitoring',
  PRODUCTION_LINE: 'Production-line monitoring',
  CROWD: 'Crowd monitoring',
  TRAFFIC: 'Traffic monitoring',
  GENERAL: 'General monitoring',
  OTHER: 'Other / custom',
};

export const cameraTypeLabels: Record<string, string> = {
  FIXED: 'Fixed',
  PTZ: 'PTZ (declared)',
  UNKNOWN: 'Unknown',
};

export const certaintyLabels: Record<string, string> = {
  UNKNOWN: 'Unknown',
  DECLARED_BY_OPERATOR: 'Declared by operator — not verified',
  DISCOVERED: 'Discovered from device',
  VERIFIED: 'Verified on device',
};

export const connectionLabels: Record<string, string> = {
  NOT_CONFIGURED: 'Not configured',
  UNVERIFIED: 'Unverified',
  DISCOVERED: 'Discovered (ONVIF)',
  CONFIGURED: 'Configured',
  CONNECTING: 'Connecting',
  ONLINE: 'Online',
  DEGRADED: 'Degraded',
  OFFLINE: 'Offline',
  AUTH_FAILED: 'Auth failed',
  UNSUPPORTED: 'Unsupported',
  ERROR: 'Error',
  DISABLED: 'Disabled',
};

export function labelFor(map: Record<string, string>, key: string | null | undefined): string {
  if (!key) return '—';
  return (
    map[key] ??
    key
      .toLowerCase()
      .split('_')
      .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
      .join(' ')
  );
}

export const siteStrings = {
  pageTitle: 'Sites & cameras',
  pageSubtitle:
    'Organise monitored sites, buildings/areas, zones and the camera inventory. Records here are metadata only — no camera is connected or health-checked by this screen.',
  inventoryNotice:
    'Inventory records describe where a camera is and what it is for. They do not connect to the device, store credentials, or prove capabilities.',
  profileAdvisory:
    'Suggestions are advisory only. Nothing is enabled automatically — models, rules, alerts and camera controls must be configured explicitly later.',
};
