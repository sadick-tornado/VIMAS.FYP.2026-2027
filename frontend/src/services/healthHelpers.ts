/**
 * F09 — Pure frontend helpers for Camera Health & Reliability Monitoring.
 *
 * Guarantees text + semantic tone labels (never color alone) and strictly
 * distinguishes UNKNOWN, STALE, DISABLED, and NOT_SUPPORTED from HEALTHY.
 */

export interface StatusDisplayMeta {
  label: string;
  tone: 'ok' | 'warn' | 'danger' | 'muted';
  ariaLabel: string;
}

export function healthStatusMeta(status: string, isStale = false): StatusDisplayMeta {
  if (status === 'DISABLED') {
    return { label: 'Disabled', tone: 'muted', ariaLabel: 'Monitoring disabled' };
  }
  if (isStale || status === 'UNKNOWN') {
    return {
      label: isStale ? 'Unknown (stale)' : 'Unknown',
      tone: 'muted',
      ariaLabel: isStale ? 'Unknown status due to stale evidence' : 'Unknown status, not yet verified',
    };
  }
  if (status === 'HEALTHY') {
    return { label: 'Healthy', tone: 'ok', ariaLabel: 'Healthy, recent bounded probe succeeded' };
  }
  if (status === 'DEGRADED') {
    return { label: 'Degraded', tone: 'warn', ariaLabel: 'Degraded, partial check failure or high latency' };
  }
  if (status === 'OFFLINE') {
    return { label: 'Offline', tone: 'danger', ariaLabel: 'Offline, consecutive probes failed' };
  }
  return { label: status || 'Unknown', tone: 'muted', ariaLabel: 'Unknown health status' };
}

export function recordingStatusMeta(status: string): StatusDisplayMeta {
  switch (status) {
    case 'RECORDING_FOUND':
      return { label: 'Recording found', tone: 'ok', ariaLabel: 'Bounded search found recording metadata' };
    case 'NO_RECORDING_FOUND':
      return { label: 'No recording found', tone: 'warn', ariaLabel: 'Bounded search found no recordings' };
    case 'CHECK_FAILED':
      return { label: 'Check failed', tone: 'danger', ariaLabel: 'Recording availability check failed' };
    case 'NOT_SUPPORTED':
      return { label: 'Not supported', tone: 'muted', ariaLabel: 'Recording search not supported by device or adapter' };
    default:
      return { label: 'Not checked', tone: 'muted', ariaLabel: 'Recording availability not yet checked' };
  }
}

export function formatEvidenceAge(ageSeconds: number | null | undefined): string {
  if (ageSeconds === null || ageSeconds === undefined || !Number.isFinite(ageSeconds)) {
    return 'Never checked';
  }
  if (ageSeconds < 60) return `${Math.round(ageSeconds)}s ago`;
  if (ageSeconds < 3600) return `${Math.round(ageSeconds / 60)}m ago`;
  const hrs = Math.floor(ageSeconds / 3600);
  const mins = Math.round((ageSeconds % 3600) / 60);
  return `${hrs}h ${mins}m ago`;
}

export function formatLatencyMs(latencyMs: number | null | undefined): string {
  if (latencyMs === null || latencyMs === undefined || !Number.isFinite(latencyMs)) {
    return '—';
  }
  if (latencyMs < 1000) return `${Math.round(latencyMs)} ms`;
  return `${(latencyMs / 1000).toFixed(2)} s`;
}

export function formatOutageDuration(
  durationSeconds: number | null | undefined,
  uncertain = false,
): string {
  if (uncertain || durationSeconds === null || durationSeconds === undefined || !Number.isFinite(durationSeconds)) {
    return '— (uncertain or ongoing)';
  }
  if (durationSeconds < 60) return `${Math.round(durationSeconds)}s`;
  const mins = Math.floor(durationSeconds / 60);
  const rem = Math.round(durationSeconds % 60);
  if (mins < 60) return `${mins}m ${rem}s`;
  const hrs = Math.floor(mins / 60);
  return `${hrs}h ${mins % 60}m`;
}
