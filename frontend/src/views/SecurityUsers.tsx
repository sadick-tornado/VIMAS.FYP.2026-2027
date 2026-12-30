import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { KeyRound, RefreshCw, Shield, UserPlus, Users } from 'lucide-react';

import {
  api,
  type ManagedUser,
  type SecurityRole,
  type User,
} from '../services/api';
import { EmptyState, LoadingIndicator, Modal, Notice, SecondaryHeader, type SubTab, PasswordInput } from '../components/ui';
import { useConfirm } from '../components/ConfirmDialog';

const roleHelp: Record<string, string> = {
  admin: 'Full access to the application, accounts, settings, and security logs.',
  operator: 'Can manage cameras, monitoring, rules, analysis, and event statuses.',
  viewer: 'Read-only access to the monitoring workspace and camera events.',
};

export default function SecurityUsers({ currentUser }: { currentUser: User }) {
  const confirm = useConfirm();
  const [users, setUsers] = useState<ManagedUser[]>([]);
  const [roles, setRoles] = useState<SecurityRole[]>([]);
  const [busy, setBusy] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editName, setEditName] = useState('');
  const [editEmail, setEditEmail] = useState('');
  const [editPassword, setEditPassword] = useState('');

  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [role, setRole] = useState<'operator' | 'viewer'>('operator');

  const load = useCallback(async () => {
    setBusy(true);
    setError('');
    try {
      const [userRows, roleRows] = await Promise.all([
        api.securityUsers(),
        api.securityRoles(),
      ]);
      setUsers(userRows);
      setRoles(roleRows);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not load user accounts.');
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const createUser = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (saving) return;
    setSaving(true);
    setError('');
    setSuccess('');
    try {
      await api.createSecurityUser({ name, email, password, role });
      setName('');
      setEmail('');
      setPassword('');
      setActiveTab('accounts');
      setSuccess('Account created. Give the user their initial password securely.');
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not create the account.');
    } finally {
      setSaving(false);
    }
  };

  const beginEdit = (user: ManagedUser) => {
    setEditingId(String(user.id));
    setEditName(user.name);
    setEditEmail(user.email);
    setEditPassword('');
    setError('');
    setSuccess('');
  };

  const saveEdit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!editingId || saving) return;
    setSaving(true);
    setError('');
    setSuccess('');
    try {
      await api.updateSecurityUser(editingId, {
        name: editName,
        email: editEmail,
        ...(editPassword ? { password: editPassword } : {}),
      });
      setEditingId(null);
      setSuccess('Account details updated.');
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not update the account.');
    } finally {
      setSaving(false);
    }
  };

  const changeRole = async (user: ManagedUser, nextRole: ManagedUser['role']) => {
    if (user.role === nextRole) return;
    setSaving(true);
    setError('');
    setSuccess('');
    try {
      await api.updateSecurityUser(user.id, { role: nextRole });
      setSuccess(`${user.name}'s role changed to ${nextRole}.`);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not change the role.');
    } finally {
      setSaving(false);
    }
  };

  const toggleActive = async (user: ManagedUser) => {
    setSaving(true);
    setError('');
    setSuccess('');
    try {
      await api.updateSecurityUser(user.id, { is_active: !user.is_active });
      setSuccess(`${user.name}'s account is ${user.is_active ? 'deactivated' : 'active'}.`);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not change account status.');
    } finally {
      setSaving(false);
    }
  };

  const deleteUser = async (user: ManagedUser) => {
    const confirmed = await confirm({
      title: 'Delete user account?',
      message: `Permanently delete ${user.name} (${user.email})? Their account and private video-analysis history will be removed while security audit logs remain preserved.`,
      consequences: 'Deactivating an account is reversible and safer than permanent deletion.',
      confirmLabel: 'Delete Account',
      cancelLabel: 'Keep Account',
      tone: 'danger',
    });
    if (!confirmed) return;
    setSaving(true);
    setError('');
    setSuccess('');
    try {
      await api.deleteSecurityUser(user.id);
      setSuccess(`${user.name}'s account was permanently deleted.`);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not delete the account.');
    } finally {
      setSaving(false);
    }
  };

  type UserTab = 'accounts' | 'create' | 'roles';
  const [activeTab, setActiveTab] = useState<UserTab>('accounts');

  const userTabs: SubTab<UserTab>[] = [
    { id: 'accounts', label: 'User Accounts', icon: Users, badge: users.length || undefined },
    { id: 'create', label: 'Create Account', icon: UserPlus },
    { id: 'roles', label: 'Roles & Permissions', icon: Shield, badge: roles.length || undefined },
  ];

  return (
    <div className="view security-view">
      <SecondaryHeader<UserTab>
        tabs={userTabs}
        activeTab={activeTab}
        onTabChange={setActiveTab}
        actions={(
          <button type="button" className="button button-secondary button-sm" onClick={() => void load()} disabled={busy}>
            <RefreshCw size={14} className={busy ? 'spin' : ''} />
            Refresh
          </button>
        )}
      />

      {error && <Notice kind="error">{error}</Notice>}
      {success && <Notice kind="success">{success}</Notice>}

      {/* TAB 3: ROLES & PERMISSIONS */}
      {activeTab === 'roles' && (
        <section className="panel security-role-panel">
          <div className="panel-heading">
            <div>
              <h2>Roles & permissions</h2>
              <p>Permissions are checked by the API on every request.</p>
            </div>
            <span className="panel-heading-icon"><Shield size={18} /></span>
          </div>
        <div className="security-role-grid">
          {roles.map(item => (
            <article className="security-role-card" key={item.id}>
              <div className="security-role-title">
                <b>{item.name}</b>
                <span>{item.permissions.length} permissions</span>
              </div>
              <p>{roleHelp[item.id]}</p>
              {item.permissions.length > 0 ? (
                <ul>
                  {item.permissions.map(permission => (
                    <li key={permission}>{item.permission_descriptions[permission]}</li>
                  ))}
                </ul>
              ) : (
                <span className="security-readonly-label">Read-only workspace access</span>
              )}
            </article>
          ))}
        </div>
      </section>
      )}

      {/* TAB 2: CREATE ACCOUNT */}
      {activeTab === 'create' && (
        <section className="panel security-create-panel" style={{ maxWidth: '640px', margin: '0 auto' }}>
          <div className="panel-heading">
            <div>
              <h2>Create account</h2>
              <p>New accounts are created by an administrator.</p>
            </div>
            <span className="panel-heading-icon"><UserPlus size={18} /></span>
          </div>
          <form className="security-form" onSubmit={createUser}>
            <label>
              <span>Full name</span>
              <input required maxLength={120} value={name} onChange={event => setName(event.target.value)} />
            </label>
            <label>
              <span>Email address</span>
              <input required type="email" value={email} onChange={event => setEmail(event.target.value)} />
            </label>
            <label>
              <span>Initial password</span>
              <PasswordInput required minLength={10} maxLength={256} value={password} onChange={event => setPassword(event.target.value)} />
            </label>
            <label>
              <span>Role</span>
              <select value={role} onChange={event => setRole(event.target.value as 'operator' | 'viewer')}>
                <option value="operator">Operator</option>
                <option value="viewer">Viewer</option>
              </select>
            </label>
            <button type="submit" className="button button-primary" disabled={saving}>
              <UserPlus size={15} />
              Create account
            </button>
          </form>
        </section>
      )}

      {/* TAB 1: ACCOUNTS LIST */}
      {activeTab === 'accounts' && (
        <section className="panel security-users-panel">
          <div className="panel-heading">
            <div>
              <h2>Accounts</h2>
              <p>{users.length} account{users.length === 1 ? '' : 's'} · deactivation preserves history</p>
            </div>
            <span className="panel-heading-icon"><Users size={18} /></span>
          </div>

          {busy && users.length === 0 ? (
            <LoadingIndicator label="Loading accounts" />
          ) : users.length === 0 ? (
            <EmptyState icon={Users} title="No user accounts" description="Create an account to give an operator or viewer access." />
          ) : (
            <div className="table-wrap">
              <table className="security-users-table">
                <thead>
                  <tr><th>User</th><th>Role</th><th>Status</th><th>Actions</th></tr>
                </thead>
                <tbody>
                  {users.map(user => (
                    <tr key={user.id}>
                      <td>
                        <b>{user.name}</b>
                        <small className="cell-sub">{user.email}</small>
                      </td>
                      <td>
                        <select
                          className="compact-select"
                          aria-label={`Role for ${user.name}`}
                          value={user.role}
                          onChange={event => void changeRole(user, event.target.value as ManagedUser['role'])}
                          disabled={saving || String(user.id) === String(currentUser.id)}
                        >
                          <option value="admin">Admin</option>
                          <option value="operator">Operator</option>
                          <option value="viewer">Viewer</option>
                        </select>
                      </td>
                      <td>
                        <span className={`security-account-state ${user.is_active ? 'active' : 'inactive'}`}>
                          {user.is_active ? 'Active' : 'Deactivated'}
                        </span>
                      </td>
                      <td>
                        <div className="security-row-actions">
                          <button type="button" className="button button-secondary button-small" onClick={() => beginEdit(user)} disabled={saving}>
                            <KeyRound size={13} /> Edit
                          </button>
                          <button type="button" className="button button-secondary button-small" onClick={() => void toggleActive(user)} disabled={saving || String(user.id) === String(currentUser.id)}>
                            {user.is_active ? 'Deactivate' : 'Activate'}
                          </button>
                          <button type="button" className="button button-danger button-small" onClick={() => void deleteUser(user)} disabled={saving || String(user.id) === String(currentUser.id)}>
                            Delete
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      <Modal
        open={editingId !== null}
        onClose={() => {
          if (!saving) setEditingId(null);
        }}
        title="Edit account"
        description="Update the account profile or optionally set a new password."
        size="medium"
        footer={(
          <>
            <button type="button" className="button button-secondary" onClick={() => setEditingId(null)} disabled={saving}>
              Cancel
            </button>
            <button type="submit" form="security-account-edit" className="button button-primary" disabled={saving}>
              {saving ? 'Saving…' : 'Save account'}
            </button>
          </>
        )}
      >
        <form id="security-account-edit" className="security-form security-edit-form" onSubmit={saveEdit} aria-busy={saving}>
          <label><span>Full name</span><input required maxLength={120} value={editName} onChange={event => setEditName(event.target.value)} disabled={saving} /></label>
          <label><span>Email address</span><input required type="email" value={editEmail} onChange={event => setEditEmail(event.target.value)} disabled={saving} /></label>
          <label><span>Reset password</span><PasswordInput minLength={10} maxLength={256} value={editPassword} onChange={event => setEditPassword(event.target.value)} disabled={saving} /></label>
          <p className="security-edit-hint">Leave the password empty to keep the current password.</p>
        </form>
      </Modal>
    </div>
  );
}
