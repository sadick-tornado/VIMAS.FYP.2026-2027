
import {
  createContext,
  useContext,
  useEffect,
  useId,
  useState,
  type InputHTMLAttributes,
  type ReactNode,
} from 'react';

import {
  AlertTriangle,
  CheckCircle2,
  CircleDot,
  Eye,
  EyeOff,
  Activity,
  Aperture,
  BarChart3,
  Bell,
  Briefcase,
  Building2,
  Camera,
  Car,
  ChevronDown,
  ChevronRight,
  ClipboardList,
  HeartPulse,
  HelpCircle,
  Info,
  LayoutDashboard,
  LayoutGrid,
  LoaderCircle,
  LogOut,
  Menu,
  OctagonAlert,
  PanelLeftClose,
  PanelLeftOpen,
  Pentagon,
  Route,
  Search,
  Settings as SettingsIcon,
  ScrollText,
  SlidersHorizontal,
  UserRound,
  Users,
  Video,
  Wifi,
  WifiOff,
  X,
} from 'lucide-react';
import { createPortal } from 'react-dom';
import { notify, type NotificationKind } from './notifications';
import { ThemePicker } from './ThemePicker';
import { LanguageSwitcher } from './LanguageSwitcher';
import { useUiMode } from './Disclosure';
import { DEFAULT_LIGHT_THEME_ID } from '../services/themes';

export const SecondaryTopbarSlotContext = createContext<HTMLDivElement | null>(null);
export const PageActiveContext = createContext<boolean>(true);

// --------------------------------------------------
// Shared application types
// --------------------------------------------------

export type PageKey =
  | 'overview'
  | 'wall'
  | 'analytics'
  | 'tracks'
  | 'vehicles'
  | 'search'
  | 'reports'
  | 'health'
  | 'cases'
  | 'live'
  | 'analysis'
  | 'events'
  | 'cameras'
  | 'sites'
  | 'resources'
  | 'settings'
  | 'users'
  | 'security-logs'
  | 'auth';

export type Theme = 'light' | 'dark';

// --------------------------------------------------
// Navigation configuration (6 Core + Collapsible Setup & Diagnostics/Admin)
// --------------------------------------------------

interface NavItemDef {
  id: PageKey;
  label: string;
  icon: typeof LayoutDashboard;
  adminOnly?: boolean;
  matches?: PageKey[];
}

interface NavGroupDef {
  id: string;
  title: string;
  collapsible?: boolean;
  defaultOpen?: boolean;
  items: NavItemDef[];
}

