/**
 * F10 — Incident & Case Management Workspace.
 *
 * Operator accountability and investigation workflow referencing existing F02
 * events and F09 device-health incidents without duplicating or mutating source
 * records. Enforces optimistic concurrency, permission-aware actions,
 * confirmation prompts on consequential actions, and honest empty/error states.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  BarChart3,
  Briefcase,
  CheckCircle2,
  Clock,
  Info,
  Link2,
  MessageSquarePlus,
  Plus,
  RefreshCw,
  Search,
  ShieldAlert,
  Trash2,
} from 'lucide-react';
import {
  api,
  type CaseDetailResponse,
  type CaseInboxResponse,
  type CasesMetaResponse,
  type CaseSummaryItem,
  type User,
} from '../services/api';
import {
  allowedCaseActions,
  buildCaseEventSearchHandoff,
  casePriorityMeta,
  caseStatusMeta,
  formatCaseElapsed,
} from '../services/caseHelpers';
import { type SearchFilterState } from '../services/searchHelpers';
import { SecondaryHeader, type PageKey, type SubTab } from '../components/ui';
import { InfoHint, TechnicalDetails } from '../components/Disclosure';
import { useConfirm } from '../components/ConfirmDialog';
import { useUnsavedGuard } from '../components/UnsavedChanges';
import { playAudioCue } from '../services/audioFeedback';
import { SHORTCUT_SAVE_EVENT } from '../services/shortcuts';
import {
  formatProvenanceLabel,
  formatReviewStatusLabel,
} from '../services/displayLabels';

interface CasesProps {
  user: User | null;
  onNavigate: (page: PageKey) => void;
  onOpenSearchWithFilters?: (filters: SearchFilterState) => void;
}

const PAGE_SIZE = 25;

export default function Cases({ user, onNavigate, onOpenSearchWithFilters }: CasesProps) {
  const confirm = useConfirm();
  const [meta, setMeta] = useState<CasesMetaResponse | null>(null);
  const [inbox, setInbox] = useState<CaseInboxResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Filters
  const [statusFilter, setStatusFilter] = useState('');
  const [priorityFilter, setPriorityFilter] = useState('');
  const [sourceTypeFilter, setSourceTypeFilter] = useState('');
  const [siteFilter, setSiteFilter] = useState('');
  const [assigneeFilter, setAssigneeFilter] = useState('');
  const [unassignedOnly, setUnassignedOnly] = useState(false);
  const [escalatedOnly, setEscalatedOnly] = useState(false);
  const [sortBy, setSortBy] = useState('updated_at_desc');
  const [offset, setOffset] = useState(0);

  // Create case form
  const [showCreate, setShowCreate] = useState(false);
  const [newTitle, setNewTitle] = useState('');
  const [newDesc, setNewDesc] = useState('');
  const [newCategory, setNewCategory] = useState('SECURITY_REVIEW');
  const [newPriority, setNewPriority] = useState('NORMAL');
  const [newSiteId, setNewSiteId] = useState('');
  const [newAssigneeId, setNewAssigneeId] = useState('');
  const [creating, setCreating] = useState(false);

  // Selected detail
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<CaseDetailResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [actionErr, setActionErr] = useState<string | null>(null);

  // Detail interactive inputs
  const [noteBody, setNoteBody] = useState('');
  const [assignTarget, setAssignTarget] = useState('');
  const [linkType, setLinkType] = useState<'F02_EVENT' | 'F09_HEALTH_INCIDENT'>('F02_EVENT');
  const [linkSourceId, setLinkSourceId] = useState('');
  const [escalateReason, setEscalateReason] = useState('');
  const [resolveCategory, setResolveCategory] = useState('CONFIRMED_ACTION_TAKEN');
  const [resolveSummary, setResolveSummary] = useState('');
  const [reopenReason, setReopenReason] = useState('');

  const loadInbox = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [m, ib] = await Promise.all([
        api.casesMeta(),
        api.casesList({
          status: statusFilter || undefined,
          priority: priorityFilter || undefined,
          source_type: sourceTypeFilter || undefined,
          site_id: siteFilter || undefined,
          assignee_id: unassignedOnly ? undefined : (assigneeFilter || undefined),
          unassigned_only: unassignedOnly,
          escalated_only: escalatedOnly,
          sort_by: sortBy,
          limit: PAGE_SIZE,
          offset,
        }),
      ]);
      setMeta(m);
      setInbox(ib);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load operator cases.');
    } finally {
      setLoading(false);
    }
  }, [statusFilter, priorityFilter, sourceTypeFilter, siteFilter, assigneeFilter, unassignedOnly, escalatedOnly, sortBy, offset]);

  useEffect(() => {
    void loadInbox();
  }, [loadInbox]);

  const loadDetail = useCallback(async (caseId: string) => {
    setShowCreate(false);
    setCaseTab((prev) => (prev === 'create' ? 'inbox' : prev));
    setSelectedId(caseId);
    setDetailLoading(true);
    setActionErr(null);
    setActionMsg(null);
    try {
      const d = await api.caseDetail(caseId);
      setDetail(d);
      setAssignTarget(d.assignee?.id || '');
    } catch (err) {
      setActionErr(err instanceof Error ? err.message : 'Could not load case detail.');
      setDetail(null);
    } finally {
      setDetailLoading(false);
    }
  }, []);

  const handleCreateCase = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTitle.trim() || creating) return;
    setCreating(true);
    setError(null);
    try {
      const created = await api.caseCreate({
        title: newTitle.trim(),
        description: newDesc.trim() || null,
        category: newCategory,
        priority: newPriority,
        site_id: newSiteId || null,
        assignee_id: newAssigneeId || null,
      });
      setNewTitle('');
      setNewDesc('');
      setShowCreate(false);
      setCaseTab('inbox');
      setSelectedId(created.id);
      setDetail(created);
      setAssignTarget(created.assignee?.id || '');
      void loadInbox();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not create case.');
    } finally {
      setCreating(false);
    }
  };

  const runAction = async (fn: () => Promise<CaseDetailResponse>, successMsg: string) => {
    if (actionBusy) return;
    setActionBusy(true);
    setActionErr(null);
    setActionMsg(null);
    try {
      const updated = await fn();
      setDetail(updated);
      setAssignTarget(updated.assignee?.id || '');
      setActionMsg(successMsg);
      void loadInbox();
    } catch (err) {
      setActionErr(err instanceof Error ? err.message : 'Action failed.');
    } finally {
      setActionBusy(false);
    }
  };

  const perms = useMemo(
    () =>
      detail
        ? allowedCaseActions(detail.status, {
            canManage: Boolean(meta?.permissions.can_manage),
            canReopen: Boolean(meta?.permissions.can_reopen),
            isAdmin: user?.role === 'admin',
            alreadyAcknowledged: Boolean(detail.acknowledged_at),
            escalationLevel: detail.escalation_level,
          })
        : null,
    [detail, meta, user],
  );

  const summary = inbox?.summary;
  const items: CaseSummaryItem[] = inbox?.items || [];
  const total = inbox?.total || 0;
  const pageNum = Math.floor(offset / PAGE_SIZE) + 1;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  const clearFilters = () => {
    setStatusFilter('');
    setPriorityFilter('');
    setSourceTypeFilter('');
    setSiteFilter('');
    setAssigneeFilter('');
    setUnassignedOnly(false);
    setEscalatedOnly(false);
    setSortBy('updated_at_desc');
    setOffset(0);
  };

  const [caseTab, setCaseTab] = useState<'inbox' | 'summary' | 'create'>('inbox');

  // Guard New Case draft when operator has typed a title or description
  const hasUnsavedCaseDraft = Boolean(
    (showCreate || caseTab === 'create') &&
      (newTitle.trim().length > 0 || newDesc.trim().length > 0),
  );
  useUnsavedGuard(hasUnsavedCaseDraft, 'New Incident Case Draft');

  const createCaseRef = useRef(handleCreateCase);
  createCaseRef.current = handleCreateCase;

  useEffect(() => {
    const onShortcutSave = () => {
      if ((showCreate || caseTab === 'create') && newTitle.trim() && !creating) {
        const fakeEvent = { preventDefault() {} } as React.FormEvent;
        void createCaseRef.current(fakeEvent);
      }
    };
    window.addEventListener(SHORTCUT_SAVE_EVENT, onShortcutSave);
    return () => window.removeEventListener(SHORTCUT_SAVE_EVENT, onShortcutSave);
  }, [caseTab, creating, newTitle, showCreate]);

  const caseTabs: SubTab<'inbox' | 'summary' | 'create'>[] = [
    { id: 'inbox', label: 'Case Inbox & Inspector', icon: Briefcase, badge: total },
    { id: 'summary', label: 'Summary & Filters', icon: BarChart3 },
    ...(meta?.permissions.can_manage
      ? [{ id: 'create' as const, label: 'New Case', icon: Plus }]
      : []),
  ];

  const activeCaseTab: 'inbox' | 'summary' | 'create' =
    showCreate && meta?.permissions.can_manage ? 'create' : caseTab;

  return (
    <div className="view f10-page">
      <SecondaryHeader<'inbox' | 'summary' | 'create'>
        tabs={caseTabs}
        activeTab={activeCaseTab}
        onTabChange={(next) => {
          setCaseTab(next);
          setShowCreate(next === 'create');
        }}
        actions={
          <>
            {meta?.permissions.can_manage && (
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => {
                  const nextCreate = !showCreate;
                  setShowCreate(nextCreate);
                  setCaseTab(nextCreate ? 'create' : 'inbox');
                }}
              >
                <Plus size={14} aria-hidden="true" /> {showCreate ? 'Back to inbox' : 'New case'}
              </button>
            )}
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => void loadInbox()}>
              <RefreshCw size={14} aria-hidden="true" /> Refresh
            </button>
            <InfoHint
              title="About incident cases"
              text="Cases track operator review, assignment, escalation, and resolution. Updating a case never modifies the original event or camera telemetry."
            />
          </>
        }
      />

      {/* Authorized Inbox Summary Counters (Summary & Filters tab) */}
      {activeCaseTab === 'summary' && (
      <div className="f10-kpi-grid" aria-label="Case inbox summary">
        <div className="f10-kpi-card info">
          <div className="f10-kpi-label">Open</div>
          <div className="f10-kpi-value">{summary?.by_status?.OPEN ?? 0}</div>
        </div>
        <div className="f10-kpi-card info">
          <div className="f10-kpi-label">Acknowledged</div>
          <div className="f10-kpi-value">{summary?.by_status?.ACKNOWLEDGED ?? 0}</div>
        </div>
        <div className="f10-kpi-card warn">
          <div className="f10-kpi-label">In Progress</div>
          <div className="f10-kpi-value">{summary?.by_status?.IN_PROGRESS ?? 0}</div>
        </div>
        <div className="f10-kpi-card danger">
          <div className="f10-kpi-label">Escalated</div>
          <div className="f10-kpi-value">{summary?.escalated_open ?? 0}</div>
        </div>
        <div className="f10-kpi-card ok">
          <div className="f10-kpi-label">Resolved</div>
          <div className="f10-kpi-value">{summary?.by_status?.RESOLVED ?? 0}</div>
        </div>
        <div className="f10-kpi-card">
          <div className="f10-kpi-label">Unassigned Open</div>
          <div className="f10-kpi-value">{summary?.unassigned_open ?? 0}</div>
        </div>
      </div>
      )}

      {activeCaseTab === 'create' && meta?.permissions.can_manage && (
        <form className="f10-card" onSubmit={(e) => void handleCreateCase(e)} aria-label="Create new case">
          <h2>Create Operator Case</h2>
          <div className="f10-filter-grid">
            <label>
              <span>Title (required)</span>
              <input
                type="text"
                required
                minLength={3}
                maxLength={200}
                value={newTitle}
                onChange={(e) => setNewTitle(e.target.value)}
                placeholder="e.g. Review after-hours warehouse entry event"
              />
            </label>
            <label>
              <span>Category</span>
              <select value={newCategory} onChange={(e) => setNewCategory(e.target.value)}>
                {(meta.categories || []).map((c) => <option key={c} value={c}>{c}</option>)}
              </select>
            </label>
            <label>
              <span>Operator Priority</span>
              <select value={newPriority} onChange={(e) => setNewPriority(e.target.value)}>
                {(meta.priorities || []).map((p) => <option key={p} value={p}>{p}</option>)}
              </select>
            </label>
            <label>
              <span>Site (optional)</span>
              <select value={newSiteId} onChange={(e) => setNewSiteId(e.target.value)}>
                <option value="">Unscoped / infer from source</option>
                {(meta.sites || []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
              </select>
            </label>
            <label>
              <span>Initial Assignee (optional)</span>
              <select value={newAssigneeId} onChange={(e) => setNewAssigneeId(e.target.value)}>
                <option value="">Unassigned</option>
                {(meta.assignable_users || []).map((u) => (
                  <option key={u.id} value={u.id}>{u.name} ({u.role})</option>
                ))}
              </select>
            </label>
          </div>
          <label className="f10-full-label">
            <span>Description / initial context</span>
            <textarea
              rows={2}
              maxLength={4000}
              value={newDesc}
              onChange={(e) => setNewDesc(e.target.value)}
              placeholder="Optional factual summary (do not store credentials or unverified identity claims)"
            />
          </label>
          <div className="f10-actions">
            <button type="submit" className="btn-primary" disabled={creating || newTitle.trim().length < 3}>
              {creating ? 'Creating…' : 'Create case'}
            </button>
            <button type="button" className="btn-secondary" onClick={() => { setShowCreate(false); setCaseTab('inbox'); }}>Cancel</button>
          </div>
        </form>
      )}

      {/* Filters */}
      {activeCaseTab === 'summary' && (
      <section className="f10-card" aria-label="Case inbox filters">
        <div className="f10-filter-grid">
          <label>
            <span>Status</span>
            <select value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setOffset(0); }}>
              <option value="">All statuses</option>
              {(meta?.statuses || []).map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
          <label>
            <span>Priority</span>
            <select value={priorityFilter} onChange={(e) => { setPriorityFilter(e.target.value); setOffset(0); }}>
              <option value="">All priorities</option>
              {(meta?.priorities || []).map((p) => <option key={p} value={p}>{p}</option>)}
            </select>
          </label>
          <label>
            <span>Source Type</span>
            <select value={sourceTypeFilter} onChange={(e) => { setSourceTypeFilter(e.target.value); setOffset(0); }}>
              <option value="">Any source</option>
              <option value="F02_EVENT">Monitoring Event linked</option>
              <option value="F09_HEALTH_INCIDENT">Camera Outage linked</option>
            </select>
          </label>
          <label>
            <span>Site</span>
            <select value={siteFilter} onChange={(e) => { setSiteFilter(e.target.value); setOffset(0); }}>
              <option value="">All sites</option>
              {(meta?.sites || []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
          </label>
          <label>
            <span>Assignee</span>
            <select
              value={assigneeFilter}
              disabled={unassignedOnly}
              onChange={(e) => { setAssigneeFilter(e.target.value); setOffset(0); }}
            >
              <option value="">Any assignee</option>
              {(meta?.assignable_users || []).map((u) => (
                <option key={u.id} value={u.id}>{u.name} ({u.role})</option>
              ))}
            </select>
          </label>
          <label>
            <span>Sort By</span>
            <select value={sortBy} onChange={(e) => { setSortBy(e.target.value); setOffset(0); }}>
              <option value="updated_at_desc">Recently updated</option>
              <option value="created_at_desc">Newest created</option>
              <option value="created_at_asc">Oldest created</option>
              <option value="priority_desc">Highest priority</option>
            </select>
          </label>
        </div>
        <div className="f10-actions">
          <label className="f10-check-inline">
            <input type="checkbox" checked={unassignedOnly} onChange={(e) => { setUnassignedOnly(e.target.checked); setOffset(0); }} />
            <span>Unassigned queue</span>
          </label>
          <label className="f10-check-inline">
            <input type="checkbox" checked={escalatedOnly} onChange={(e) => { setEscalatedOnly(e.target.checked); setOffset(0); }} />
            <span>Escalated queue</span>
          </label>
          <button type="button" className="btn-secondary" onClick={clearFilters}>Clear filters</button>
        </div>
      </section>
      )}

      {error && (
        <div className="f10-banner warn" role="alert">
          <AlertTriangle size={15} aria-hidden="true" /> {error}
        </div>
      )}

      {/* Split Workspace: Inbox List (left) + Case Detail (right) */}
      {activeCaseTab !== 'create' && (
      <div className="f10-split">
        <section className="f10-card" aria-label="Case inbox list">
          <div className="f10-panel-head">
            <h2>Case Inbox ({total})</h2>
            <span className="f10-muted-xs">Page {pageNum} / {totalPages}</span>
          </div>

          {loading ? (
            <p className="f10-empty">Loading authorized cases…</p>
          ) : items.length === 0 ? (
            <p className="f10-empty">
              No cases match the current filters. Create a case to review, assign, and track F02 events or F09 health incidents.
            </p>
          ) : (
            <div className="f10-table-wrap">
              <table className="f10-table">
                <thead>
                  <tr>
                    <th>Reference / Title</th>
                    <th>Status</th>
                    <th>Priority</th>
                    <th>Sources</th>
                    <th>Assignee</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((c) => {
                    const st = caseStatusMeta(c.status);
                    const pr = casePriorityMeta(c.priority);
                    return (
                      <tr
                        key={c.id}
                        className={selectedId === c.id ? 'selected' : ''}
                        tabIndex={0}
                        onClick={() => void loadDetail(c.id)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            void loadDetail(c.id);
                          }
                        }}
                      >
                        <td>
                          <code>{c.reference_code}</code>
                          <div><strong>{c.title}</strong></div>
                          <div className="f10-muted-xs">
                            {c.site_name || 'Unscoped'}{c.camera_name ? ` · ${c.camera_name}` : ''}
                          </div>
                        </td>
                        <td><span className={`f10-badge ${st.tone}`} aria-label={st.ariaLabel}>{st.label}</span></td>
                        <td><span className={`f10-badge ${pr.tone}`} aria-label={pr.ariaLabel}>{pr.label}</span></td>
                        <td className="f10-muted-xs">
                          F02: {c.source_counts.f02_events}<br />
                          F09: {c.source_counts.f09_health_incidents}
                        </td>
                        <td>{c.assignee ? c.assignee.name : <span className="f10-muted-xs">Unassigned</span>}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          <div className="f10-pagination">
            <button
              type="button"
              className="btn-secondary"
              disabled={offset === 0 || loading}
              onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
            >
              Previous
            </button>
            <span className="f10-muted-xs">
              Showing {items.length === 0 ? 0 : offset + 1}–{offset + items.length} of {total}
            </span>
            <button
              type="button"
              className="btn-secondary"
              disabled={offset + PAGE_SIZE >= total || loading}
              onClick={() => setOffset(offset + PAGE_SIZE)}
            >
              Next
            </button>
          </div>
        </section>

        {/* Case Detail Panel */}
        <section className="f10-card" aria-label="Case detail inspector">
          {!selectedId && (
            <div className="f10-empty">
              Select a case from the inbox to inspect linked F02 events, F09 health incidents,
              evidence availability, investigation notes, and lifecycle transitions.
            </div>
          )}
          {detailLoading && <div className="f10-empty">Loading case detail and chronology…</div>}
          {actionErr && (
            <div className="f10-banner warn" role="alert">
              <AlertTriangle size={14} aria-hidden="true" /> {actionErr}
            </div>
          )}
          {actionMsg && (
            <div className="f10-banner info">
              <Info size={14} aria-hidden="true" /> {actionMsg}
            </div>
          )}

          {detail && perms && !detailLoading && (
            <div className="f10-detail-body">
              <div className="f10-panel-head">
                <div>
                  <code>{detail.reference_code}</code> · <span className="f10-muted-xs">v{detail.version}</span>
                  <h2>{detail.title}</h2>
                </div>
                <div className="f10-actions">
                  <span className={`f10-badge ${caseStatusMeta(detail.status).tone}`}>
                    {caseStatusMeta(detail.status).label}
                  </span>
                  <span className={`f10-badge ${casePriorityMeta(detail.priority).tone}`}>
                    {casePriorityMeta(detail.priority).label}
                  </span>
                </div>
              </div>

              {detail.description && <p className="f10-desc">{detail.description}</p>}

              <div className="f10-detail-grid">
                <div>
                  <span className="f10-muted-xs">Scope</span>
                  <div>{detail.site_name || 'Unscoped'}{detail.camera_name ? ` / ${detail.camera_name}` : ''}</div>
                </div>
                <div>
                  <span className="f10-muted-xs">Acknowledged</span>
                  <div>
                    {detail.acknowledged_by
                      ? `${detail.acknowledged_by.name} (${formatCaseElapsed(detail.elapsed_metrics.time_to_acknowledge_seconds)})`
                      : 'Not yet acknowledged'}
                  </div>
                </div>
                <div>
                  <span className="f10-muted-xs">Assignee</span>
                  <div>{detail.assignee ? `${detail.assignee.name} (${detail.assignee.role})` : 'Unassigned'}</div>
                </div>
                <div>
                  <span className="f10-muted-xs">Resolution</span>
                  <div>
                    {detail.resolved_at
                      ? `${detail.resolution_category} (${formatCaseElapsed(detail.elapsed_metrics.time_to_resolve_seconds)})`
                      : 'Open'}
                  </div>
                </div>
              </div>

              {/* Focused search handoff only (sidebar handles other pages) */}
              {onOpenSearchWithFilters && (
                <div className="f10-actions">
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => {
                      onOpenSearchWithFilters(
                        buildCaseEventSearchHandoff({
                          siteId: detail.site_id,
                          cameraId: detail.camera_inventory_id,
                        }),
                      );
                      onNavigate('search');
                    }}
                  >
                    <Search size={13} aria-hidden="true" /> Search related events
                  </button>
                </div>
              )}

              {/* Workflow Actions: Acknowledge, Start Progress, Assignment */}
              {(perms.canAcknowledge || perms.canStartProgress || perms.canAssign) && (
                <div className="f10-subbox">
                  <h3>Workflow Actions</h3>
                  <div className="f10-actions">
                    {perms.canAcknowledge && (
                      <button
                        type="button"
                        className="btn-primary"
                        disabled={actionBusy}
                        onClick={() =>
                          void runAction(
                            () => api.caseAcknowledge(detail.id, { expected_version: detail.version }),
                            'Case acknowledged.',
                          )
                        }
                      >
                        <CheckCircle2 size={14} aria-hidden="true" /> Acknowledge
                      </button>
                    )}
                    {perms.canStartProgress && (
                      <button
                        type="button"
                        className="btn-secondary"
                        disabled={actionBusy}
                        onClick={() =>
                          void runAction(
                            () => api.caseTransition(detail.id, { expected_version: detail.version, action: 'start_progress' }),
                            'Case moved to In Progress.',
                          )
                        }
                      >
                        Start investigation
                      </button>
                    )}
                  </div>

                  {perms.canAssign && (
                    <div className="f10-inline-row">
                      <select
                        aria-label="Select case assignee"
                        value={assignTarget}
                        onChange={(e) => setAssignTarget(e.target.value)}
                      >
                        <option value="">Unassigned</option>
                        {(meta?.assignable_users || []).map((u) => (
                          <option key={u.id} value={u.id}>{u.name} ({u.role})</option>
                        ))}
                      </select>
                      <button
                        type="button"
                        className="btn-secondary"
                        disabled={actionBusy}
                        onClick={() => {
                          const run = async () => {
                            if (!assignTarget && detail.assignee) {
                              const ok = await confirm({
                                title: 'Unassign incident case?',
                                message: `Remove ${detail.assignee.name} as the assignee for "${detail.title}"?`,
                                confirmLabel: 'Unassign Case',
                                cancelLabel: 'Keep Assignee',
                                tone: 'warn',
                              });
                              if (!ok) return;
                            }
                            void runAction(
                              () =>
                                api.caseAssign(detail.id, {
                                  expected_version: detail.version,
                                  assignee_id: assignTarget || null,
                                }),
                              assignTarget ? 'Assignee updated.' : 'Case unassigned.',
                            );
                          };
                          void run();
                        }}
                      >
                        Update assignee
                      </button>
                    </div>
                  )}
                </div>
              )}

              {/* Linked Monitoring Events Panel */}
              <div className="f10-subbox">
                <h3>Linked Events ({detail.f02_event_sources.length})</h3>
                {detail.f02_event_sources.length === 0 ? (
                  <p className="f10-muted-xs">No monitoring events linked.</p>
                ) : (
                  <ul className="f10-list">
                    {detail.f02_event_sources.map((ev) => (
                      <li key={ev.link_id}>
                        <div>
                          <strong>{ev.title}</strong> ({ev.severity})
                          <div className="f10-muted-xs">
                            {formatProvenanceLabel(ev.provenance_status)} · {formatReviewStatusLabel(ev.effective_review_status)}
                            {ev.analytics_region_name && ` · Zone: ${ev.analytics_region_name}`}
                          </div>
                          {ev.evidence_assets.length > 0 && (
                            <div className="f10-muted-xs">
                              Evidence: {ev.evidence_assets.map((a) => a.display_name || a.asset_type || 'File').join(', ')}
                            </div>
                          )}
                        </div>
                        {perms.canLinkSources && (
                          <button
                            type="button"
                            className="btn-secondary"
                            aria-label={`Unlink event ${ev.title}`}
                            disabled={actionBusy}
                            onClick={() => {
                              const run = async () => {
                                const ok = await confirm({
                                  title: 'Unlink event from case?',
                                  message: `Unlink "${ev.title}" from this case?`,
                                  consequences: 'The original monitoring event and its evidence will remain completely intact.',
                                  confirmLabel: 'Unlink Event',
                                  cancelLabel: 'Keep Linked',
                                  tone: 'warn',
                                });
                                if (!ok) return;
                                void runAction(
                                  () =>
                                    api.caseUnlinkSource(detail.id, ev.link_id, {
                                      expected_version: detail.version,
                                      reason: 'Unlinked during investigation review',
                                    }),
                                  'Event unlinked.',
                                );
                              };
                              void run();
                            }}
                          >
                            <Trash2 size={12} aria-hidden="true" />
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              {/* Linked Camera Outages Panel */}
              <div className="f10-subbox">
                <h3>Linked Camera Outages ({detail.f09_health_sources.length})</h3>
                {detail.f09_health_sources.length === 0 ? (
                  <p className="f10-muted-xs">No camera outages linked.</p>
                ) : (
                  <ul className="f10-list">
                    {detail.f09_health_sources.map((hi) => (
                      <li key={hi.link_id}>
                        <div>
                          <strong>{hi.device_name}</strong> ({hi.device_type})
                          <div className="f10-muted-xs">
                            Outage: <strong>{hi.incident_state}</strong> · Current status: <strong>{hi.current_device_health_status}</strong>
                          </div>
                        </div>
                        {perms.canLinkSources && (
                          <button
                            type="button"
                            className="btn-secondary"
                            aria-label={`Unlink outage for ${hi.device_name}`}
                            disabled={actionBusy}
                            onClick={() => {
                              const run = async () => {
                                const ok = await confirm({
                                  title: 'Unlink camera outage?',
                                  message: `Unlink the outage for "${hi.device_name}" from this case?`,
                                  consequences: 'The original camera health incident record will remain intact.',
                                  confirmLabel: 'Unlink Outage',
                                  cancelLabel: 'Keep Linked',
                                  tone: 'warn',
                                });
                                if (!ok) return;
                                void runAction(
                                  () =>
                                    api.caseUnlinkSource(detail.id, hi.link_id, {
                                      expected_version: detail.version,
                                      reason: 'Unlinked during operational review',
                                    }),
                                  'Camera outage unlinked.',
                                );
                              };
                              void run();
                            }}
                          >
                            <Trash2 size={12} aria-hidden="true" />
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                )}

                {perms.canLinkSources && (
                  <TechnicalDetails summary="Link existing event or camera outage by ID">
                    <div className="f10-inline-row">
                      <select
                        aria-label="Source type to link"
                        value={linkType}
                        onChange={(e) => setLinkType(e.target.value as 'F02_EVENT' | 'F09_HEALTH_INCIDENT')}
                      >
                        <option value="F02_EVENT">Event ID</option>
                        <option value="F09_HEALTH_INCIDENT">Camera Outage ID</option>
                      </select>
                      <input
                        type="text"
                        placeholder="Paste record ID…"
                        value={linkSourceId}
                        onChange={(e) => setLinkSourceId(e.target.value)}
                      />
                      <button
                        type="button"
                        className="btn-secondary"
                        disabled={actionBusy || !linkSourceId.trim()}
                        onClick={() => {
                          const sid = linkSourceId.trim();
                          void runAction(async () => {
                          const res = await api.caseLinkSource(detail.id, {
                            expected_version: detail.version,
                            source: { source_type: linkType, source_id: sid },
                          });
                          setLinkSourceId('');
                          return res;
                        }, 'Source linked.');
                      }}
                    >
                      <Link2 size={13} aria-hidden="true" /> Link
                    </button>
                    </div>
                  </TechnicalDetails>
                )}
              </div>

              {/* Escalation / Resolution / Reopen Controls */}
              {(perms.canEscalate || perms.canDeescalate || perms.canResolve || perms.canReopen) && (
                <div className="f10-subbox">
                  <h3>Escalation &amp; Resolution</h3>
                  {perms.canEscalate && (
                    <div className="f10-inline-row">
                      <input
                        type="text"
                        placeholder="Escalation reason (min 3 chars)…"
                        value={escalateReason}
                        onChange={(e) => setEscalateReason(e.target.value)}
                      />
                      <button
                        type="button"
                        className="btn-secondary"
                        disabled={actionBusy || escalateReason.trim().length < 3}
                        onClick={() =>
                          void runAction(async () => {
                            const r = await api.caseTransition(detail.id, {
                              expected_version: detail.version,
                              action: 'escalate',
                              reason: escalateReason.trim(),
                            });
                            setEscalateReason('');
                            return r;
                          }, 'Case escalated to supervisor tier.')
                        }
                      >
                        <ShieldAlert size={13} aria-hidden="true" /> Escalate
                      </button>
                    </div>
                  )}

                  {perms.canDeescalate && (
                    <button
                      type="button"
                      className="btn-secondary"
                      disabled={actionBusy}
                      onClick={() =>
                        void runAction(
                          () =>
                            api.caseTransition(detail.id, {
                              expected_version: detail.version,
                              action: 'deescalate',
                              reason: 'Supervisor review complete',
                            }),
                          'Case de-escalated to In Progress.',
                        )
                      }
                    >
                      De-escalate (Admin)
                    </button>
                  )}

                  {perms.canResolve && (
                    <div className="f10-resolve-box">
                      <select value={resolveCategory} onChange={(e) => setResolveCategory(e.target.value)}>
                        {(meta?.resolution_categories || []).map((rc) => (
                          <option key={rc} value={rc}>{rc}</option>
                        ))}
                      </select>
                      <textarea
                        rows={2}
                        placeholder="Required factual resolution summary…"
                        value={resolveSummary}
                        onChange={(e) => setResolveSummary(e.target.value)}
                      />
                      <button
                        type="button"
                        className="btn-primary"
                        disabled={actionBusy || !resolveSummary.trim()}
                        onClick={() => {
                          const run = async () => {
                            const ok = await confirm({
                              title: 'Resolve incident case?',
                              message: `Mark "${detail.title}" as Resolved under category "${resolveCategory}"?`,
                              consequences: 'Active edits will be locked unless an administrator reopens the case. Linked events remain untouched.',
                              confirmLabel: 'Resolve Case',
                              cancelLabel: 'Keep Open',
                              tone: 'primary',
                            });
                            if (!ok) return;
                            void runAction(async () => {
                              const r = await api.caseTransition(detail.id, {
                                expected_version: detail.version,
                                action: 'resolve',
                                resolution_category: resolveCategory,
                                resolution_summary: resolveSummary.trim(),
                              });
                              setResolveSummary('');
                              playAudioCue('taskComplete');
                              return r;
                            }, 'Case resolved.');
                          };
                          void run();
                        }}
                      >
                        Resolve case
                      </button>
                    </div>
                  )}

                  {perms.canReopen && (
                    <div className="f10-inline-row">
                      <input
                        type="text"
                        placeholder="Required reopen reason (preserves prior resolution)…"
                        value={reopenReason}
                        onChange={(e) => setReopenReason(e.target.value)}
                      />
                      <button
                        type="button"
                        className="btn-secondary"
                        disabled={actionBusy || reopenReason.trim().length < 3}
                        onClick={() => {
                          const run = async () => {
                            const ok = await confirm({
                              title: 'Reopen resolved case?',
                              message: `Reopen "${detail.title}" for further investigation?`,
                              consequences: 'All prior resolution details and chronology entries will be preserved.',
                              confirmLabel: 'Reopen Case',
                              cancelLabel: 'Keep Resolved',
                              tone: 'warn',
                            });
                            if (!ok) return;
                            void runAction(async () => {
                              const r = await api.caseTransition(detail.id, {
                                expected_version: detail.version,
                                action: 'reopen',
                                reason: reopenReason.trim(),
                              });
                              setReopenReason('');
                              return r;
                            }, 'Case reopened.');
                          };
                          void run();
                        }}
                      >
                        Reopen case (Admin)
                      </button>
                    </div>
                  )}
                </div>
              )}

              {/* Investigation Notes & Append-Only Chronology */}
              <div className="f10-subbox">
                <h3>Investigation Notes &amp; Activity Chronology ({detail.activity_total})</h3>
                {perms.canAddNote && (
                  <div className="f10-inline-row">
                    <input
                      type="text"
                      placeholder="Add factual investigation note (append-only)…"
                      value={noteBody}
                      onChange={(e) => setNoteBody(e.target.value)}
                    />
                    <button
                      type="button"
                      className="btn-secondary"
                      disabled={actionBusy || !noteBody.trim()}
                      onClick={() =>
                        void runAction(async () => {
                          const r = await api.caseAddNote(detail.id, noteBody.trim(), detail.version);
                          setNoteBody('');
                          return r;
                        }, 'Note appended.')
                      }
                    >
                      <MessageSquarePlus size={13} aria-hidden="true" /> Add note
                    </button>
                  </div>
                )}

                <ul className="f10-timeline">
                  {detail.recent_activity.map((act) => (
                    <li key={act.id} className={act.is_note ? 'note' : ''}>
                      <div className="f10-muted-xs">
                        <Clock size={11} aria-hidden="true" />{' '}
                        {act.created_at ? new Date(act.created_at).toLocaleString() : '—'} ·{' '}
                        <strong>{act.actor ? `${act.actor.name} (${act.actor.role})` : 'System'}</strong> ·{' '}
                        <code>{act.action}</code>
                      </div>
                      {act.body && <div className="f10-note-body">{act.body}</div>}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          )}
        </section>
      </div>
      )}
    </div>
  );
}
