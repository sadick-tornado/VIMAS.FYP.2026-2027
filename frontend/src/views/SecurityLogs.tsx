import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { AlertTriangle, RefreshCw, Search, ShieldCheck, Trash2 } from 'lucide-react';

import { api, type SecurityLog } from '../services/api';
import { EmptyState, LoadingIndicator, Notice, SecondaryHeader, type SubTab } from '../components/ui';
import { useConfirm } from '../components/ConfirmDialog';

function formatDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function detailsText(details: SecurityLog['details']): string {
  if (!details || Object.keys(details).length === 0) return '—';
  return Object.entries(details)
    .map(([key, value]) => `${key.replaceAll('_', ' ')}: ${
      typeof value === 'string' ? value : JSON.stringify(value)
    }`)
    .join(' · ');
}

export default function SecurityLogs() {
  const confirm = useConfirm();
  const [type, setType] = useState<'audit' | 'system'>('audit');
  const [level, setLevel] = useState('');
  const [search, setSearch] = useState('');
  const [appliedSearch, setAppliedSearch] = useState('');
  const [entries, setEntries] = useState<SecurityLog[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [retentionDays, setRetentionDays] = useState(90);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const pageSize = 100;

  const load = useCallback(async () => {
    setBusy(true);
    setError('');
    try {
      const result = await api.securityLogs({
        type,
        search: appliedSearch,
        level: type === 'system' ? level : undefined,
        limit: pageSize,
        offset,
      });
      setEntries(result.entries);
      setTotal(result.total);
      setRetentionDays(result.retention_days);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not load security logs.');
    } finally {
      setBusy(false);
    }
  }, [appliedSearch, level, offset, type]);

  useEffect(() => {
    void load();
  }, [load]);

  const submitSearch = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setOffset(0);
    setAppliedSearch(search.trim());
  };

  const purgeExpired = async () => {
    const confirmed = await confirm({
      title: 'Purge expired security logs?',
      message: `Permanently remove audit and system log entries older than ${retentionDays} days?`,
      consequences: 'Purged log records cannot be restored once removed.',
      confirmLabel: 'Purge Expired Logs',
      cancelLabel: 'Keep Logs',
      tone: 'danger',
    });
    if (!confirmed) return;
    setError('');
    setNotice('');
    try {
      const result = await api.purgeExpiredSecurityLogs();
      setNotice(`Removed ${result.audit_deleted} audit and ${result.system_deleted} system log entries older than ${result.retention_days} days.`);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not remove expired logs.');
    }
  };

  const pageStart = total === 0 ? 0 : offset + 1;
  const pageEnd = Math.min(offset + entries.length, total);

  const logTabs: SubTab<'audit' | 'system'>[] = [
    { id: 'audit', label: 'User & Security Activity', icon: ShieldCheck, badge: type === 'audit' ? total : undefined },
    { id: 'system', label: 'Backend Errors & Crashes', icon: AlertTriangle, badge: type === 'system' ? total : undefined },
  ];

  return (
    <div className="view security-view">
      <SecondaryHeader<'audit' | 'system'>
        tabs={logTabs}
        activeTab={type}
        onTabChange={(selectedType) => {
          setType(selectedType);
          setOffset(0);
        }}
        actions={(
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
            <button type="button" className="button button-secondary button-sm" onClick={() => void load()} disabled={busy}>
              <RefreshCw size={14} className={busy ? 'spin' : ''} />
              Refresh
            </button>
            <button type="button" className="button button-danger button-sm" onClick={() => void purgeExpired()} disabled={busy}>
              <Trash2 size={14} />
              Purge expired
            </button>
          </div>
        )}
      />

      <div className="security-log-notice">
        <ShieldCheck size={16} />
        <span>Administrator-only logs · entries are retained for {retentionDays} days · camera detections remain under Events.</span>
      </div>
      {error && <Notice kind="error">{error}</Notice>}
      {notice && <Notice kind="success">{notice}</Notice>}

      <section className="panel security-logs-panel">

        <div className="security-logs-toolbar">
          <div>
            <h2>{type === 'audit' ? 'Audit trail' : 'System errors & crashes'}</h2>
            <p>{total} record{total === 1 ? '' : 's'} in the last {retentionDays} days</p>
          </div>
          <form className="security-search" onSubmit={submitSearch}>
            <label>
              <Search size={15} />
              <input aria-label="Search logs" placeholder={type === 'audit' ? 'Search users, actions, screens' : 'Search source or error'} value={search} onChange={event => setSearch(event.target.value)} />
            </label>
            {type === 'system' && (
              <select aria-label="Filter by severity" className="compact-select" value={level} onChange={event => { setLevel(event.target.value); setOffset(0); }}>
                <option value="">All levels</option>
                <option value="error">Error</option>
                <option value="critical">Critical</option>
                <option value="warning">Warning</option>
              </select>
            )}
            <button className="button button-secondary" type="submit">Search</button>
          </form>
        </div>

        {busy && entries.length === 0 ? (
          <LoadingIndicator label="Loading security logs" />
        ) : entries.length === 0 ? (
          <EmptyState
            icon={type === 'audit' ? ShieldCheck : AlertTriangle}
            title={type === 'audit' ? 'No security activity found' : 'No backend errors found'}
            description={appliedSearch ? 'Try another search or clear the current filters.' : `No matching entries are available within the ${retentionDays}-day retention window.`}
          />
        ) : (
          <div className="table-wrap">
            <table className="security-logs-table">
              <thead>
                {type === 'audit' ? (
                  <tr><th>Time</th><th>User</th><th>Action</th><th>Target</th><th>Details</th></tr>
                ) : (
                  <tr><th>Time</th><th>Level</th><th>Source</th><th>Error</th><th>Request details</th></tr>
                )}
              </thead>
              <tbody>
                {entries.map(entry => (
                  <tr key={entry.id}>
                    <td>{formatDate(entry.created_at)}</td>
                    {type === 'audit' ? (
                      <>
                        <td>{entry.user_name || entry.user_email || (entry.user_id ? 'Deleted account' : 'Unauthenticated')}</td>
                        <td><b>{entry.action}</b></td>
                        <td>{entry.entity_type}{entry.entity_id ? <small className="cell-sub">{entry.entity_id}</small> : null}</td>
                        <td className="security-log-details">{detailsText(entry.details)}</td>
                      </>
                    ) : (
                      <>
                        <td><span className={`security-log-level level-${entry.level || 'error'}`}>{entry.level || 'error'}</span></td>
                        <td>{entry.source}</td>
                        <td><b>{entry.message}</b></td>
                        <td className="security-log-details">{detailsText(entry.details)}</td>
                      </>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <div className="security-log-pagination">
          <span>{pageStart}–{pageEnd} of {total}</span>
          <div>
            <button type="button" className="button button-secondary button-small" disabled={offset === 0 || busy} onClick={() => setOffset(Math.max(0, offset - pageSize))}>Previous</button>
            <button type="button" className="button button-secondary button-small" disabled={offset + entries.length >= total || busy} onClick={() => setOffset(offset + pageSize)}>Next</button>
          </div>
        </div>
      </section>
    </div>
  );
}
