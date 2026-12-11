
import {
  useEffect,
  useId,
  type ReactNode,
} from 'react';

import {
  Eye,
  EyeOff,
  Activity,
  Aperture,
  Bell,
  Camera,
  ChevronDown,
  CircleHelp,
  ClipboardList,
  LayoutDashboard,
  Menu,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Radio,
  Settings as SettingsIcon,
  ScrollText,
  Sun,
  UserRound,
  Users,
  Video,
  X,
} from 'lucide-react';
import {
  useState,
  type InputHTMLAttributes,
} from 'react';
import { createPortal } from 'react-dom';
import { notify, type NotificationKind } from './notifications';

// --------------------------------------------------
// Shared application types
// --------------------------------------------------

export type PageKey =
  | 'overview'
  | 'live'
  | 'analysis'
  | 'events'
  | 'cameras'
  | 'resources'
  | 'settings'
  | 'users'
  | 'security-logs'
  | 'auth';

export type Theme = 'light' | 'dark';

// --------------------------------------------------
// Navigation configuration
// --------------------------------------------------

const navigation: {
  title: string;
  items: {
    id: PageKey;
    label: string;
    icon: typeof LayoutDashboard;
    adminOnly?: boolean;
  }[];
}[] = [
  {
    title: 'WORKSPACE',
    items: [
      {
        id: 'overview',
        label: 'Overview',
        icon: LayoutDashboard,
      },
      {
        id: 'live',
        label: 'Live monitor',
        icon: Radio,
      },
      {
        id: 'analysis',
        label: 'Video analysis',
        icon: Video,
      },
      {
        id: 'events',
        label: 'Events',
        icon: Bell,
      },
    ],
  },
  {
    title: 'CONFIGURATION',
    items: [
      {
        id: 'cameras',
        label: 'Camera manager',
        icon: Camera,
      },
      {
        id: 'resources',
        label: 'Rules & zones',
        icon: ClipboardList,
      },
      {
        id: 'settings',
        label: 'Settings',
        icon: SettingsIcon,
      },
    ],
  },
  {
    title: 'SECURITY',
    items: [
      {
        id: 'users',
        label: 'User management',
        icon: Users,
        adminOnly: true,
      },
      {
        id: 'security-logs',
        label: 'Security & system logs',
        icon: ScrollText,
        adminOnly: true,
      },
    ],
  },
];

// --------------------------------------------------
// Sidebar
// --------------------------------------------------

interface SidebarProps {
  page: PageKey;
  onNavigate: (page: PageKey) => void;
  collapsed: boolean;
  userRole?: string;
}

export function Sidebar({
  page,
  onNavigate,
  collapsed,
  userRole,
}: SidebarProps) {
  return (
    <aside
      className={`sidebar ${
        collapsed ? 'sidebar-inner-collapsed' : ''
      }`}
    >
      {/* Brand */}
      <div className="brand">
        <div className="brand-mark">
          <Aperture size={21} strokeWidth={2.2} />
        </div>

        <div className="brand-copy">
          <strong>VIMAS</strong>
          <span>VIDEO INTELLIGENCE</span>
        </div>
      </div>

      {/* Workspace identity */}
      <div
        className="workspace-switch"
        title="Local workspace"
      >
        <div className="workspace-avatar">
          V
        </div>

        <div className="workspace-copy">
          <b>Local workspace</b>
          <span>On this device</span>
        </div>

        <ChevronDown
          className="workspace-chevron"
          size={15}
        />
      </div>

      {/* Navigation */}
      <nav
        className="side-nav"
        aria-label="Main navigation"
      >
        {navigation.map((group) => {
          const items = group.items.filter(
            item => !item.adminOnly || userRole === 'admin',
          );
          if (items.length === 0) return null;

          return (
          <div
            className="nav-group"
            key={group.title}
          >
            <div className="nav-label">
              {group.title}
            </div>

            {items.map((item) => {
              const Icon = item.icon;
              const active = page === item.id;

              return (
                <button
                  key={item.id}
                  type="button"
                  className={`nav-item ${
                    active ? 'active' : ''
                  }`}
                  onClick={() => onNavigate(item.id)}
                  title={collapsed ? item.label : undefined}
                  aria-label={item.label}
                  aria-current={
                    active ? 'page' : undefined
                  }
                >
                  <Icon
                    size={18}
                    strokeWidth={active ? 2.2 : 1.8}
                  />

                  <span className="nav-item-label">
                    {item.label}
                  </span>

                  {active && (
                    <span className="nav-active-indicator" />
                  )}
                </button>
              );
            })}
          </div>
          );
        })}
      </nav>

      {/* Sidebar footer: no user avatar or theme switch here */}
      <div className="sidebar-bottom">
        <div className="sidebar-footnote">
          <span className="sidebar-footnote-dot" />
          <span>LOCAL-FIRST MONITORING</span>
        </div>
      </div>
    </aside>
  );
}

