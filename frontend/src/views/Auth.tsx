
import { useEffect, useState, type FormEvent } from 'react';

import {
  KeyRound,
  LogIn,
  LogOut,
  UserPlus,
} from 'lucide-react';

import {
  api,
  clearAccessToken,
  getAccessToken,
  saveAccessToken,
  type User,
} from '../services/api';

import {
  LoadingIndicator,
  Notice,
  PasswordInput,
  PageTitle,
} from '../components/ui';

interface AuthProps {
  user: User | null;
  onUser: (user: User | null) => void;
}

export default function Auth({
  user,
  onUser,
}: AuthProps) {
  const [mode, setMode] = useState<'login' | 'register'>('login');

  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');

  const [busy, setBusy] = useState(false);

  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  // Restore the current authenticated account.
  useEffect(() => {
    if (!getAccessToken() || user) {
      return;
    }

    let active = true;

    api.me()
      .then((currentUser) => {
        if (active) {
          onUser(currentUser);
        }
      })
      .catch(() => {
        if (active) {
          clearAccessToken();
          onUser(null);
        }
      });

    return () => {
      active = false;
    };
  }, [user, onUser]);

  // Authenticate against the existing backend.
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();

    if (busy) {
      return;
    }

    setBusy(true);
    setError('');
    setMessage('');

    try {
      const response =
        mode === 'login'
          ? await api.login({
              email,
              password,
            })
          : await api.register({
              name,
              email,
              password,
            });

      if (!response.access_token) {
        throw new Error(
          'The API response did not include an access token.'
        );
      }

      // Preserve the existing token management.
      saveAccessToken(response.access_token);

      onUser(response.user);

      setPassword('');

      setMessage(
        mode === 'login'
          ? 'Signed in successfully.'
          : 'Account created and signed in.'
      );
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : 'Authentication request failed.'
      );
    } finally {
      setBusy(false);
    }
  };

  // Log out from this browser.
  const logout = () => {
    clearAccessToken();

    onUser(null);

    setPassword('');
    setError('');

    setMessage('Signed out on this device.');
  };

  // Change between sign-in and account creation.
  const changeMode = (nextMode: 'login' | 'register') => {
    if (busy) {
      return;
    }

    setMode(nextMode);
    setError('');
    setMessage('');
  };

  const accountName =
    user?.name ||
    user?.username ||
    user?.email ||
    'VIMAS user';

  const avatarInitial =
    accountName.charAt(0).toUpperCase() || 'U';

  return (
    <div className="view">

      <PageTitle
        eyebrow="LOCAL ACCOUNT"
        title="Account & setup"
        subtitle="Securely connect to your local VIMAS backend account system."
      />

      {/* Authentication feedback */}
      {error && (
        <Notice kind="error">
          {error}
        </Notice>
      )}

      {message && (
        <Notice kind="success">
          {message}
        </Notice>
      )}

      <div className="auth-layout">

        {/* Main account panel */}
        <section className="panel account-panel">

          <div className="panel-heading">
            <div>
              <h2>Authentication</h2>

              <p>
                Bearer tokens are stored locally in this browser.
              </p>
            </div>

            <KeyRound size={19} />
          </div>

          {user ? (

            /* Authenticated account */
            <div className="account-current">

              <div className="account-avatar">
                <span>{avatarInitial}</span>
              </div>

              <div className="account-details">
                <span className="account-kicker">
                  SIGNED IN
                </span>

                <h3>{accountName}</h3>

                <p>
                  {user.email || 'Email not provided by API'}
                </p>

                {user.role && (
                  <span className="account-role">
                    {user.role}
                  </span>
                )}
              </div>

              <button
                type="button"
                className="button button-secondary"
                onClick={logout}
              >
                <LogOut size={15} />
                Sign out
              </button>

            </div>

          ) : (

            <>
              {/* Authentication tabs */}
              <div className="auth-tabs">

                <button
                  type="button"
                  className={mode === 'login' ? 'selected' : ''}
                  onClick={() => changeMode('login')}
                  disabled={busy}
                  aria-pressed={mode === 'login'}
                >
                  <LogIn size={15} />
                  Sign in
                </button>

                <button
                  type="button"
                  className={mode === 'register' ? 'selected' : ''}
                  onClick={() => changeMode('register')}
                  disabled={busy}
                  aria-pressed={mode === 'register'}
                >
                  <UserPlus size={15} />
                  Create account
                </button>

              </div>

              {/* Authentication form */}
              <form
                className="auth-form"
                onSubmit={(event) => void submit(event)}
                aria-busy={busy}
              >

                {mode === 'register' && (
                  <label>
                    Name

                    <input
                      required
                      autoComplete="name"
                      value={name}
                      onChange={(event) =>
                        setName(event.target.value)
                      }
                      placeholder="Enter your full name"
                      disabled={busy}
                    />
                  </label>
                )}

                <label>
                  Email

                  <input
                    required
                    type="email"
                    autoComplete="email"
                    value={email}
                    onChange={(event) =>
                      setEmail(event.target.value)
                    }
                    placeholder="Enter your email address"
                    disabled={busy}
                  />
                </label>

                <label>
                  Password

                  <PasswordInput
                    required
                    minLength={10}
                    autoComplete={
                      mode === 'login'
                        ? 'current-password'
                        : 'new-password'
                    }
                    value={password}
                    onChange={(event) =>
                      setPassword(event.target.value)
                    }
                    placeholder="Enter your password"
                    disabled={busy}
                  />
                </label>

                {/* Animated submission button */}
                <button
                  type="submit"
                  className="button button-primary button-full"
                  disabled={busy}
                  aria-busy={busy}
                >

                  {busy ? (
                    <LoadingIndicator
                      size="small"
                      label={
                        mode === 'login'
                          ? 'Authenticating'
                          : 'Creating account'
                      }
                    />
                  ) : (
                    <>
                      {mode === 'login' ? (
                        <LogIn size={16} />
                      ) : (
                        <UserPlus size={16} />
                      )}

                      {mode === 'login'
                        ? 'Sign in'
                        : 'Create account'}
                    </>
                  )}

                </button>

              </form>

              <p className="auth-footnote">
                Create an account with your name, email,
                and a password of at least 10 characters.
                The first account created is the administrator.
              </p>
            </>
          )}

        </section>

        {/* Setup information panel */}
        <aside className="panel setup-panel">

          <div className="setup-mark">
            <KeyRound size={21} />
          </div>

          <h2>Local-first by design</h2>

          <p>
            VIMAS connects to the API proxied at{' '}
            <code>localhost:8000</code>. Configure the
            backend before expecting camera feeds,
            detections, or event data.
          </p>

          <div className="setup-list">

            <div>
              <span>01</span>
              <b>Start the backend service</b>
            </div>

            <div>
              <span>02</span>
              <b>Configure a camera source</b>
            </div>

            <div>
              <span>03</span>
              <b>Start monitoring</b>
            </div>

          </div>

        </aside>

      </div>

    </div>
  );
}