const navigation: NavGroupDef[] = [
  {
    id: 'workspace',
    title: 'WORKSPACE',
    collapsible: false,
    defaultOpen: true,
    items: [
      { id: 'overview', label: 'Overview', icon: LayoutDashboard },
      { id: 'wall', label: 'Live monitoring', icon: LayoutGrid, matches: ['wall', 'live'] },
      { id: 'analysis', label: 'Video analysis', icon: Video },
      { id: 'events', label: 'Events', icon: Bell, matches: ['events', 'search'] },
      { id: 'vehicles', label: 'Vehicles & ANPR', icon: Car },
      { id: 'cases', label: 'Cases', icon: Briefcase },
      { id: 'reports', label: 'Reports', icon: BarChart3 },
    ],
  },
  {
    id: 'setup',
    title: 'SETUP & ZONES',
    collapsible: true,
    defaultOpen: false,
    items: [
      { id: 'sites', label: 'Sites & cameras', icon: Building2 },
      { id: 'analytics', label: 'Zone analytics', icon: Pentagon },
      { id: 'resources', label: 'Rules & models', icon: ClipboardList },
    ],
  },
  {
    id: 'diagnostics',
    title: 'DIAGNOSTICS & ADMIN',
    collapsible: true,
    defaultOpen: false,
    items: [
      { id: 'health', label: 'Camera health', icon: HeartPulse },
      { id: 'tracks', label: 'Object & tracks', icon: Route },
      { id: 'cameras', label: 'Legacy cameras', icon: Camera, adminOnly: true },
      { id: 'settings', label: 'Settings', icon: SettingsIcon, adminOnly: true },
      { id: 'users', label: 'Users', icon: Users, adminOnly: true },
      { id: 'security-logs', label: 'Security logs', icon: ScrollText, adminOnly: true },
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
  const { advancedMode, setAdvancedMode } = useUiMode();
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>(() => ({
    setup: userRole !== 'viewer',
    diagnostics: false,
  }));

  const toggleGroup = (groupId: string) => {
    setOpenGroups((prev) => ({ ...prev, [groupId]: !prev[groupId] }));
  };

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

      {/* Navigation */}
      <nav
        className="side-nav"
        aria-label="Main navigation"
      >
        {navigation.map((group) => {
          const items = group.items.filter(
            (item) => !item.adminOnly || userRole === 'admin',
          );
          if (items.length === 0) return null;

          const hasActiveItem = items.some((item) =>
            item.matches ? item.matches.includes(page) : item.id === page,
          );
          const isOpen =
            collapsed ||
            !group.collapsible ||
            Boolean(openGroups[group.id]) ||
            hasActiveItem ||
            (group.id === 'diagnostics' && advancedMode);

          return (
            <div className="nav-group" key={group.id}>
              {group.collapsible ? (
                <button
                  type="button"
                  className="nav-group-toggle"
                  aria-expanded={isOpen}
                  onClick={() => toggleGroup(group.id)}
                >
                  <span className="nav-label">{group.title}</span>
                  {isOpen ? (
                    <ChevronDown size={13} className="nav-group-chevron" aria-hidden="true" />
                  ) : (
                    <ChevronRight size={13} className="nav-group-chevron" aria-hidden="true" />
                  )}
                </button>
              ) : (
                <div className="nav-label">{group.title}</div>
              )}

              {isOpen &&
                items.map((item) => {
                  const Icon = item.icon;
                  const active = item.matches
                    ? item.matches.includes(page)
                    : page === item.id;

                  return (
                    <button
                      key={item.id}
                      type="button"
                      className={`nav-item ${active ? 'active' : ''}`}
                      onClick={() => onNavigate(item.id)}
                      title={collapsed ? item.label : undefined}
                      aria-label={item.label}
                      aria-current={active ? 'page' : undefined}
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

      {/* Subtle Technical Details toggle (OFF by default for clean operator view) */}
      <div className="sidebar-bottom">
        <button
          type="button"
          className={`sidebar-mode-toggle ${advancedMode ? 'is-on' : ''}`}
          aria-pressed={advancedMode}
          onClick={() => setAdvancedMode(!advancedMode)}
          title={
            advancedMode
              ? 'Technical details visible — click to return to Simple View'
              : 'Simple View active — click to show technical details & diagnostics'
          }
        >
          <SlidersHorizontal size={14} aria-hidden="true" />
          <span className="sidebar-mode-label">
            {advancedMode ? 'Technical view: On' : 'Simple view'}
          </span>
        </button>
      </div>
    </aside>
  );
}

// --------------------------------------------------
// Top navigation bar (Primary Topbar with page metadata)
// --------------------------------------------------

export interface PageMetaInfo {
  eyebrow: string;
  title: string;
  subtitle: string;
}

export const PAGE_META: Record<PageKey, PageMetaInfo> = {
  overview: {
    eyebrow: 'WORKSPACE',
    title: 'Overview',
    subtitle: 'Monitoring status and recent activity at a glance.',
  },
  wall: {
    eyebrow: 'LIVE MONITORING',
    title: 'Multi-Camera Wall',
    subtitle: 'Monitor active camera streams with priority alerts.',
  },
  analytics: {
    eyebrow: 'SPATIAL ANALYTICS',
    title: 'Zone & Motion Analytics',
    subtitle: 'Draw zones and virtual lines on cameras to track occupancy, entry, exit, and crossings.',
  },
  tracks: {
    eyebrow: 'DIAGNOSTICS',
    title: 'Object & Track Explorer',
    subtitle: 'Inspect per-camera object tracks, movement paths, and detection counts.',
  },
  vehicles: {
    eyebrow: 'VEHICLE INTELLIGENCE · ANPR',
    title: 'Vehicle & Plate Sightings',
    subtitle: 'Track-level license plate recognition, vehicle attributes, watchlist alerts, and human verification.',
  },
  search: {
    eyebrow: 'EVENTS',
    title: 'Smart Event Search',
    subtitle: 'Search recorded events and video evidence using natural language or filters.',
  },
  reports: {
    eyebrow: 'ANALYTICS',
    title: 'Reports & Insights',
    subtitle: 'Activity trends, review summaries, and CSV report exports.',
  },
  health: {
    eyebrow: 'DIAGNOSTICS',
    title: 'Camera Health',
    subtitle: 'Monitor camera and recorder availability and view active outages.',
  },
  cases: {
    eyebrow: 'WORKFLOW',
    title: 'Incident Cases',
    subtitle: 'Assign, investigate, escalate, and resolve operator cases with linked evidence.',
  },
  live: {
    eyebrow: 'LIVE MONITORING',
    title: 'Single-Camera AI Monitor',
    subtitle: 'Real-time camera stream with live object and fire/smoke detection overlays.',
  },
  analysis: {
    eyebrow: 'RECORDED MEDIA',
    title: 'Video Analysis',
    subtitle: 'Upload videos, process them with AI models, and review detected events.',
  },
  events: {
    eyebrow: 'EVENTS',
    title: 'Events & Evidence',
    subtitle: 'Review AI-detected alerts, inspect snapshots and clips, and confirm or dismiss events.',
  },
  cameras: {
    eyebrow: 'ADMINISTRATION',
    title: 'Legacy Camera Manager',
    subtitle: 'Direct runtime camera sources and stream connection tests.',
  },
  sites: {
    eyebrow: 'SETUP',
    title: 'Sites & Cameras',
    subtitle: 'Organize monitored locations, areas, zones, cameras, and recorders.',
  },
  resources: {
    eyebrow: 'SETUP',
    title: 'Rules & AI Models',
    subtitle: 'Configure alert rules and manage active detection models.',
  },
  settings: {
    eyebrow: 'ADMINISTRATION',
    title: 'System Settings',
    subtitle: 'Adjust runtime system configuration parameters.',
  },
  users: {
    eyebrow: 'SECURITY',
    title: 'User Management',
    subtitle: 'Manage user accounts, roles, and access permissions.',
  },
  'security-logs': {
    eyebrow: 'SECURITY',
    title: 'Security & System Logs',
    subtitle: 'Review administrative audit activity and backend runtime logs.',
  },
  auth: {
    eyebrow: 'ACCOUNT',
    title: 'Account & Preferences',
    subtitle: 'Manage your active session and interface preferences.',
  },
};

interface HeaderProps {
  page: PageKey;
  onNavigate: (page: PageKey) => void;

  apiOnline: boolean | null;

  committedThemeId?: string;
  previewThemeId?: string | null;
  onPreviewTheme?: (themeId: string | null) => void;
  onSelectTheme?: (themeId: string) => void;

  user: {
    name?: string;
    username?: string;
    email?: string;
  } | null;

  sidebarCollapsed: boolean;
  onToggleSidebar: () => void;
  onOpenMobileNavigation: () => void;
  onOpenCommandPalette?: () => void;
  onOpenHelp?: () => void;
  onSignOut?: () => void;
}

export function Header({
  page,
  onNavigate,
  apiOnline,
  committedThemeId = DEFAULT_LIGHT_THEME_ID,
  previewThemeId = null,
  onPreviewTheme,
  onSelectTheme,
  user,
  sidebarCollapsed,
  onToggleSidebar,
  onOpenMobileNavigation,
  onOpenCommandPalette,
  onOpenHelp,
  onSignOut,
}: HeaderProps) {
  const meta = PAGE_META[page];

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

        {/* Primary Topbar Page Identity (Eyebrow + Title + Subtitle) */}
        <div className="topbar-page-identity">
          <div className="topbar-page-headline">
            <span className="topbar-page-eyebrow">{meta.eyebrow}</span>
            <span className="crumb-slash">/</span>
            <h1 className="topbar-page-title">{meta.title}</h1>
          </div>
          <p className="topbar-page-subtitle" title={meta.subtitle}>
            {meta.subtitle}
          </p>
        </div>
      </div>

      {/* Right side */}
      <div className="topbar-right">
        {/* Compact Quick Command Palette button (Ctrl+K) */}
        {onOpenCommandPalette && (
          <button
            type="button"
            className="topbar-cmd-trigger"
            onClick={onOpenCommandPalette}
            title="Open Quick Command Palette (Ctrl+K)"
            aria-label="Open Quick Command Palette"
          >
            <Search size={14} aria-hidden="true" />
            <span className="topbar-cmd-label">Commands</span>
            <kbd className="kbd-chip">Ctrl+K</kbd>
          </button>
        )}

        {/* Backend connection (color + icon for monochrome legibility) */}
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

        {/* High-visibility instant language switch (EN | SW) */}
        <LanguageSwitcher variant="pill" />

        {/* Dedicated In-App Help button (Help? Guides + Help! Troubleshooting) */}
        {onOpenHelp && (
          <button
            type="button"
            className="icon-button topbar-help-btn"
            onClick={onOpenHelp}
            aria-label="Open Help and Troubleshooting (Shift+?)"
            title="Help & Troubleshooting (Shift+?)"
          >
            <HelpCircle size={18} />
          </button>
        )}

        {/* Live-preview gradient theme studio (sole theme control) */}
        {onPreviewTheme && onSelectTheme && (
          <ThemePicker
            committedThemeId={committedThemeId}
            previewThemeId={previewThemeId}
            onPreviewTheme={onPreviewTheme}
            onSelectTheme={onSelectTheme}
          />
        )}

        {/* User avatar and account access */}
        <button
          type="button"
          className={`account-trigger ${
            page === 'auth' ? 'account-trigger-active' : ''
          }`}
          onClick={() => onNavigate('auth')}
          title="Open Account & Preferences"
          aria-label={`Open Account & Preferences: ${accountName}`}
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

        {user && onSignOut && (
          <>
            <span className="topbar-divider" aria-hidden="true" />
            <button
              type="button"
              className="icon-button icon-danger topbar-signout"
              onClick={onSignOut}
              aria-label="Sign out"
              title="Sign out"
            >
              <LogOut size={17} />
            </button>
          </>
        )}
      </div>
    </header>
  );
}

// --------------------------------------------------
// Reusable secondary top bar (Sub-navigation & floating actions)
// --------------------------------------------------

export interface SubTab<T extends string = string> {
  id: T;
  label: string;
  icon?: typeof LayoutDashboard;
  badge?: string | number;
}

export interface SecondaryHeaderProps<T extends string = string> {
  tabs: SubTab<T>[];
  activeTab: T;
  onTabChange: (tab: T) => void;
  actions?: ReactNode;
}

export function SecondaryHeader<T extends string = string>({
  tabs,
  activeTab,
  onTabChange,
  actions,
}: SecondaryHeaderProps<T>) {
  const dockSlot = useContext(SecondaryTopbarSlotContext);
  const pageActive = useContext(PageActiveContext);

  if (!pageActive) {
    return null;
  }

  const bar = (
    <div className="secondary-topbar" role="region" aria-label="Section navigation and actions">
      <div className="secondary-topbar-tabs" role="tablist">
        {tabs.map((tab) => {
          const Icon = tab.icon;
          const isActive = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={isActive}
              className={`secondary-tab-btn ${isActive ? 'is-active' : ''}`}
              onClick={() => onTabChange(tab.id)}
            >
              {Icon && <Icon size={14} />}
              <span>{tab.label}</span>
              {tab.badge !== undefined && tab.badge !== null && tab.badge !== '' && (
                <span className="secondary-tab-badge">{tab.badge}</span>
              )}
            </button>
          );
        })}
      </div>

      {actions && (
        <div className="secondary-topbar-actions">
          {actions}
        </div>
      )}
    </div>
  );

  return dockSlot ? createPortal(bar, dockSlot) : bar;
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
// Status badge (color + distinct geometric icon for monochrome safety)
// --------------------------------------------------

const STATUS_TONE_ICON = {
  good: CheckCircle2,
  warn: AlertTriangle,
  bad: OctagonAlert,
  blue: Info,
  neutral: CircleDot,
} as const;

export function StatusBadge({
  children,
  tone = 'neutral',
}: {
  children: ReactNode;
  tone?: 'neutral' | 'good' | 'warn' | 'bad' | 'blue';
}) {
  const ToneIcon = STATUS_TONE_ICON[tone];
  return (
    <span className={`status-badge tone-${tone}`}>
      <ToneIcon size={13} className="badge-shape-icon" aria-hidden="true" />
      <span>{children}</span>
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
