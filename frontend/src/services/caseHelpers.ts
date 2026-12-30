/**
 * F10 — Pure frontend helpers for Incident & Case Management.
 *
 * Ensures accessible text + semantic labels (never color alone), permission-aware
 * transition availability, honest elapsed calendar formatting, and safe F06 handoff.
 */

import { createEmptyFilters, type SearchFilterState } from './searchHelpers.ts';

export interface CaseBadgeMeta {
  label: string;
  tone: 'ok' | 'warn' | 'danger' | 'info' | 'muted';
  ariaLabel: string;
}

export function caseStatusMeta(status: string): CaseBadgeMeta {
  switch (status) {
    case 'OPEN':
      return { label: 'Open', tone: 'info', ariaLabel: 'Case status: Open' };
    case 'ACKNOWLEDGED':
      return { label: 'Acknowledged', tone: 'info', ariaLabel: 'Case status: Acknowledged' };
    case 'IN_PROGRESS':
      return { label: 'In progress', tone: 'warn', ariaLabel: 'Case status: In progress' };
    case 'ESCALATED':
      return { label: 'Escalated', tone: 'danger', ariaLabel: 'Case status: Escalated to supervisor' };
    case 'RESOLVED':
      return { label: 'Resolved', tone: 'ok', ariaLabel: 'Case status: Resolved' };
    default:
      return { label: status || 'Unknown', tone: 'muted', ariaLabel: 'Case status: Unknown' };
  }
}

export function casePriorityMeta(priority: string): CaseBadgeMeta {
  switch (priority) {
    case 'CRITICAL':
      return { label: 'Critical', tone: 'danger', ariaLabel: 'Operator priority: Critical' };
    case 'HIGH':
      return { label: 'High', tone: 'warn', ariaLabel: 'Operator priority: High' };
    case 'NORMAL':
      return { label: 'Normal', tone: 'info', ariaLabel: 'Operator priority: Normal' };
    case 'LOW':
      return { label: 'Low', tone: 'muted', ariaLabel: 'Operator priority: Low' };
    default:
      return { label: priority || 'Normal', tone: 'muted', ariaLabel: 'Operator priority' };
  }
}

export interface AllowedCaseActions {
  canEditMetadata: boolean;
  canAssign: boolean;
  canAcknowledge: boolean;
  canAddNote: boolean;
  canLinkSources: boolean;
  canStartProgress: boolean;
  canEscalate: boolean;
  canDeescalate: boolean;
  canResolve: boolean;
  canReopen: boolean;
}

export function allowedCaseActions(
  status: string,
  opts: {
    canManage: boolean;
    canReopen: boolean;
    isAdmin: boolean;
    alreadyAcknowledged: boolean;
    escalationLevel: number;
  },
): AllowedCaseActions {
  const isResolved = status === 'RESOLVED';
  const editable = opts.canManage && !isResolved;
  return {
    canEditMetadata: editable,
    canAssign: editable,
    canAcknowledge: editable && !opts.alreadyAcknowledged,
    canAddNote: editable,
    canLinkSources: editable,
    canStartProgress: editable && (status === 'OPEN' || status === 'ACKNOWLEDGED'),
    canEscalate: editable && status !== 'ESCALATED' && opts.escalationLevel < 1,
    canDeescalate: opts.isAdmin && status === 'ESCALATED',
    canResolve: editable && (status !== 'ESCALATED' || opts.isAdmin),
    canReopen: isResolved && opts.canReopen,
  };
}

export function formatCaseElapsed(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) {
    return '—';
  }
  if (seconds < 60) return `${Math.round(seconds)}s`;
  const mins = Math.floor(seconds / 60);
  if (mins < 60) return `${mins}m ${Math.round(seconds % 60)}s`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 48) return `${hrs}h ${mins % 60}m`;
  const days = Math.floor(hrs / 24);
  return `${days}d ${hrs % 24}h`;
}

export function buildCaseEventSearchHandoff(opts: {
  siteId?: string | null;
  cameraId?: string | null;
  timezoneName?: string;
}): SearchFilterState {
  const base = createEmptyFilters(opts.timezoneName);
  return {
    ...base,
    site_id: opts.siteId || '',
    camera_id: opts.cameraId || '',
  };
}
