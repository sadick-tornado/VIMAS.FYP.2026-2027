/**
 * Human-friendly display labels for everyday VIMAS operators.
 * Keeps raw internal enums (MODEL_PROPOSED, EXACT_PTS, F01..F10) tucked inside
 * expandable Technical Details drawers while presenting clear plain English in
 * the default workspace.
 */

export function formatProvenanceLabel(raw: string | null | undefined): string {
  switch ((raw || '').toUpperCase()) {
    case 'MODEL_PROPOSED':
      return 'AI Detected';
    case 'HUMAN_VERIFIED':
      return 'Confirmed';
    case 'HUMAN_REJECTED':
      return 'Dismissed';
    case 'UNCERTAIN':
      return 'Needs Review';
    case 'MANUAL':
    case 'MANUAL_HUMAN':
      return 'Manual Entry';
    default:
      return raw ? raw.replace(/_/g, ' ').toLowerCase().replace(/^\w/, (c) => c.toUpperCase()) : 'AI Detected';
  }
}

export function formatReviewStatusLabel(raw: string | null | undefined): string {
  switch ((raw || '').toUpperCase()) {
    case 'UNREVIEWED':
      return 'Unreviewed';
    case 'CONFIRMED':
      return 'Confirmed';
    case 'REJECTED':
      return 'Dismissed';
    case 'FALSE_POSITIVE':
      return 'False Alarm';
    case 'CORRECTED':
      return 'Corrected';
    case 'UNCERTAIN':
      return 'Needs Review';
    case 'MANUAL':
      return 'Manual';
    default:
      return raw ? raw.replace(/_/g, ' ').toLowerCase().replace(/^\w/, (c) => c.toUpperCase()) : 'Unreviewed';
  }
}

export function formatSourceTypeLabel(raw: string | null | undefined): string {
  switch ((raw || '').toUpperCase()) {
    case 'F02_EVENT':
    case 'EVENT':
      return 'Monitoring Event';
    case 'F09_HEALTH_INCIDENT':
    case 'HEALTH_INCIDENT':
      return 'Camera Outage';
    default:
      return raw || 'Linked Record';
  }
}

export function formatTimestampQuality(
  raw: string | null | undefined,
): { label: string; isApproximate: boolean } {
  const key = (raw || 'UNKNOWN').toUpperCase();
  switch (key) {
    case 'EXACT_PTS':
    case 'PACKET_PTS_TIME':
      return { label: 'Exact video timing', isApproximate: false };
    case 'DECODER_POS_MSEC':
      return { label: 'Decoder timing', isApproximate: false };
    case 'LIVE_WALLCLOCK':
      return { label: 'Live clock time', isApproximate: false };
    case 'NOMINAL_FPS_FALLBACK':
      return { label: 'Estimated timing', isApproximate: true };
    default:
      return { label: 'Unverified timing', isApproximate: true };
  }
}