// --------------------------------------------------
// Top navigation bar
// --------------------------------------------------

interface HeaderProps {
  page: PageKey;
  onNavigate: (page: PageKey) => void;

  apiOnline: boolean | null;

  theme: Theme;
  onTheme: () => void;

  user: {
    name?: string;
    username?: string;
    email?: string;
  } | null;

  sidebarCollapsed: boolean;
  onToggleSidebar: () => void;
  onOpenMobileNavigation: () => void;
}

export function Header({
  page,
  onNavigate,
  apiOnline,
  theme,
  onTheme,
  user,
  sidebarCollapsed,
  onToggleSidebar,
  onOpenMobileNavigation,
}: HeaderProps) {
  const labels: Record<PageKey, string> = {
    overview: 'Overview',
    live: 'Live monitor',
    analysis: 'Video analysis',
    events: 'Events',
    cameras: 'Camera manager',
    resources: 'Rules & zones',
    settings: 'Settings',
    users: 'User management',
    'security-logs': 'Security & system logs',
    auth: 'Account & setup',
  };

  const accountName =
    user?.name ||
    user?.username ||
    user?.email ||
    'Sign in';

  const avatarInitial =
    accountName.trim().charAt(0).toUpperCase() || 'U';

  return (
    <header className="topbar">
      {/* Left side */}
      <div className="topbar-left">
        {/* Desktop sidebar toggle */}
        <button
          type="button"
          className="icon-button sidebar-toggle"
          onClick={onToggleSidebar}
          aria-label={
            sidebarCollapsed
              ? 'Expand sidebar'
              : 'Collapse sidebar'
          }
          title={
            sidebarCollapsed
              ? 'Expand sidebar'
              : 'Collapse sidebar'
          }
        >
          {sidebarCollapsed ? (
            <PanelLeftOpen size={19} />
          ) : (
            <PanelLeftClose size={19} />
          )}
        </button>

        {/* Mobile navigation toggle */}
        <button
          type="button"
          className="icon-button mobile-menu"
          onClick={onOpenMobileNavigation}
          aria-label="Open navigation"
        >
          <Menu size={20} />
        </button>

        {/* Breadcrumbs */}
        <div className="breadcrumbs">
          <span>VIMAS</span>
          <span className="crumb-slash">/</span>
          <b>{labels[page]}</b>
        </div>
      </div>

      {/* Right side */}
      <div className="topbar-right">
        {/* Backend connection */}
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
          <span className="connection-dot" />

          <span>
            {apiOnline === true
              ? 'API connected'
              : apiOnline === false
                ? 'API unavailable'
                : 'Checking API'}
          </span>
        </div>

        {/* Theme control */}
        <button
          type="button"
          className="icon-button theme-toggle"
          onClick={onTheme}
          aria-label={
            theme === 'light'
              ? 'Switch to dark mode'
              : 'Switch to light mode'
          }
          title={
            theme === 'light'
              ? 'Switch to dark mode'
              : 'Switch to light mode'
          }
        >
          {theme === 'light' ? (
            <Moon size={18} />
          ) : (
            <Sun size={18} />
          )}
        </button>

        {/* Help / account navigation */}
        <button
          type="button"
          className="icon-button help-button"
          onClick={() => onNavigate('auth')}
          aria-label="Account and setup"
          title="Account and setup"
        >
          <CircleHelp size={18} />
        </button>

        {/* User avatar and account access */}
        <button
          type="button"
          className={`account-trigger ${
            page === 'auth' ? 'account-trigger-active' : ''
          }`}
          onClick={() => onNavigate('auth')}
          title="Open account"
          aria-label={`Open account: ${accountName}`}
        >
          <span className="account-avatar">
            {user ? (
              avatarInitial
            ) : (
              <UserRound size={15} />
            )}
          </span>

          <span className="account-trigger-copy">
            <b>{user ? accountName : 'Account'}</b>
            <small>
              {user ? 'Signed in' : 'Sign in'}
            </small>
          </span>

          <ChevronDown
            className="account-chevron"
            size={15}
          />
        </button>
      </div>
    </header>
  );
}

// --------------------------------------------------
// Reusable page title
// --------------------------------------------------

