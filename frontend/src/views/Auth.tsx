import { useState, type FormEvent } from 'react';

import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  Contrast,
  Globe,
  KeyRound,
  LifeBuoy,
  LoaderCircle,
  LogIn,
  LogOut,
  Type,
  UserPlus,
  Volume2,
  VolumeX,
  Wifi,
  WifiOff,
  X,
} from 'lucide-react';

import {
  api,
  clearAccessToken,
  type User,
} from '../services/api';

import {
  LoadingIndicator,
  Notice,
  PasswordInput,
  SecondaryHeader,
  type SubTab,
} from '../components/ui';
import { ThemePicker } from '../components/ThemePicker';
import { LanguageSwitcher } from '../components/LanguageSwitcher';
import { LoginVisualCarousel } from '../components/LoginVisualCarousel';
import { TechnicalDetails, useUiMode } from '../components/Disclosure';
import { DEFAULT_LIGHT_THEME_ID } from '../services/themes';
import {
  FONT_SCALE_OPTIONS,
  type FontScalePreset,
} from '../services/accessibilityPrefs';
import { playAudioCue } from '../services/audioFeedback';
import { humanizeError } from '../services/errorMessages';
import { openHelpDrawer } from '../services/helpTopics';

interface AuthProps {
  user: User | null;
  onUser: (user: User | null) => void;
  apiOnline?: boolean | null;
  committedThemeId?: string;
  previewThemeId?: string | null;
  onPreviewTheme?: (themeId: string | null) => void;
  onSelectTheme?: (themeId: string) => void;
  onSignOut?: () => void;
  fontScale?: FontScalePreset;
  onFontScaleChange?: (scale: FontScalePreset) => void;
  highContrast?: boolean;
  onHighContrastChange?: (enabled: boolean) => void;
  soundEnabled?: boolean;
  onSoundEnabledChange?: (enabled: boolean) => void;
}

type AuthFieldKey = 'name' | 'email' | 'password' | 'confirmPassword';

interface FieldErrorPopupProps {
  id: string;
  message?: string;
  onDismiss: () => void;
}

function FieldErrorPopup({ id, message, onDismiss }: FieldErrorPopupProps) {
  if (!message) return null;
  return (
    <div
      id={id}
      className="auth-float-popup auth-float-popup--field"
      role="alert"
      aria-live="assertive"
    >
      <AlertCircle size={14} className="auth-float-icon" aria-hidden="true" />
      <span className="auth-float-text">{message}</span>
      <button
        type="button"
        className="auth-float-close"
        aria-label="Dismiss error"
        onClick={(event) => {
          event.preventDefault();
          event.stopPropagation();
          onDismiss();
        }}
      >
        <X size={13} aria-hidden="true" />
      </button>
      <span className="auth-float-arrow" aria-hidden="true" />
    </div>
  );
}

