import { useCallback, useEffect, useState } from 'react';

import {
  api,
  getAccessToken,
  type User,
} from './services/api';

import {
  Header,
  Sidebar,
  type PageKey,
  type Theme,
} from './components/ui';

import Overview from './views/Overview';
import LiveMonitor from './views/LiveMonitor';
import VideoAnalysis from './views/VideoAnalysis';
import Events from './views/Events';
import CameraManager from './views/CameraManager';
import Resources from './views/Resources';
import Settings from './views/Settings';
import SecurityUsers from './views/SecurityUsers';
import SecurityLogs from './views/SecurityLogs';
import Auth from './views/Auth';
import { NotificationViewport } from './components/notifications';

const THEME_KEY = 'vimas_theme';

function initialTheme(): Theme {
  try {
    return localStorage.getItem(THEME_KEY) === 'dark'
      ? 'dark'
      : 'light';
  } catch {
    return 'light';
  }
}

export default function App() {
  const [page, setPage] = useState<PageKey>('overview');
  const [theme, setTheme] = useState<Theme>(initialTheme);

  const [user, setUser] = useState<User | null>(null);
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
   *
   * Hiding a page does not unmount its React component, so navigation
   * does not destroy those component states or effects.
   */
  const [analysisVisited, setAnalysisVisited] = useState(false);
  const [liveVisited, setLiveVisited] = useState(false);

  const stableSetUser = useCallback(
    (value: User | null) => {
      setUser(value);
    },
    [],
  );

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.style.colorScheme = theme;

    try {
      localStorage.setItem(THEME_KEY, theme);
    } catch {
      // Theme persistence is optional; the current session still works.
    }
  }, [theme]);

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
   * Restore the signed-in user from the existing access token.
   */
  useEffect(() => {
    if (!getAccessToken()) {
      setUser(null);
      return;
    }

    let mounted = true;

    api.me()
      .then(result => {
        if (mounted) {
          stableSetUser(result);
        }
      })
      .catch(() => {
        if (mounted) {
          stableSetUser(null);
        }
      });

    return () => {
      mounted = false;
    };
  }, [stableSetUser]);

  useEffect(() => {
    if (!user) return;
    void api.recordScreenActivity(page).catch(error => {
      console.error('Could not record security screen activity.', error);
    });
  }, [page, user?.id]);

  const navigate = (target: PageKey) => {
    if (target === 'analysis') {
      setAnalysisVisited(true);
    }

    if (target === 'live') {
      setLiveVisited(true);
    }

    setPage(target);
    setMobileOpen(false);
  };

  const toggleTheme = () => {
    setTheme(current =>
      current === 'light' ? 'dark' : 'light',
    );
  };

  const toggleSidebar = () => {
    setSidebarCollapsed(current => !current);
  };

  const openMobileNavigation = () => {
    setMobileOpen(true);
  };

  const closeMobileNavigation = () => {
    setMobileOpen(false);
  };

  return (
    <div
      className={`app-shell ${
        sidebarCollapsed ? 'sidebar-collapsed' : ''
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
          userRole={user?.role}
        />
      </div>

      <main className="main-shell">
        <Header
          page={page}
          onNavigate={navigate}
          apiOnline={apiOnline}
          theme={theme}
          onTheme={toggleTheme}
          user={user}
          sidebarCollapsed={sidebarCollapsed}
          onToggleSidebar={toggleSidebar}
          onOpenMobileNavigation={openMobileNavigation}
        />

        <div className="page-host">
          {page === 'overview' && (
            <Overview onNavigate={navigate} />
          )}

          {/*
            Keep Live Monitor mounted after its first visit.
            Its WebSocket does not get destroyed by navigation.
          */}
          {liveVisited && (
            <div
              className="persistent-page"
              hidden={page !== 'live'}
              aria-hidden={page !== 'live'}
            >
              <LiveMonitor />
            </div>
          )}

          {/*
            Keep Video Analysis mounted after its first visit.
            Its polling continues while other screens are open.
          */}
          {analysisVisited && (
            <div
              className="persistent-page"
              hidden={page !== 'analysis'}
              aria-hidden={page !== 'analysis'}
            >
              <VideoAnalysis />
            </div>
          )}

          {page === 'events' && (
            <Events />
          )}

          {page === 'cameras' && (
            <CameraManager />
          )}

          {page === 'resources' && (
            <Resources />
          )}

          {page === 'settings' && (
            <Settings />
          )}

          {page === 'users' && user?.role === 'admin' && (
            <SecurityUsers currentUser={user} />
          )}

          {page === 'security-logs' && user?.role === 'admin' && (
            <SecurityLogs />
          )}

          {page === 'auth' && (
            <Auth
              user={user}
              onUser={stableSetUser}
            />
          )}
        </div>

        <footer className="app-footer">
          <span>
            VIMAS
            <span className="footer-dot">·</span>
            Local video intelligence
          </span>

          <span className="footer-api">
            <i
              className={`connection-dot ${
                apiOnline === true
                  ? 'good'
                  : apiOnline === false
                    ? 'bad'
                    : ''
              }`}
            />

            {apiOnline === true
              ? 'Backend reachable'
              : apiOnline === false
                ? 'Backend unavailable'
                : 'Checking backend'}
          </span>
        </footer>
      </main>
    </div>
  );
}