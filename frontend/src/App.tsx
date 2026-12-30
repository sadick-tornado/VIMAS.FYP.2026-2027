import { useCallback, useEffect, useRef, useState } from 'react';
import { Aperture } from 'lucide-react';

import {
  api,
  clearAccessToken,
  UNAUTHORIZED_EVENT,
  type User,
} from './services/api';

import {
  Header,
  LoadingIndicator,
  PageActiveContext,
  SecondaryTopbarSlotContext,
  Sidebar,
  type PageKey,
} from './components/ui';
import {
  applyThemeToDocument,
  getThemeById,
  loadSavedThemeId,
  persistThemeId,
  resolveEffectiveTheme,
  THEME_ID_STORAGE_KEY,
} from './services/themes';
import { LANGUAGE_STORAGE_KEY } from './services/i18n';
import {
  applyFontScaleToDocument,
  applyHighContrastToDocument,
  loadFontScale,
  loadHighContrast,
  nextFontScale,
  persistFontScale,
  persistHighContrast,
  type FontScalePreset,
} from './services/accessibilityPrefs';
import {
  loadSoundAlertsEnabled,
  persistSoundAlertsEnabled,
  playAudioCue,
  SOUND_PREF_CHANGED_EVENT,
} from './services/audioFeedback';
import {
  OPEN_HELP_EVENT,
  type HelpDrawerTab,
  type OpenHelpDetail,
} from './services/helpTopics';
import {
  dispatchShortcutSave,
  focusActiveSearchInput,
  resolveGlobalShortcut,
} from './services/shortcuts';

import Overview from './views/Overview';
import CameraWall from './views/CameraWall';
import ZoneAnalytics from './views/ZoneAnalytics';
import ObjectTracks from './views/ObjectTracks';
import VehicleSightings from './views/VehicleSightings';
import EventSearch from './views/EventSearch';
import ReportsAnalytics from './views/ReportsAnalytics';
import CameraHealth from './views/CameraHealth';
import Cases from './views/Cases';
import LiveMonitor from './views/LiveMonitor';
import type { SearchFilterState } from './services/searchHelpers';
import type { AnalysisWallHandoff } from './services/analysisWallLayout';
import VideoAnalysis from './views/VideoAnalysis';
import Events from './views/Events';
import CameraManager from './views/CameraManager';
import SitesCameras, { type SitesCamerasTab } from './views/SitesCameras';
import Resources from './views/Resources';
import Settings from './views/Settings';
import SecurityUsers from './views/SecurityUsers';
import SecurityLogs from './views/SecurityLogs';
import Auth from './views/Auth';
import { NotificationViewport, notify } from './components/notifications';
import { ConfirmProvider, useConfirm } from './components/ConfirmDialog';
import { I18nProvider, useI18n } from './components/I18nProvider';
import {
  dismissBootSplash,
  hasActiveBootSplash,
  updateBootSplashStatus,
  waitForBootReadiness,
  type BootTargetScreen,
} from './services/bootReadiness';
import {
  UnsavedChangesProvider,
  useUnsavedChangesCheck,
} from './components/UnsavedChanges';
import { CommandPalette } from './components/CommandPalette';
import { HelpDrawer } from './components/HelpDrawer';
import {
  loadSavedAdvancedMode,
  persistAdvancedMode,
  UiModeContext,
} from './components/Disclosure';