export default function Auth({
  user,
  onUser,
  apiOnline = null,
  committedThemeId = DEFAULT_LIGHT_THEME_ID,
  previewThemeId = null,
  onPreviewTheme,
  onSelectTheme,
  onSignOut,
  fontScale = '100',
  onFontScaleChange,
  highContrast = false,
  onHighContrastChange,
  soundEnabled = true,
  onSoundEnabledChange,
}: AuthProps) {
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [registerStep, setRegisterStep] = useState<1 | 2>(1);

  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [bootstrapToken, setBootstrapToken] = useState('');
  const [totpCode, setTotpCode] = useState('');
  const [mfaRequired, setMfaRequired] = useState(false);

  const [busy, setBusy] = useState(false);
  const [checkingStep, setCheckingStep] = useState(false);

  const { advancedMode, setAdvancedMode } = useUiMode();

  const [error, setError] = useState('');
  const [errorHelpTopicId, setErrorHelpTopicId] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<AuthFieldKey, string>>>({});
  const [message, setMessage] = useState('');

  const clearFieldError = (field: AuthFieldKey) => {
    setFieldErrors((prev) => {
      if (!prev[field]) return prev;
      const next = { ...prev };
      delete next[field];
      return next;
    });
  };

  const clearAllFeedback = () => {
    if (error) setError('');
    if (errorHelpTopicId) setErrorHelpTopicId(null);
    if (message) setMessage('');
  };

  const focusControl = (elementId: string) => {
    window.setTimeout(() => {
      const el = document.getElementById(elementId) as HTMLInputElement | null;
      el?.focus();
    }, 40);
  };

  // Real-time interactive validation & password strength feedback
  const emailValid = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim());
  const nameValid = name.trim().length >= 2;
  const pwdHasLen = password.length >= 10;
  const pwdHasCase = /[a-z]/.test(password) && /[A-Z]/.test(password);
  const pwdHasNum = /\d/.test(password);
  const pwdHasSym = /[^A-Za-z0-9]/.test(password);
  const pwdScore =
    (pwdHasLen ? 1 : 0) +
    (pwdHasCase ? 1 : 0) +
    (pwdHasNum ? 1 : 0) +
    (pwdHasSym ? 1 : 0);
  const pwdStrengthMeta =
    password.length === 0
      ? { label: 'Enter at least 10 characters', tone: 'idle', pct: 0 }
      : pwdScore <= 1
        ? { label: 'Weak', tone: 'weak', pct: 25 }
        : pwdScore === 2
          ? { label: 'Fair', tone: 'fair', pct: 55 }
          : pwdScore === 3
            ? { label: 'Strong', tone: 'strong', pct: 82 }
            : { label: 'Excellent', tone: 'excellent', pct: 100 };
  const confirmMatches = confirmPassword.length > 0 && confirmPassword === password;
  const confirmMismatch = confirmPassword.length > 0 && confirmPassword !== password;

  // Validate Register Step 1 (Name + Email format AND backend uniqueness) before sliding to Step 2.
  const advanceRegisterStep = async () => {
    if (busy || checkingStep) return;
    clearAllFeedback();

    const trimmedName = name.trim();
    const trimmedEmail = email.trim();

    if (!trimmedName) {
      setFieldErrors({ name: 'Enter your full name.' });
      focusControl('auth-reg-name');
      return;
    }
    if (trimmedName.length < 2) {
      setFieldErrors({ name: 'Name must be at least 2 characters.' });
      focusControl('auth-reg-name');
      return;
    }
    if (!trimmedEmail) {
      setFieldErrors({ email: 'Enter your email address.' });
      focusControl('auth-reg-email');
      return;
    }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(trimmedEmail)) {
      setFieldErrors({ email: 'Enter a valid email address.' });
      focusControl('auth-reg-email');
      return;
    }

    // Only authenticated administrators may query /api/auth/check-availability (VIMAS-AUD-SEC-009).
    if (user?.role !== 'admin') {
      setFieldErrors({});
      setRegisterStep(2);
      window.setTimeout(() => {
        const el = document.getElementById('auth-reg-password') as HTMLInputElement | null;
        el?.focus();
      }, 220);
      return;
    }

    setCheckingStep(true);
    setFieldErrors({});
    try {
      const availability = await api.checkAuthAvailability({
        name: trimmedName,
        email: trimmedEmail,
      });

      if (!availability.available) {
        const nextErrors: Partial<Record<AuthFieldKey, string>> = {};
        if (!availability.name_available) {
          nextErrors.name =
            availability.name_error || 'This name is already registered.';
        }
        if (!availability.email_available) {
          nextErrors.email =
            availability.email_error || 'This email is already registered.';
        }
        setFieldErrors(nextErrors);
        focusControl(nextErrors.name ? 'auth-reg-name' : 'auth-reg-email');
        return;
      }

      setFieldErrors({});
      setRegisterStep(2);
      window.setTimeout(() => {
        const el = document.getElementById('auth-reg-password') as HTMLInputElement | null;
        el?.focus();
      }, 220);
    } catch (cause) {
      const rawDetail = cause instanceof Error ? cause.message : String(cause ?? '');
      const lower = rawDetail.toLowerCase();
      if (lower.includes('email') || lower.includes('special-use') || lower.includes('@-sign')) {
        setFieldErrors({ email: 'Enter a valid email address.' });
        focusControl('auth-reg-email');
      } else if (lower.includes('name')) {
        setFieldErrors({ name: 'Enter your full name.' });
        focusControl('auth-reg-name');
      } else {
        const friendly = humanizeError(cause, 'verify your account details');
        setError(`${friendly.message} ${friendly.hint}`);
        setErrorHelpTopicId(friendly.helpTopicId);
      }
    } finally {
      setCheckingStep(false);
    }
  };

  // Return from Register Step 2 back to Step 1 without losing entered values.
  const backToIdentityStep = () => {
    if (busy || checkingStep) return;
    setFieldErrors({});
    clearAllFeedback();
    setRegisterStep(1);
    window.setTimeout(() => {
      const el = document.getElementById('auth-reg-name') as HTMLInputElement | null;
      el?.focus();
    }, 220);
  };

  // Authenticate against the existing backend.
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();

    if (busy || checkingStep) {
      return;
    }

    // In Register Step 1, pressing Enter or clicking Next verifies name & email before advancing.
    if (mode === 'register' && registerStep === 1) {
      await advanceRegisterStep();
      return;
    }

    const trimmedEmail = email.trim();
    const trimmedName = name.trim();
    if (mode === 'login') {
      if (!trimmedEmail) {
        setFieldErrors({ email: 'Enter your email address.' });
        setError('');
        setErrorHelpTopicId(null);
        focusControl('auth-login-email');
        return;
      }
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(trimmedEmail)) {
        setFieldErrors({ email: 'Enter a valid email address.' });
        setError('');
        setErrorHelpTopicId(null);
        focusControl('auth-login-email');
        return;
      }
      if (!password) {
        setFieldErrors({ password: 'Enter your password.' });
        setError('');
        setErrorHelpTopicId(null);
        focusControl('auth-login-password');
        return;
      }
    } else {
      if (!trimmedName || trimmedName.length < 2 || !trimmedEmail || !emailValid) {
        setRegisterStep(1);
        await advanceRegisterStep();
        return;
      }
      if (!password) {
        setFieldErrors({ password: 'Enter your password.' });
        setError('');
        setErrorHelpTopicId(null);
        focusControl('auth-reg-password');
        return;
      }
      if (password.length < 10) {
        setFieldErrors({ password: 'Use at least 10 characters.' });
        setError('');
        setErrorHelpTopicId(null);
        focusControl('auth-reg-password');
        return;
      }
      if (!confirmPassword) {
        setFieldErrors({ confirmPassword: 'Confirm your password.' });
        setError('');
        setErrorHelpTopicId(null);
        focusControl('auth-reg-confirm');
        return;
      }
      if (password !== confirmPassword) {
        setFieldErrors({ confirmPassword: 'Passwords do not match.' });
        setError('');
        setErrorHelpTopicId(null);
        focusControl('auth-reg-confirm');
        return;
      }
    }

    setBusy(true);
    setFieldErrors({});
    setError('');
    setErrorHelpTopicId(null);
    setMessage('');

    try {
      const response =
        mode === 'login'
          ? await api.login({
              email: trimmedEmail,
              password,
              ...(totpCode.trim() ? { totp_code: totpCode.trim() } : {}),
            })
          : await api.register({
              name: trimmedName,
              email: trimmedEmail,
              password,
              ...(bootstrapToken.trim() ? { bootstrap_token: bootstrapToken.trim() } : {}),
            });

      if (!response.user) {
        throw new Error(
          'The API response did not include user account details.'
        );
      }

      setPassword('');
      setConfirmPassword('');
      setBootstrapToken('');
      setTotpCode('');
      setMfaRequired(false);
      setRegisterStep(1);
      setMessage(
        mode === 'login'
          ? 'Signed in successfully.'
          : 'Account created and signed in.'
      );
      onUser(response.user);
    } catch (cause) {
      const rawDetail = cause instanceof Error ? cause.message : String(cause ?? '');
      const lower = rawDetail.toLowerCase();
      if (mode === 'login' && lower.includes('mfa')) {
        setMfaRequired(true);
        setError(rawDetail);
        focusControl('auth-login-totp');
        return;
      }
      const friendly = humanizeError(
        cause,
        mode === 'login' ? 'sign in' : 'create your account',
      );

      // Route field-specific API validation errors directly to the linked input popup
      const isCredentialPairError =
        lower.includes('email or password') ||
        lower.includes('invalid credentials') ||
        lower.includes('incorrect');

      if (!isCredentialPairError && lower.includes('email')) {
        if (mode === 'register' && registerStep === 2) {
          setRegisterStep(1);
        }
        setFieldErrors({ email: friendly.message });
        focusControl(mode === 'login' ? 'auth-login-email' : 'auth-reg-email');
      } else if (!isCredentialPairError && lower.includes('password')) {
        setFieldErrors({ password: friendly.message });
        focusControl(mode === 'login' ? 'auth-login-password' : 'auth-reg-password');
      } else if (!isCredentialPairError && mode === 'register' && lower.includes('name')) {
        setRegisterStep(1);
        setFieldErrors({ name: friendly.message });
        focusControl('auth-reg-name');
      } else {
        // General / auth / server error floats directly at the Sign in / Create account toggle
        setError(`${friendly.message} ${friendly.hint}`);
        setErrorHelpTopicId(friendly.helpTopicId);
      }
    } finally {
      setBusy(false);
    }
  };

  // Log out from this browser and return to isolated full-screen sign-in.
  const logout = () => {
    setPassword('');
    setConfirmPassword('');
    setRegisterStep(1);
    setFieldErrors({});
    setError('');
    setErrorHelpTopicId(null);
    setMessage('');

    if (onSignOut) {
      onSignOut();
      return;
    }

    clearAccessToken();
    onUser(null);
  };

  // Change between sign-in and account creation.
  const changeMode = (nextMode: 'login' | 'register') => {
    if (busy || checkingStep || nextMode === mode) {
      return;
    }

    setMode(nextMode);
    setRegisterStep(1);
    setPassword('');
    setConfirmPassword('');
    setFieldErrors({});
    setError('');
    setErrorHelpTopicId(null);
    setMessage('');
  };

  // -------------------------------------------------------------------------
  // ISOLATED FULL-SCREEN AUTH PORTAL (unauthenticated landing screen)
  // No topbar, no sidebar, no access to main workspace routes.
  // -------------------------------------------------------------------------
  if (!user) {
    const togglePopupText = error || message;
    const togglePopupKind = error ? 'error' : 'success';

    return (
      <div className="auth-fullscreen" role="main" aria-label="VIMAS Sign In and Registration">
        <div className="auth-ambient-layer" aria-hidden="true">
          <span className="auth-ambient-orb orb-a" />
          <span className="auth-ambient-orb orb-b" />
        </div>
        <div className="auth-fullscreen-utilities">
          <div
            className={`connection-pill ${
              apiOnline === true
                ? 'connected'
                : apiOnline === false
                  ? 'disconnected'
                  : ''
            }`}
            title="Backend connection status"
          >
            {apiOnline === true ? (
              <Wifi size={14} className="connection-icon" aria-hidden="true" />
            ) : apiOnline === false ? (
              <WifiOff size={14} className="connection-icon" aria-hidden="true" />
            ) : (
              <LoaderCircle size={14} className="connection-icon spin" aria-hidden="true" />
            )}
            <span>
              {apiOnline === true
                ? 'API connected'
                : apiOnline === false
                  ? 'API unavailable'
                  : 'Checking API'}
            </span>
          </div>

          <LanguageSwitcher variant="pill" />

          {onPreviewTheme && onSelectTheme && (
            <ThemePicker
              committedThemeId={committedThemeId}
              previewThemeId={previewThemeId}
              onPreviewTheme={onPreviewTheme}
              onSelectTheme={onSelectTheme}
            />
          )}
        </div>

        <div className="auth-portal auth-portal-visual">
          {/* Left visual storytelling carousel */}
          <LoginVisualCarousel />

          {/* Right authentication card */}
          <section className="panel auth-card auth-card-enter" aria-label={mode === 'login' ? 'Sign in form' : 'Registration form'}>
            {/* Mode toggle pill placed directly at top of card with floating feedback popup */}
            <div className="auth-tabs-anchor">
              {togglePopupText && (
                <div
                  className={`auth-float-popup auth-float-popup--toggle is-${togglePopupKind} is-mode-${mode}`}
                  role={togglePopupKind === 'error' ? 'alert' : 'status'}
                  aria-live="assertive"
                >
                  {togglePopupKind === 'error' ? (
                    <AlertCircle size={15} className="auth-float-icon" aria-hidden="true" />
                  ) : (
                    <CheckCircle2 size={15} className="auth-float-icon" aria-hidden="true" />
                  )}
                  <div className="auth-float-body">
                    <span className="auth-float-text">{togglePopupText}</span>
                    {togglePopupKind === 'error' && errorHelpTopicId && (
                      <button
                        type="button"
                        className="auth-alert-help-btn"
                        onClick={() =>
                          openHelpDrawer({ tab: 'troubleshoot', topicId: errorHelpTopicId })
                        }
                      >
                        <LifeBuoy size={12} aria-hidden="true" />
                        <span>Troubleshoot</span>
                      </button>
                    )}
                  </div>
                  <button
                    type="button"
                    className="auth-float-close"
                    aria-label="Dismiss error"
                    onClick={() => {
                      setError('');
                      setErrorHelpTopicId(null);
                      setMessage('');
                    }}
                  >
                    <X size={13} aria-hidden="true" />
                  </button>
                  <span className="auth-float-arrow" aria-hidden="true" />
                </div>
              )}

              <div className={`auth-tabs auth-tabs-animated is-${mode}`} role="tablist" aria-label="Authentication mode">
                <span className="auth-tabs-slider" aria-hidden="true" />
                <button
                  type="button"
                  role="tab"
                  aria-selected={mode === 'login'}
                  className={mode === 'login' ? 'selected' : ''}
                  onClick={() => changeMode('login')}
                  disabled={busy || checkingStep}
                >
                  <LogIn size={15} />
                  Sign in
                </button>

                <button
                  type="button"
                  role="tab"
                  aria-selected={mode === 'register'}
                  className={mode === 'register' ? 'selected' : ''}
                  onClick={() => changeMode('register')}
                  disabled={busy || checkingStep}
                >
                  <UserPlus size={15} />
                  Create account
                </button>
              </div>
            </div>

            <div className="auth-card-head">
              <div key={`${mode}-${registerStep}`} className="auth-card-title-wrap auth-mode-swap">
                <h2>
                  {mode === 'login' ? 'Sign in' : 'Create account'}
                </h2>
                <p>
                  {mode === 'login'
                    ? 'Enter your email and password.'
                    : registerStep === 1
                      ? 'Enter your name and email.'
                      : 'Create a strong password.'}
                </p>
              </div>
            </div>

            {mode === 'login' ? (
              <form
                key="login-form"
                className="auth-form auth-mode-swap"
                onSubmit={(event) => void submit(event)}
                aria-busy={busy}
                noValidate
              >
                <label
                  htmlFor="auth-login-email"
                  className={`auth-field-group ${
                    fieldErrors.email ? 'is-error' : emailValid ? 'is-valid' : ''
                  }`}
                >
                  <span className="auth-field-label-row">
                    <span>Email address</span>
                    {!fieldErrors.email && email.trim().length > 0 && (
                      <span className={`auth-live-pill ${emailValid ? 'is-ok' : 'is-hint'}`}>
                        {emailValid ? (
                          <>
                            <Check size={12} aria-hidden="true" /> Valid email
                          </>
                        ) : (
                          'Enter full email'
                        )}
                      </span>
                    )}
                  </span>
                  <span className="auth-input-wrap">
                    <FieldErrorPopup
                      id="auth-err-login-email"
                      message={fieldErrors.email}
                      onDismiss={() => clearFieldError('email')}
                    />
                    <input
                      id="auth-login-email"
                      type="email"
                      autoComplete="email"
                      aria-invalid={Boolean(fieldErrors.email)}
                      aria-describedby={fieldErrors.email ? 'auth-err-login-email' : undefined}
                      value={email}
                      onChange={(event) => {
                        setEmail(event.target.value);
                        clearFieldError('email');
                        if (error) setError('');
                      }}
                      placeholder="operator@example.com"
                      disabled={busy}
                    />
                    <span className="auth-focus-beam" aria-hidden="true" />
                  </span>
                </label>

                <label
                  htmlFor="auth-login-password"
                  className={`auth-field-group ${fieldErrors.password ? 'is-error' : ''}`}
                >
                  <span className="auth-field-label-row">
                    <span>Password</span>
                  </span>
                  <span className="auth-input-wrap">
                    <FieldErrorPopup
                      id="auth-err-login-password"
                      message={fieldErrors.password}
                      onDismiss={() => clearFieldError('password')}
                    />
                    <PasswordInput
                      id="auth-login-password"
                      autoComplete="current-password"
                      aria-invalid={Boolean(fieldErrors.password)}
                      aria-describedby={fieldErrors.password ? 'auth-err-login-password' : undefined}
                      value={password}
                      onChange={(event) => {
                        setPassword(event.target.value);
                        clearFieldError('password');
                        if (error) setError('');
                      }}
                      placeholder="Enter your password"
                      disabled={busy}
                    />
                    <span className="auth-focus-beam" aria-hidden="true" />
                  </span>
                </label>

                {mfaRequired && (
                  <label htmlFor="auth-login-totp" className="auth-field-group">
                    <span className="auth-field-label-row">
                      <span>Authenticator code (MFA)</span>
                    </span>
                    <span className="auth-input-wrap">
                      <input
                        id="auth-login-totp"
                        type="text"
                        inputMode="numeric"
                        autoComplete="one-time-code"
                        value={totpCode}
                        onChange={(event) => {
                          setTotpCode(event.target.value);
                          if (error) setError('');
                        }}
                        placeholder="6-digit code"
                        disabled={busy}
                      />
                      <span className="auth-focus-beam" aria-hidden="true" />
                    </span>
                  </label>
                )}

                <button
                  type="submit"
                  className="button button-primary button-full auth-submit-btn"
                  disabled={busy}
                  aria-busy={busy}
                >
                  {busy ? (
                    <LoadingIndicator size="small" label="Authenticating" />
                  ) : (
                    <>
                      <LogIn size={16} />
                      Sign in
                    </>
                  )}
                </button>
              </form>
            ) : (
              <form
                key="register-form"
                className="auth-form auth-register-wizard auth-mode-swap"
                onSubmit={(event) => void submit(event)}
                aria-busy={busy}
                noValidate
              >
                {/* Compact 2-step indicator */}
                <div className="auth-stepper" aria-label="Registration steps">
                  <button
                    type="button"
                    className={`auth-step-pill ${
                      registerStep === 1 ? 'is-current' : 'is-done'
                    }`}
                    onClick={() => {
                      if (registerStep === 2) backToIdentityStep();
                    }}
                    disabled={busy || registerStep === 1}
                  >
                    {registerStep === 2 ? <Check size={12} aria-hidden="true" /> : null}
                    <span>1 · Details</span>
                  </button>
                  <span className={`auth-step-connector ${registerStep === 2 ? 'is-filled' : ''}`} aria-hidden="true" />
                  <span
                    className={`auth-step-pill ${registerStep === 2 ? 'is-current' : ''}`}
                    aria-current={registerStep === 2 ? 'step' : undefined}
                  >
                    <span>2 · Password</span>
                  </span>
                </div>

                {/* Horizontal sliding viewport: Step 1 (Name + Email) -> Step 2 (Password + Confirm) */}
                <div className="auth-step-viewport">
                  <div className={`auth-step-track is-step-${registerStep}`}>
                    {/* STEP 1: Name & Email */}
                    <div
                      className={`auth-step-pane ${registerStep === 1 ? 'is-active' : 'is-inactive'}`}
                      aria-hidden={registerStep !== 1}
                    >
                      <label
                        htmlFor="auth-reg-name"
                        className={`auth-field-group ${
                          fieldErrors.name ? 'is-error' : nameValid ? 'is-valid' : ''
                        }`}
                      >
                        <span className="auth-field-label-row">
                          <span>Full name</span>
                          {!fieldErrors.name && nameValid && (
                            <span className="auth-live-pill is-ok">
                              <Check size={12} aria-hidden="true" /> Ready
                            </span>
                          )}
                        </span>
                        <span className="auth-input-wrap">
                          <FieldErrorPopup
                            id="auth-err-reg-name"
                            message={fieldErrors.name}
                            onDismiss={() => clearFieldError('name')}
                          />
                          <input
                            id="auth-reg-name"
                            tabIndex={registerStep === 1 ? 0 : -1}
                            autoComplete="name"
                            aria-invalid={Boolean(fieldErrors.name)}
                            aria-describedby={fieldErrors.name ? 'auth-err-reg-name' : undefined}
                            value={name}
                            onChange={(event) => {
                              setName(event.target.value);
                              clearFieldError('name');
                              if (error) setError('');
                            }}
                            placeholder="e.g. Alex Mwangi"
                            disabled={busy || checkingStep || registerStep !== 1}
                          />
                          <span className="auth-focus-beam" aria-hidden="true" />
                        </span>
                      </label>

                      <label
                        htmlFor="auth-reg-email"
                        className={`auth-field-group ${
                          fieldErrors.email ? 'is-error' : emailValid ? 'is-valid' : ''
                        }`}
                      >
                        <span className="auth-field-label-row">
                          <span>Email address</span>
                          {!fieldErrors.email && email.trim().length > 0 && (
                            <span className={`auth-live-pill ${emailValid ? 'is-ok' : 'is-hint'}`}>
                              {emailValid ? (
                                <>
                                  <Check size={12} aria-hidden="true" /> Valid email
                                </>
                              ) : (
                                'Enter full email'
                              )}
                            </span>
                          )}
                        </span>
                        <span className="auth-input-wrap">
                          <FieldErrorPopup
                            id="auth-err-reg-email"
                            message={fieldErrors.email}
                            onDismiss={() => clearFieldError('email')}
                          />
                          <input
                            id="auth-reg-email"
                            type="email"
                            tabIndex={registerStep === 1 ? 0 : -1}
                            autoComplete="email"
                            aria-invalid={Boolean(fieldErrors.email)}
                            aria-describedby={fieldErrors.email ? 'auth-err-reg-email' : undefined}
                            value={email}
                            onChange={(event) => {
                              setEmail(event.target.value);
                              clearFieldError('email');
                              if (error) setError('');
                            }}
                            placeholder="operator@example.com"
                            disabled={busy || checkingStep || registerStep !== 1}
                          />
                          <span className="auth-focus-beam" aria-hidden="true" />
                        </span>
                      </label>

                      <button
                        type="submit"
                        tabIndex={registerStep === 1 ? 0 : -1}
                        className="button button-primary button-full auth-submit-btn"
                        disabled={busy || checkingStep || registerStep !== 1}
                        aria-busy={checkingStep}
                      >
                        {checkingStep ? (
                          <LoadingIndicator size="small" label="Checking" />
                        ) : (
                          <>
                            <span>Next</span>
                            <ArrowRight size={16} aria-hidden="true" />
                          </>
                        )}
                      </button>
                    </div>

                    {/* STEP 2: Password & Confirm Password */}
                    <div
                      className={`auth-step-pane ${registerStep === 2 ? 'is-active' : 'is-inactive'}`}
                      aria-hidden={registerStep !== 2}
                    >
                      <div className="auth-identity-chip">
                        <CheckCircle2 size={14} className="auth-identity-chip-icon" aria-hidden="true" />
                        <span className="auth-identity-chip-text" title={`${name.trim()} · ${email.trim()}`}>
                          <strong>{name.trim()}</strong> · {email.trim()}
                        </span>
                        <button
                          type="button"
                          tabIndex={registerStep === 2 ? 0 : -1}
                          className="auth-identity-edit-btn"
                          onClick={backToIdentityStep}
                          disabled={busy || registerStep !== 2}
                        >
                          Edit
                        </button>
                      </div>

                      <label
                        htmlFor="auth-reg-password"
                        className={`auth-field-group ${
                          fieldErrors.password ? 'is-error' : pwdHasLen ? 'is-valid' : ''
                        }`}
                      >
                        <span className="auth-field-label-row">
                          <span>Password</span>
                          {!fieldErrors.password && password.length > 0 && (
                            <span className={`auth-live-pill strength-${pwdStrengthMeta.tone}`}>
                              {pwdStrengthMeta.label}
                            </span>
                          )}
                        </span>
                        <span className="auth-input-wrap">
                          <FieldErrorPopup
                            id="auth-err-reg-password"
                            message={fieldErrors.password}
                            onDismiss={() => clearFieldError('password')}
                          />
                          <PasswordInput
                            id="auth-reg-password"
                            tabIndex={registerStep === 2 ? 0 : -1}
                            autoComplete="new-password"
                            aria-invalid={Boolean(fieldErrors.password)}
                            aria-describedby={fieldErrors.password ? 'auth-err-reg-password' : undefined}
                            value={password}
                            onChange={(event) => {
                              setPassword(event.target.value);
                              clearFieldError('password');
                              if (error) setError('');
                            }}
                            placeholder="Minimum 10 characters"
                            disabled={busy || registerStep !== 2}
                          />
                          <span className="auth-focus-beam" aria-hidden="true" />
                        </span>
                      </label>

                      <div className="auth-strength-meter auth-strength-compact" aria-live="polite">
                        <div className="auth-strength-track">
                          <div
                            className={`auth-strength-fill strength-${pwdStrengthMeta.tone}`}
                            style={{ width: `${pwdStrengthMeta.pct}%` }}
                          />
                        </div>
                        <div className="auth-criteria-list">
                          <span className={`auth-criterion ${pwdHasLen ? 'is-met' : ''}`}>
                            {pwdHasLen ? <Check size={11} aria-hidden="true" /> : null} 10+ chars
                          </span>
                          <span className={`auth-criterion ${pwdHasCase ? 'is-met' : ''}`}>
                            {pwdHasCase ? <Check size={11} aria-hidden="true" /> : null} Aa
                          </span>
                          <span className={`auth-criterion ${pwdHasNum ? 'is-met' : ''}`}>
                            {pwdHasNum ? <Check size={11} aria-hidden="true" /> : null} 0-9
                          </span>
                          <span className={`auth-criterion ${pwdHasSym ? 'is-met' : ''}`}>
                            {pwdHasSym ? <Check size={11} aria-hidden="true" /> : null} Symbol
                          </span>
                        </div>
                      </div>

                      <label
                        htmlFor="auth-reg-confirm"
                        className={`auth-field-group ${
                          fieldErrors.confirmPassword
                            ? 'is-error'
                            : confirmMatches
                              ? 'is-valid'
                              : confirmMismatch
                                ? 'is-mismatch'
                                : ''
                        }`}
                      >
                        <span className="auth-field-label-row">
                          <span>Confirm password</span>
                          {!fieldErrors.confirmPassword && confirmMatches && (
                            <span className="auth-live-pill is-ok">
                              <Check size={12} aria-hidden="true" /> Matches
                            </span>
                          )}
                          {!fieldErrors.confirmPassword && confirmMismatch && (
                            <span className="auth-live-pill is-bad">
                              <X size={12} aria-hidden="true" /> Does not match
                            </span>
                          )}
                        </span>
                        <span className="auth-input-wrap">
                          <FieldErrorPopup
                            id="auth-err-reg-confirm"
                            message={fieldErrors.confirmPassword}
                            onDismiss={() => clearFieldError('confirmPassword')}
                          />
                          <PasswordInput
                            id="auth-reg-confirm"
                            tabIndex={registerStep === 2 ? 0 : -1}
                            autoComplete="new-password"
                            aria-invalid={Boolean(fieldErrors.confirmPassword)}
                            aria-describedby={fieldErrors.confirmPassword ? 'auth-err-reg-confirm' : undefined}
                            value={confirmPassword}
                            onChange={(event) => {
                              setConfirmPassword(event.target.value);
                              clearFieldError('confirmPassword');
                              if (error) setError('');
                            }}
                            placeholder="Re-enter your password"
                            disabled={busy || registerStep !== 2}
                          />
                          <span className="auth-focus-beam" aria-hidden="true" />
                        </span>
                      </label>

                      <label htmlFor="auth-reg-bootstrap" className="auth-field-group">
                        <span className="auth-field-label-row">
                          <span>Initial setup bootstrap token</span>
                        </span>
                        <span className="auth-input-wrap">
                          <input
                            id="auth-reg-bootstrap"
                            type="password"
                            tabIndex={registerStep === 2 ? 0 : -1}
                            autoComplete="off"
                            value={bootstrapToken}
                            onChange={(event) => {
                              setBootstrapToken(event.target.value);
                              if (error) setError('');
                            }}
                            placeholder="Required only for first-run admin setup"
                            disabled={busy || registerStep !== 2}
                          />
                          <span className="auth-focus-beam" aria-hidden="true" />
                        </span>
                      </label>

                      <div className="auth-step-actions">
                        <button
                          type="button"
                          tabIndex={registerStep === 2 ? 0 : -1}
                          className="button button-secondary auth-step-back-btn"
                          onClick={backToIdentityStep}
                          disabled={busy || registerStep !== 2}
                        >
                          <ArrowLeft size={15} aria-hidden="true" />
                          <span>Back</span>
                        </button>

                        <button
                          type="submit"
                          tabIndex={registerStep === 2 ? 0 : -1}
                          className="button button-primary auth-submit-btn auth-step-finish-btn"
                          disabled={busy || registerStep !== 2}
                          aria-busy={busy}
                        >
                          {busy ? (
                            <LoadingIndicator size="small" label="Creating account" />
                          ) : (
                            <>
                              <UserPlus size={15} aria-hidden="true" />
                              <span>Create account</span>
                            </>
                          )}
                        </button>
                      </div>
                    </div>
                  </div>
                </div>
              </form>
            )}

            <p className="auth-footnote">
              {mode === 'login'
                ? 'Need an account? Contact an admin.'
                : 'First account becomes workspace admin.'}
            </p>
          </section>
        </div>
      </div>
    );
  }

  // -------------------------------------------------------------------------
  // AUTHENTICATED ACCOUNT & PROFILE VIEW (inside main workspace shell)
  // -------------------------------------------------------------------------
  const accountName =
    user.name ||
    user.username ||
    user.email ||
    'VIMAS user';

  const avatarInitial =
    accountName.charAt(0).toUpperCase() || 'U';

  const authTabs: SubTab<'profile'>[] = [
    { id: 'profile', label: 'Profile & Preferences', icon: KeyRound },
  ];

  return (
    <div className="view">
      <SecondaryHeader<'profile'>
        tabs={authTabs}
        activeTab="profile"
        onTabChange={() => {}}
        actions={
          <button
            type="button"
            className="button button-danger button-sm"
            onClick={logout}
          >
            <LogOut size={14} />
            Sign out
          </button>
        }
      />

      {error && <Notice kind="error">{error}</Notice>}
      {message && <Notice kind="success">{message}</Notice>}

      <section className="panel account-panel auth-profile-panel">
        <div className="panel-heading">
          <div>
            <h2>Account &amp; Session</h2>
            <p>Your session token is stored locally in this browser.</p>
          </div>
          <KeyRound size={19} />
        </div>

        <div className="account-current">
          <div className="account-avatar">
            <span>{avatarInitial}</span>
          </div>
          <div className="account-details">
            <span className="account-kicker">SIGNED IN</span>
            <h3>{accountName}</h3>
            <p>{user.email || 'Email not provided'}</p>
            {user.role && <span className="account-role">{user.role}</span>}
          </div>
          <button
            type="button"
            className="button button-danger"
            onClick={logout}
          >
            <LogOut size={15} />
            Sign out
          </button>
        </div>

        <div className="auth-pref-row">
          <div>
            <b className="auth-pref-heading">
              <Globe size={15} aria-hidden="true" /> Display Language
            </b>
            <p>
              Switch the entire VIMAS interface, help center, and natural-language event search between English and Kiswahili.
            </p>
          </div>
          <LanguageSwitcher variant="segmented" />
        </div>

        <div className="auth-pref-row">
          <div>
            <b>Interface Detail Level</b>
            <p>
              Keep technical metrics, raw IDs, hashes, and diagnostic controls hidden by default, or turn them on when debugging or demonstrating advanced capabilities.
            </p>
          </div>
          <button
            type="button"
            className={`btn btn-sm ${advancedMode ? 'btn-primary' : 'btn-secondary'}`}
            aria-pressed={advancedMode}
            onClick={() => setAdvancedMode(!advancedMode)}
          >
            {advancedMode ? 'Technical view: On' : 'Simple view (Recommended)'}
          </button>
        </div>

        <div className="auth-pref-row">
          <div>
            <b className="auth-pref-heading">
              <Type size={15} aria-hidden="true" /> Text Size
            </b>
            <p>
              Scale workspace typography comfortably across all screens while keeping layouts clean and readable. Also toggleable from Ctrl+K.
            </p>
          </div>
          <div className="hci-segmented" role="group" aria-label="Text size preset">
            {FONT_SCALE_OPTIONS.map((option) => (
              <button
                key={option.value}
                type="button"
                className={`hci-segment-btn ${fontScale === option.value ? 'is-active' : ''}`}
                aria-pressed={fontScale === option.value}
                onClick={() => onFontScaleChange?.(option.value)}
              >
                {option.value}%
              </button>
            ))}
          </div>
        </div>

        <div className="auth-pref-row">
          <div>
            <b className="auth-pref-heading">
              <Contrast size={15} aria-hidden="true" /> High-Contrast Boost
            </b>
            <p>
              Strengthen borders, secondary label contrast, and keyboard focus outlines on top of any of the 28 linear-gradient themes.
            </p>
          </div>
          <button
            type="button"
            className={`btn btn-sm ${highContrast ? 'btn-primary' : 'btn-secondary'}`}
            aria-pressed={highContrast}
            onClick={() => onHighContrastChange?.(!highContrast)}
          >
            {highContrast ? 'High contrast: On' : 'Standard contrast'}
          </button>
        </div>

        <div className="auth-pref-row">
          <div>
            <b className="auth-pref-heading">
              {soundEnabled ? <Volume2 size={15} aria-hidden="true" /> : <VolumeX size={15} aria-hidden="true" />} Sound Alerts
            </b>
            <p>
              Play subtle non-speech Web Audio chimes for critical fire/smoke alerts, errors, and completed video analyses (~150 ms response cue).
            </p>
          </div>
          <div className="auth-pref-actions">
            <button
              type="button"
              className={`btn btn-sm ${soundEnabled ? 'btn-primary' : 'btn-secondary'}`}
              aria-pressed={soundEnabled}
              onClick={() => onSoundEnabledChange?.(!soundEnabled)}
            >
              {soundEnabled ? 'Sound alerts: On' : 'Muted'}
            </button>
            <button
              type="button"
              className="btn btn-sm btn-secondary"
              onClick={() => playAudioCue('criticalAlert', true)}
              title="Preview critical alert chime"
            >
              Test chime
            </button>
          </div>
        </div>

        <TechnicalDetails summary="Local deployment & API connection notes">
          <div className="setup-list">
            <div>
              <span>01</span>
              <b>Local API endpoint: <code>localhost:8000</code></b>
            </div>
            <div>
              <span>02</span>
              <b>Configure cameras in Sites &amp; Cameras</b>
            </div>
            <div>
              <span>03</span>
              <b>Monitor live feeds or analyze recorded videos</b>
            </div>
          </div>
        </TechnicalDetails>
      </section>
    </div>
  );
}