export function PageTitle({
  eyebrow,
  title,
  subtitle,
  actions,
}: {
  eyebrow?: string;
  title: string;
  subtitle?: string;
  actions?: ReactNode;
}) {
  return (
    <div className="page-title-row">
      <div className="page-heading-copy">
        {eyebrow && (
          <div className="eyebrow">
            {eyebrow}
          </div>
        )}

        <h1>{title}</h1>

        {subtitle && (
          <p>{subtitle}</p>
        )}
      </div>

      {actions && (
        <div className="page-actions">
          {actions}
        </div>
      )}
    </div>
  );
}

// --------------------------------------------------
// Status badge
// --------------------------------------------------

export function StatusBadge({
  children,
  tone = 'neutral',
}: {
  children: ReactNode;
  tone?: 'neutral' | 'good' | 'warn' | 'bad' | 'blue';
}) {
  return (
    <span className={`status-badge tone-${tone}`}>
      <span className="badge-dot" />
      {children}
    </span>
  );
}

// --------------------------------------------------
// Empty states
// --------------------------------------------------

export function EmptyState({
  icon: Icon = Activity,
  title,
  description,
  action,
}: {
  icon?: typeof Activity;
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty-state">
      <div className="empty-icon">
        <Icon size={22} />
      </div>

      <h3>{title}</h3>

      <p>{description}</p>

      {action && (
        <div className="empty-action">
          {action}
        </div>
      )}
    </div>
  );
}

// --------------------------------------------------
// Notifications
// --------------------------------------------------

export function Notice({
  children,
  kind = 'info',
}: {
  children: ReactNode;
  kind?: NotificationKind;
}) {
  const message = Array.isArray(children)
    ? children.map(child => typeof child === 'string' || typeof child === 'number' ? child : '').join('')
    : typeof children === 'string' || typeof children === 'number'
      ? String(children)
      : '';

  useEffect(() => {
    notify(message, kind);
  }, [kind, message]);

  return null;
}

export function PasswordInput({
  className,
  ...props
}: Omit<InputHTMLAttributes<HTMLInputElement>, 'type'>) {
  const [visible, setVisible] = useState(false);

  return (
    <span className="password-input-shell">
      <input
        {...props}
        className={className}
        type={visible ? 'text' : 'password'}
      />
      <button
        type="button"
        className="password-visibility-toggle"
        aria-label={visible ? 'Hide password' : 'Show password'}
        aria-pressed={visible}
        onClick={() => setVisible(current => !current)}
      >
        {visible ? <EyeOff size={17} /> : <Eye size={17} />}
      </button>
    </span>
  );
}

// --------------------------------------------------
// Reusable animated loading indicator
// --------------------------------------------------

export function LoadingIndicator({
  label = 'Loading',
  size = 'medium',
}: {
  label?: string;
  size?: 'small' | 'medium' | 'large';
}) {
  return (
    <div
      className={`loading-indicator loading-${size}`}
      role="status"
      aria-live="polite"
    >
      <span className="loading-orbit">
        <span className="loading-orbit-inner" />
      </span>

      <span className="loading-label">
        {label}
      </span>
    </div>
  );
}

// --------------------------------------------------
// Reusable glass modal
// --------------------------------------------------

interface ModalProps {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: string;
  children: ReactNode;
  footer?: ReactNode;
  size?: 'small' | 'medium' | 'large';
}

export function Modal({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  size = 'medium',
}: ModalProps) {
  const headingId = useId();
  const descriptionId = useId();

  // Lock background scrolling and support Escape.
  useEffect(() => {
    if (!open) {
      return;
    }

    const previousOverflow = document.body.style.overflow;

    document.body.style.overflow = 'hidden';

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose();
      }
    };

    window.addEventListener('keydown', handleKeyDown);

    return () => {
      document.body.style.overflow = previousOverflow;

      window.removeEventListener(
        'keydown',
        handleKeyDown
      );
    };
  }, [open, onClose]);

  if (!open) {
    return null;
  }

  return createPortal(
    <div
      className="modal-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) {
          onClose();
        }
      }}
    >
      <section
        className={`modal-shell modal-${size}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby={headingId}
        aria-describedby={
          description ? descriptionId : undefined
        }
        onMouseDown={(event) => event.stopPropagation()}
      >
        {/* Modal heading */}
        <div className="modal-header">
          <div className="modal-heading-copy">
            <h2 id={headingId}>
              {title}
            </h2>

            {description && (
              <p id={descriptionId}>
                {description}
              </p>
            )}
          </div>

          <button
            type="button"
            className="icon-button modal-close"
            onClick={onClose}
            aria-label="Close modal"
            title="Close"
          >
            <X size={19} />
          </button>
        </div>

        {/* Modal content */}
        <div className="modal-body">
          {children}
        </div>

        {/* Optional footer */}
        {footer && (
          <div className="modal-footer">
            {footer}
          </div>
        )}
      </section>
    </div>,
    document.body,
  );
}