function AppWorkspace() {
  const confirm = useConfirm();
  const { tx, setLocale } = useI18n();
  const { hasUnsavedChanges, dirtyLabels, confirmDiscardIfDirty } =
    useUnsavedChangesCheck();
  const bootFinishedRef = useRef<boolean>(!hasActiveBootSplash());

  const [page, setPage] = useState<PageKey>('overview');
  const [committedThemeId, setCommittedThemeId] = useState<string>(loadSavedThemeId);
  const [previewThemeId, setPreviewThemeId] = useState<string | null>(null);
  const effectiveTheme = resolveEffectiveTheme(committedThemeId, previewThemeId);
  const [secondarySlot, setSecondarySlot] = useState<HTMLDivElement | null>(null);
  const [advancedMode, setAdvancedModeState] = useState<boolean>(loadSavedAdvancedMode);

  // Accessibility & multimodal preferences (persisted in localStorage)
  const [fontScale, setFontScaleState] = useState<FontScalePreset>(loadFontScale);
  const [highContrast, setHighContrastState] = useState<boolean>(loadHighContrast);
  const [soundEnabled, setSoundEnabledState] = useState<boolean>(loadSoundAlertsEnabled);

  // Quick Command Palette & Two-Mode In-App Help Drawer
  const [commandPaletteOpen, setCommandPaletteOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [helpTab, setHelpTab] = useState<HelpDrawerTab>('guide');
  const [helpTopicId, setHelpTopicId] = useState<string | null>(null);

  const setAdvancedMode = useCallback((next: boolean) => {
    setAdvancedModeState(next);
    persistAdvancedMode(next);
  }, []);

  const setFontScale = useCallback((next: FontScalePreset) => {
    setFontScaleState(next);
    persistFontScale(next);
    applyFontScaleToDocument(next);
    notify(`Text size set to ${next}%.`, 'info', { durationMs: 3200 });
  }, []);

  const cycleFontScale = useCallback(() => {
    const next = nextFontScale(fontScale);
    setFontScale(next);
  }, [fontScale, setFontScale]);

  const setHighContrast = useCallback((next: boolean) => {
    setHighContrastState(next);
    persistHighContrast(next);
    applyHighContrastToDocument(next);
    notify(
      next ? 'High-contrast boost enabled.' : 'High-contrast boost disabled.',
      'info',
      { durationMs: 3200 },
    );
  }, []);

  const setSoundEnabled = useCallback((next: boolean) => {
    setSoundEnabledState(next);
    persistSoundAlertsEnabled(next);
    if (next) {
      playAudioCue('taskComplete', true);
      notify('Sound alerts enabled.', 'info', { durationMs: 3200 });
    } else {
      notify('Sound alerts muted.', 'info', { durationMs: 3200 });
    }
  }, []);

  const [user, setUser] = useState<User | null>(null);
  const [authChecking, setAuthChecking] = useState<boolean>(true);
  const [landingActive, setLandingActive] = useState(false);
  const [apiOnline, setApiOnline] = useState<boolean | null>(null);

  const [mobileOpen, setMobileOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);

  /*
   * These pages are mounted the first time the operator opens them.
   * After that, they remain mounted and are hidden when inactive.
   *
   * This is important because:
   * - VideoAnalysis owns the frontend job poller.
   * - LiveMonitor owns the browser WebSocket connection.
   */
  const [analysisVisited, setAnalysisVisited] = useState(false);
  const [liveVisited, setLiveVisited] = useState(false);
  const [pendingSearchFilters, setPendingSearchFilters] = useState<SearchFilterState | null>(null);
  const [pendingSitesTab, setPendingSitesTab] = useState<SitesCamerasTab | null>(null);
  const [pendingWallHandoff, setPendingWallHandoff] = useState<AnalysisWallHandoff | null>(null);
  const [analysisActiveTab, setAnalysisActiveTab] = useState<string>('config');
  const [wallFullscreen, setWallFullscreen] = useState<boolean>(false);

  const isMultiViewActive =
    page === 'wall' || (page === 'analysis' && analysisActiveTab === 'wall');

  const toggleWallFullscreen = useCallback(() => {
    if (!isMultiViewActive) return;
    setWallFullscreen((prev) => {
      const next = !prev;
      if (next) {
        setMobileOpen(false);
        setCommandPaletteOpen(false);
        setHelpOpen(false);
        notify('Full-screen wall active — press F or Esc to restore sidebar & topbars.', 'info', {
          durationMs: 3200,
        });
      }
      return next;
    });
  }, [isMultiViewActive]);

  // Automatically restore sidebar & topbars whenever leaving a multi-view screen
  useEffect(() => {
    if (!isMultiViewActive && wallFullscreen) {
      setWallFullscreen(false);
    }
  }, [isMultiViewActive, wallFullscreen]);

  const resetSessionWorkspace = useCallback(() => {
    setUser(null);
    setAuthChecking(false);
    setPage('overview');
    setMobileOpen(false);
    setAnalysisVisited(false);
    setLiveVisited(false);
    setPendingSearchFilters(null);
    setPendingWallHandoff(null);
    setAnalysisActiveTab('config');
    setWallFullscreen(false);
    setCommandPaletteOpen(false);
    setHelpOpen(false);
  }, []);

  const triggerWorkspaceLanding = useCallback(() => {
    setLandingActive(true);
  }, []);

  useEffect(() => {
    if (!landingActive) return;
    const timer = window.setTimeout(() => {
      setLandingActive(false);
    }, 1400);
    return () => window.clearTimeout(timer);
  }, [landingActive]);

  const handleUserChange = useCallback(
    (value: User | null) => {
      if (value) {
        setUser(value);
        setAuthChecking(false);
        setPage('overview');
        triggerWorkspaceLanding();
      } else {
        resetSessionWorkspace();
      }
    },
    [resetSessionWorkspace, triggerWorkspaceLanding],
  );

  // Explicit-verb Sign Out confirmation (HCI Decision #4 — prevents accidental slips)
  const handleSignOut = useCallback(async () => {
    const unsavedNotice = hasUnsavedChanges
      ? `You also have unsaved changes in ${dirtyLabels.join(', ')}. Signing out will discard them.`
      : undefined;

    const accepted = await confirm({
      title: 'Sign out of VIMAS?',
      message: 'You will return to the sign-in screen and your local session token on this device will be cleared.',
      consequences: unsavedNotice,
      confirmLabel: 'Sign Out',
      cancelLabel: 'Stay Signed In',
      tone: hasUnsavedChanges ? 'danger' : 'warn',
    });

    if (!accepted) {
      return;
    }

    try {
      await api.logout();
    } catch {
      // Best-effort server logout; cookies & local workspace are always cleared.
    }
    clearAccessToken();
    resetSessionWorkspace();
    notify('Signed out and session revoked.', 'info');
  }, [confirm, dirtyLabels, hasUnsavedChanges, resetSessionWorkspace]);

  const handlePreviewTheme = useCallback((nextId: string | null) => {
    setPreviewThemeId(nextId);
  }, []);

  const handleSelectTheme = useCallback((nextId: string) => {
    const resolved = getThemeById(nextId);
    setCommittedThemeId(resolved.id);
    setPreviewThemeId(null);
    persistThemeId(resolved.id);
  }, []);

  const openHelp = useCallback((tab: HelpDrawerTab = 'guide', topicId?: string) => {
    setCommandPaletteOpen(false);
    setHelpTab(tab);
    setHelpTopicId(topicId ?? null);
    setHelpOpen(true);
  }, []);

  useEffect(() => {
    applyThemeToDocument(effectiveTheme);
  }, [effectiveTheme]);

  // Apply org-wide default appearance preferences for sessions without a local browser override (FNC-003)
  useEffect(() => {
    if (!user) return;
    let cancelled = false;
    void api
      .systemPreferences()
      .then((prefs) => {
        if (cancelled) return;
        try {
          if (!window.localStorage.getItem(THEME_ID_STORAGE_KEY) && prefs.appearance?.default_theme_id) {
            setCommittedThemeId(getThemeById(prefs.appearance.default_theme_id).id);
          }
          if (!window.localStorage.getItem(LANGUAGE_STORAGE_KEY) && prefs.appearance?.default_locale) {
            setLocale(prefs.appearance.default_locale);
          }
        } catch {
          // Ignore storage access errors in restricted browser contexts.
        }
      })
      .catch(() => {
        // Non-blocking preference hydration.
      });
    return () => {
      cancelled = true;
    };
  }, [setLocale, user]);

  useEffect(() => {
    applyFontScaleToDocument(fontScale);
  }, [fontScale]);

  useEffect(() => {
    applyHighContrastToDocument(highContrast);
  }, [highContrast]);

  // Keep sound state synchronized if changed elsewhere.
  useEffect(() => {
    const handleSoundSync = (event: Event) => {
      const detail = (event as CustomEvent<{ enabled?: boolean }>).detail;
      if (typeof detail?.enabled === 'boolean') {
        setSoundEnabledState(detail.enabled);
      }
    };
    window.addEventListener(SOUND_PREF_CHANGED_EVENT, handleSoundSync);
    return () => window.removeEventListener(SOUND_PREF_CHANGED_EVENT, handleSoundSync);
  }, []);

  // Allow any error toast or screen to open the Two-Mode HelpDrawer directly.
  useEffect(() => {
    const handleOpenHelp = (event: Event) => {
      const detail = (event as CustomEvent<OpenHelpDetail>).detail ?? {};
      openHelp(detail.tab ?? 'guide', detail.topicId);
    };
    window.addEventListener(OPEN_HELP_EVENT, handleOpenHelp);
    return () => window.removeEventListener(OPEN_HELP_EVENT, handleOpenHelp);
  }, [openHelp]);

  /*
   * Backend health indicator.
   * This check is independent of the active page.
   */
  useEffect(() => {
    let mounted = true;

    const checkBackend = async () => {
      try {
        await api.health();
        if (mounted) {
          setApiOnline(true);
        }
      } catch {
        if (mounted) {
          setApiOnline(false);
        }
      }
    };

    void checkBackend();

    const interval = window.setInterval(
      () => void checkBackend(),
      30000,
    );

    return () => {
      mounted = false;
      window.clearInterval(interval);
    };
  }, []);

  /*
   * Restore the signed-in user from the HttpOnly session cookie.
   * Until verified, the main workspace stays gated. A bounded timeout prevents
   * an unresponsive backend from trapping initial boot indefinitely.
   */
  useEffect(() => {
    let mounted = true;
    let timedOut = false;
    const controller = new AbortController();
    setAuthChecking(true);

    const sessionTimeout = window.setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, 4500);

    api.me(controller.signal)
      .then(result => {
        if (!mounted) return;
        window.clearTimeout(sessionTimeout);
        setUser(result);
        setAuthChecking(false);
        if (bootFinishedRef.current) {
          triggerWorkspaceLanding();
        }
      })
      .catch(() => {
        if (!mounted) return;
        window.clearTimeout(sessionTimeout);
        if (!timedOut) {
          clearAccessToken();
        }
        resetSessionWorkspace();
      });

    return () => {
      mounted = false;
      window.clearTimeout(sessionTimeout);
      controller.abort();
    };
  }, [resetSessionWorkspace, triggerWorkspaceLanding]);

  /*
   * Keep the initial boot loading overlay visible until the resolved next screen
   * (Authentication or Dashboard) is genuinely mounted, styled, and painted —
   * with a bounded fallback timeout so startup can never hang or loop.
   */
  useEffect(() => {
    if (bootFinishedRef.current) {
      return;
    }

    if (authChecking) {
      updateBootSplashStatus(
        tx('Restoring your session…', 'Inarejesha kipindi chako…'),
      );
      return;
    }

    const targetScreen: BootTargetScreen = user ? 'dashboard' : 'auth';
    updateBootSplashStatus(
      user
        ? tx('Loading workspace…', 'Inapakia nafasi ya kazi…')
        : tx('Preparing sign-in…', 'Inaandaa ukurasa wa kuingia…'),
    );

    const controller = new AbortController();
    let cancelled = false;

    void waitForBootReadiness({
      targetScreen,
      maxWaitMs: 5000,
      signal: controller.signal,
    }).then((result) => {
      if (cancelled || controller.signal.aborted) {
        return;
      }
      if (!result.ready && result.reason === 'timeout') {
        console.warn(
          '[VIMAS boot] Stylesheet readiness timeout reached; revealing screen via fallback.',
          result.missing,
        );
      }
      bootFinishedRef.current = true;
      dismissBootSplash(result.ready ? 'ready' : 'timeout');
      if (user) {
        triggerWorkspaceLanding();
      }
    });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [authChecking, triggerWorkspaceLanding, tx, user]);

  /*
   * Return to the isolated login screen immediately if an active token expires or is revoked.
   */
  useEffect(() => {
    const onUnauthorized = () => {
      resetSessionWorkspace();
      notify('Your session expired. Please sign in again.', 'info');
    };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => {
      window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    };
  }, [resetSessionWorkspace]);

  useEffect(() => {
    if (!user) return;
    void api.recordScreenActivity(page).catch(error => {
      console.error('Could not record security screen activity.', error);
    });
  }, [page, user?.id]);

  // Navigation guarded by UnsavedChangesProvider so edited drafts are never silently lost.
  const navigate = useCallback(
    (target: PageKey) => {
      if (target === page) {
        setMobileOpen(false);
        return;
      }

      const proceed = async () => {
        const canLeave = await confirmDiscardIfDirty('switch screens');
        if (!canLeave) return;

        if (target === 'analysis') {
          setAnalysisVisited(true);
        }

        if (target === 'live') {
          setLiveVisited(true);
        }

        setPage(target);
        setMobileOpen(false);
      };

      void proceed();
    },
    [confirmDiscardIfDirty, page],
  );

  const handleOpenAnalysisWall = useCallback(
    (handoff: AnalysisWallHandoff) => {
      setPendingWallHandoff(handoff);
      setAnalysisVisited(true);
      navigate('analysis');
    },
    [navigate],
  );

  // Global desktop keyboard shortcuts (Ctrl+K, Shift+?, Alt+1..6, /, Ctrl+S, F on multi-view)
  useEffect(() => {
    if (!user) return;

    const handleGlobalKeyDown = (event: KeyboardEvent) => {
      // Esc exits Full-Screen Wall Mode cleanly when no dialog/spotlight/drawer is open
      if (
        event.key === 'Escape' &&
        wallFullscreen &&
        !commandPaletteOpen &&
        !helpOpen &&
        (typeof document === 'undefined' || !document.querySelector('[role="dialog"]'))
      ) {
        event.preventDefault();
        setWallFullscreen(false);
        return;
      }

      const resolved = resolveGlobalShortcut(event, { isMultiViewActive });
      if (!resolved) return;

      if (resolved.action === 'toggle-wall-fullscreen') {
        event.preventDefault();
        toggleWallFullscreen();
        return;
      }

      if (resolved.action === 'command-palette') {
        event.preventDefault();
        setHelpOpen(false);
        setCommandPaletteOpen((open) => !open);
        return;
      }

      if (resolved.action === 'help') {
        event.preventDefault();
        setCommandPaletteOpen(false);
        setHelpOpen((open) => {
          if (!open) {
            setHelpTab('guide');
            setHelpTopicId(null);
          }
          return !open;
        });
        return;
      }

      if (resolved.action === 'focus-search') {
        if (focusActiveSearchInput()) {
          event.preventDefault();
        }
        return;
      }

      if (resolved.action === 'save') {
        event.preventDefault();
        dispatchShortcutSave();
        return;
      }

      if (resolved.action === 'navigate') {
        event.preventDefault();
        navigate(resolved.page);
      }
    };

    window.addEventListener('keydown', handleGlobalKeyDown);
    return () => window.removeEventListener('keydown', handleGlobalKeyDown);
  }, [commandPaletteOpen, helpOpen, isMultiViewActive, navigate, toggleWallFullscreen, user, wallFullscreen]);

  const toggleSidebar = () => {
    setSidebarCollapsed(current => !current);
  };

  const openMobileNavigation = () => {
    setMobileOpen(true);
  };

  const closeMobileNavigation = () => {
    setMobileOpen(false);
  };

  // -------------------------------------------------------------------------
  // ISOLATED FULL-SCREEN SESSION CHECK (while validating saved token)
  // -------------------------------------------------------------------------
  if (authChecking) {
    return (
      <>
        <NotificationViewport />
        <div className="auth-fullscreen auth-session-splash" role="main" aria-busy="true">
          <div className="panel auth-splash-card">
            <div className="brand-mark auth-brand-mark">
              <Aperture size={24} strokeWidth={2.2} />
            </div>
            <strong>VIMAS</strong>
            <LoadingIndicator size="medium" label="Restoring your session" />
          </div>
        </div>
      </>
    );
  }

  // -------------------------------------------------------------------------
  // ISOLATED FULL-SCREEN LOGIN & REGISTER SCREEN (no topbar, no sidebar)
  // -------------------------------------------------------------------------
  if (!user) {
    return (
      <>
        <NotificationViewport />
        <Auth
          user={null}
          onUser={handleUserChange}
          apiOnline={apiOnline}
          committedThemeId={committedThemeId}
          previewThemeId={previewThemeId}
          onPreviewTheme={handlePreviewTheme}
          onSelectTheme={handleSelectTheme}
        />
        <HelpDrawer
          open={helpOpen}
          onClose={() => setHelpOpen(false)}
          currentPage="auth"
          initialTab={helpTab}
          initialTopicId={helpTopicId}
        />
      </>
    );
  }

  // -------------------------------------------------------------------------
  // AUTHENTICATED WORKSPACE SHELL
  // -------------------------------------------------------------------------
  return (
    <UiModeContext.Provider value={{ advancedMode, setAdvancedMode }}>
      <div
        className={`app-shell ${
          sidebarCollapsed ? 'sidebar-collapsed' : ''
        } ${landingActive ? 'is-landing' : ''} ${
          wallFullscreen && isMultiViewActive ? 'is-wall-fullscreen' : ''
        }`}
      >
        <NotificationViewport />
        <button
          type="button"
          className={`mobile-scrim ${
            mobileOpen ? 'visible' : ''
          }`}
          aria-label="Close navigation"
          onClick={closeMobileNavigation}
        />

        <div
          className={`sidebar-wrap ${
            mobileOpen ? 'mobile-open' : ''
          }`}
        >
          <Sidebar
            page={page}
            onNavigate={navigate}
            collapsed={sidebarCollapsed}
            userRole={user.role}
          />
        </div>

        <SecondaryTopbarSlotContext.Provider value={secondarySlot}>
          <main className="main-shell">
            <div className="chrome-top-stack">
              <Header
                page={page}
                onNavigate={navigate}
                apiOnline={apiOnline}
                committedThemeId={committedThemeId}
                previewThemeId={previewThemeId}
                onPreviewTheme={handlePreviewTheme}
                onSelectTheme={handleSelectTheme}
                user={user}
                sidebarCollapsed={sidebarCollapsed}
                onToggleSidebar={toggleSidebar}
                onOpenMobileNavigation={openMobileNavigation}
                onOpenCommandPalette={() => {
                  setHelpOpen(false);
                  setCommandPaletteOpen(true);
                }}
                onOpenHelp={() => openHelp('guide')}
                onSignOut={() => void handleSignOut()}
              />
              <div
                ref={setSecondarySlot}
                className="secondary-topbar-dock"
              />
            </div>

            <div className="page-host">
              <div key={page} className="page-view-stage">
              {page === 'overview' && (
                <Overview
                  onNavigate={navigate}
                  userName={user.name || user.username}
                  userRole={user.role}
                  isLanding={landingActive}
                />
              )}

              {page === 'wall' && (
                <CameraWall
                  user={user}
                  onNavigate={navigate}
                  wallFullscreen={wallFullscreen && page === 'wall'}
                  onToggleWallFullscreen={toggleWallFullscreen}
                />
              )}

              {page === 'analytics' && (
                <ZoneAnalytics user={user} onNavigate={navigate} />
              )}

              {page === 'tracks' && (
                <ObjectTracks
                  user={user}
                  onNavigate={navigate}
                  onOpenSearchWithFilters={(handoff) => {
                    setPendingSearchFilters(handoff);
                    navigate('search');
                  }}
                />
              )}

              {page === 'vehicles' && (
                <VehicleSightings
                  user={user}
                  onNavigate={navigate}
                  onOpenAnalysisWall={handleOpenAnalysisWall}
                />
              )}

              {page === 'search' && (
                <EventSearch
                  user={user}
                  onNavigate={navigate}
                  initialFilters={pendingSearchFilters}
                  onConsumedInitialFilters={() => setPendingSearchFilters(null)}
                  onOpenAnalysisWall={handleOpenAnalysisWall}
                />
              )}

              {page === 'reports' && (
                <ReportsAnalytics
                  user={user}
                  onNavigate={navigate}
                  onOpenSearchWithFilters={(handoff) => {
                    setPendingSearchFilters(handoff);
                    navigate('search');
                  }}
                />
              )}

              {page === 'health' && (
                <CameraHealth user={user} onNavigate={navigate} />
              )}

              {page === 'cases' && (
                <Cases
                  user={user}
                  onNavigate={navigate}
                  onOpenSearchWithFilters={(handoff) => {
                    setPendingSearchFilters(handoff);
                    navigate('search');
                  }}
                />
              )}

              {page === 'events' && (
                <Events canReview={user.role !== 'viewer'} onNavigate={navigate} />
              )}

              {page === 'cameras' && user.role === 'admin' && (
                <CameraManager
                  onOpenBulkImport={() => {
                    setPendingSitesTab('bulk-import');
                    navigate('sites');
                  }}
                />
              )}

              {page === 'sites' && (
                <SitesCameras
                  canManage={user.role !== 'viewer'}
                  userId={String(user.id ?? 'anonymous')}
                  initialTab={pendingSitesTab}
                  onConsumedInitialTab={() => setPendingSitesTab(null)}
                  onNavigate={navigate}
                />
              )}

              {page === 'resources' && (
                <Resources />
              )}

              {page === 'settings' && user.role === 'admin' && (
                <Settings />
              )}

              {page === 'users' && user.role === 'admin' && (
                <SecurityUsers currentUser={user} />
              )}

              {page === 'security-logs' && user.role === 'admin' && (
                <SecurityLogs />
              )}

              {page === 'auth' && (
                <Auth
                  user={user}
                  onUser={handleUserChange}
                  apiOnline={apiOnline}
                  committedThemeId={committedThemeId}
                  previewThemeId={previewThemeId}
                  onPreviewTheme={handlePreviewTheme}
                  onSelectTheme={handleSelectTheme}
                  onSignOut={() => void handleSignOut()}
                  fontScale={fontScale}
                  onFontScaleChange={setFontScale}
                  highContrast={highContrast}
                  onHighContrastChange={setHighContrast}
                  soundEnabled={soundEnabled}
                  onSoundEnabledChange={setSoundEnabled}
                />
              )}
              </div>

              {/* Persistent pages stay mounted outside the keyed transition stage
                  so WebSockets and analysis job pollers are never destroyed on navigation. */}
              {liveVisited && (
                <PageActiveContext.Provider value={page === 'live'}>
                  <div
                    className="persistent-page"
                    hidden={page !== 'live'}
                    aria-hidden={page !== 'live'}
                  >
                    <LiveMonitor user={user} onNavigate={navigate} />
                  </div>
                </PageActiveContext.Provider>
              )}

              {analysisVisited && (
                <PageActiveContext.Provider value={page === 'analysis'}>
                  <div
                    className="persistent-page"
                    hidden={page !== 'analysis'}
                    aria-hidden={page !== 'analysis'}
                  >
                    <VideoAnalysis
                      user={user}
                      pendingWallHandoff={pendingWallHandoff}
                      onConsumedWallHandoff={() => setPendingWallHandoff(null)}
                      wallFullscreen={wallFullscreen && page === 'analysis' && analysisActiveTab === 'wall'}
                      onToggleWallFullscreen={toggleWallFullscreen}
                      onActiveTabChange={setAnalysisActiveTab}
                    />
                  </div>
                </PageActiveContext.Provider>
              )}
            </div>
          </main>
        </SecondaryTopbarSlotContext.Provider>

        <CommandPalette
          open={commandPaletteOpen}
          onClose={() => setCommandPaletteOpen(false)}
          currentPage={page}
          userRole={user.role}
          onNavigate={navigate}
          soundEnabled={soundEnabled}
          onToggleSound={() => setSoundEnabled(!soundEnabled)}
          fontScale={fontScale}
          onCycleFontScale={cycleFontScale}
          highContrast={highContrast}
          onToggleHighContrast={() => setHighContrast(!highContrast)}
          onOpenHelp={(tab) => openHelp(tab)}
          onSignOut={() => void handleSignOut()}
        />

        <HelpDrawer
          open={helpOpen}
          onClose={() => setHelpOpen(false)}
          currentPage={page}
          initialTab={helpTab}
          initialTopicId={helpTopicId}
        />
      </div>
    </UiModeContext.Provider>
  );
}

export default function App() {
  return (
    <I18nProvider>
      <ConfirmProvider>
        <UnsavedChangesProvider>
          <AppWorkspace />
        </UnsavedChangesProvider>
      </ConfirmProvider>
    </I18nProvider>
  );
}
