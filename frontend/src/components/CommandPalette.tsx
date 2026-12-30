import { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  BarChart3,
  Bell,
  Briefcase,
  Building2,
  Camera,
  Car,
  ClipboardList,
  Contrast,
  Globe,
  HeartPulse,
  HelpCircle,
  Keyboard,
  LayoutDashboard,
  LayoutGrid,
  LifeBuoy,
  LogOut,
  Pentagon,
  Radio,
  Route,
  ScrollText,
  Search,
  Settings,
  SlidersHorizontal,
  Type,
  UserRound,
  Users,
  Video,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import type { PageKey } from './ui';
import { useUiMode } from './Disclosure';
import { useI18n } from './I18nProvider';
import type { FontScalePreset } from '../services/accessibilityPrefs';
import type { HelpDrawerTab } from '../services/helpTopics';

interface CommandItem {
  id: string;
  group: 'Navigation' | 'Preferences' | 'Help & Session';
  label: string;
  description: string;
  keywords: string[];
  shortcut?: string[];
  icon: typeof LayoutDashboard;
  run: () => void;
}

interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  currentPage: PageKey;
  userRole?: string;
  onNavigate: (page: PageKey) => void;
  soundEnabled: boolean;
  onToggleSound: () => void;
  fontScale: FontScalePreset;
  onCycleFontScale: () => void;
  highContrast: boolean;
  onToggleHighContrast: () => void;
  onOpenHelp: (tab?: HelpDrawerTab) => void;
  onSignOut: () => void;
}

export function CommandPalette({
  open,
  onClose,
  currentPage,
  userRole,
  onNavigate,
  soundEnabled,
  onToggleSound,
  fontScale,
  onCycleFontScale,
  highContrast,
  onToggleHighContrast,
  onOpenHelp,
  onSignOut,
}: CommandPaletteProps) {
  const { advancedMode, setAdvancedMode } = useUiMode();
  const { locale, toggleLocale } = useI18n();
  const [query, setQuery] = useState('');
  const [selectedIndex, setSelectedIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const isAdmin = userRole === 'admin';

  const commands = useMemo<CommandItem[]>(() => {
    const items: CommandItem[] = [
      {
        id: 'nav-overview',
        group: 'Navigation',
        label: 'Overview',
        description: 'Workspace summary and recent system status',
        keywords: ['home', 'dashboard', 'summary'],
        shortcut: ['Alt', '1'],
        icon: LayoutDashboard,
        run: () => onNavigate('overview'),
      },
      {
        id: 'nav-wall',
        group: 'Navigation',
        label: 'Live Monitoring (Multi-Camera Wall)',
        description: 'Configurable multi-camera wall and priority alerts',
        keywords: ['wall', 'cameras', 'live', 'streams', 'priority'],
        shortcut: ['Alt', '2'],
        icon: LayoutGrid,
        run: () => onNavigate('wall'),
      },
      {
        id: 'nav-live',
        group: 'Navigation',
        label: 'Single-Camera AI Monitor',
        description: 'Live stream with real-time YOLO and Fire/Smoke detection',
        keywords: ['single', 'monitor', 'stream', 'fire', 'smoke', 'yolo'],
        icon: Radio,
        run: () => onNavigate('live'),
      },
      {
        id: 'nav-vehicles',
        group: 'Navigation',
        label: 'Vehicles & ANPR Sightings',
        description: 'License plate recognition, vehicle attributes, watchlist, and review',
        keywords: ['vehicle', 'anpr', 'lpr', 'plate', 'namba', 'gari', 'watchlist'],
        icon: Car,
        run: () => onNavigate('vehicles'),
      },
      {
        id: 'nav-analysis',
        group: 'Navigation',
        label: 'Video Analysis',
        description: 'Upload and analyze recorded videos in batch queue',
        keywords: ['upload', 'recorded', 'video', 'queue', 'batch'],
        shortcut: ['Alt', '3'],
        icon: Video,
        run: () => onNavigate('analysis'),
      },
      {
        id: 'nav-events',
        group: 'Navigation',
        label: 'Events & Evidence',
        description: 'Review alerts, inspect snapshots, and record human decisions',
        keywords: ['alerts', 'evidence', 'review', 'history'],
        shortcut: ['Alt', '4'],
        icon: Bell,
        run: () => onNavigate('events'),
      },
      {
        id: 'nav-search',
        group: 'Navigation',
        label: 'Smart Event Search',
        description: 'Natural-language and structured historical evidence search',
        keywords: ['find', 'query', 'natural language', 'filter'],
        icon: Search,
        run: () => onNavigate('search'),
      },
      {
        id: 'nav-cases',
        group: 'Navigation',
        label: 'Incident Cases',
        description: 'Investigate, assign, escalate, and resolve operator cases',
        keywords: ['incidents', 'tickets', 'investigation', 'escalate'],
        shortcut: ['Alt', '5'],
        icon: Briefcase,
        run: () => onNavigate('cases'),
      },
      {
        id: 'nav-reports',
        group: 'Navigation',
        label: 'Reports & Insights',
        description: 'Daily, weekly, monthly operational analytics and CSV export',
        keywords: ['analytics', 'charts', 'csv', 'export', 'metrics'],
        shortcut: ['Alt', '6'],
        icon: BarChart3,
        run: () => onNavigate('reports'),
      },
      {
        id: 'nav-sites',
        group: 'Navigation',
        label: 'Sites & Cameras',
        description: 'Manage sites, areas, zones, cameras, and recorders',
        keywords: ['inventory', 'rtsp', 'onvif', 'nvr', 'buildings'],
        icon: Building2,
        run: () => onNavigate('sites'),
      },
      {
        id: 'nav-analytics',
        group: 'Navigation',
        label: 'Zone & Motion Analytics',
        description: 'Draw polygons, virtual lines, occupancy, and dwell rules',
        keywords: ['polygons', 'lines', 'crossing', 'dwell', 'spatial'],
        icon: Pentagon,
        run: () => onNavigate('analytics'),
      },
      {
        id: 'nav-resources',
        group: 'Navigation',
        label: 'Rules & AI Models',
        description: 'Configure detection rules and General / Fire & Smoke models',
        keywords: ['models', 'rules', 'onnx', 'yolo', 'weights'],
        icon: ClipboardList,
        run: () => onNavigate('resources'),
      },
      {
        id: 'nav-health',
        group: 'Navigation',
        label: 'Camera Health',
        description: 'Monitor stream connectivity, probes, and device outages',
        keywords: ['uptime', 'reliability', 'outages', 'diagnostics'],
        icon: HeartPulse,
        run: () => onNavigate('health'),
      },
      {
        id: 'nav-tracks',
        group: 'Navigation',
        label: 'Object & Track Explorer',
        description: 'Inspect source-scoped object tracks and trajectories',
        keywords: ['trajectories', 'tracks', 'counts', 'continuity'],
        icon: Route,
        run: () => onNavigate('tracks'),
      },
      {
        id: 'nav-auth',
        group: 'Navigation',
        label: 'Account & Preferences',
        description: 'Profile, text size, contrast boost, and sound settings',
        keywords: ['profile', 'account', 'preferences', 'accessibility'],
        icon: UserRound,
        run: () => onNavigate('auth'),
      },
    ];

    if (isAdmin) {
      items.push(
        {
          id: 'nav-cameras',
          group: 'Navigation',
          label: 'Legacy Camera Manager',
          description: 'Direct runtime camera sources and stream checks',
          keywords: ['admin', 'legacy', 'camera', 'sources'],
          icon: Camera,
          run: () => onNavigate('cameras'),
        },
        {
          id: 'nav-settings',
          group: 'Navigation',
          label: 'System Settings',
          description: 'Runtime configuration parameters (Admin)',
          keywords: ['admin', 'config', 'parameters'],
          icon: Settings,
          run: () => onNavigate('settings'),
        },
        {
          id: 'nav-users',
          group: 'Navigation',
          label: 'User Management',
          description: 'Manage accounts, roles, and access permissions (Admin)',
          keywords: ['admin', 'rbac', 'roles', 'accounts'],
          icon: Users,
          run: () => onNavigate('users'),
        },
        {
          id: 'nav-security-logs',
          group: 'Navigation',
          label: 'Security & System Logs',
          description: 'Inspect audit trail and backend runtime logs (Admin)',
          keywords: ['admin', 'audit', 'logs', 'security'],
          icon: ScrollText,
          run: () => onNavigate('security-logs'),
        },
      );
    }

    items.push(
      {
        id: 'pref-language',
        group: 'Preferences',
        label: locale === 'sw' ? 'Switch Language to English (EN)' : 'Badilisha Lugha kuwa Kiswahili (SW)',
        description: locale === 'sw'
          ? 'Lugha ya sasa: Kiswahili — rudi kwenye Kiingereza'
          : 'Current language: English — switch entire system and event search to Kiswahili',
        keywords: ['language', 'lugha', 'swahili', 'kiswahili', 'english', 'kiingereza', 'en', 'sw'],
        icon: Globe,
        run: () => toggleLocale(),
      },
      {
        id: 'pref-sound',
        group: 'Preferences',
        label: soundEnabled ? 'Mute Sound Alerts' : 'Enable Sound Alerts',
        description: soundEnabled
          ? 'Currently ON — turn off non-speech audio chimes'
          : 'Currently muted — enable subtle alert and completion chimes',
        keywords: ['audio', 'sound', 'mute', 'chime', 'bell', 'alerts'],
        icon: soundEnabled ? VolumeX : Volume2,
        run: () => onToggleSound(),
      },
      {
        id: 'pref-font-scale',
        group: 'Preferences',
        label: `Cycle Text Size (Current: ${fontScale}%)`,
        description: 'Switch between Normal (100%), Comfortable (110%), and Large (120%)',
        keywords: ['font', 'text', 'size', 'zoom', 'scale', 'readability'],
        icon: Type,
        run: () => onCycleFontScale(),
      },
      {
        id: 'pref-high-contrast',
        group: 'Preferences',
        label: highContrast ? 'Disable High-Contrast Boost' : 'Enable High-Contrast Boost',
        description: highContrast
          ? 'Currently ON — return to standard theme contrast'
          : 'Sharpen borders, text contrast, and focus rings over your active theme',
        keywords: ['contrast', 'accessibility', 'vision', 'sharp', 'borders'],
        icon: Contrast,
        run: () => onToggleHighContrast(),
      },
      {
        id: 'pref-ui-mode',
        group: 'Preferences',
        label: advancedMode ? 'Switch to Simple View' : 'Switch to Technical View',
        description: advancedMode
          ? 'Hide diagnostic telemetry and raw identifiers'
          : 'Reveal technical diagnostics, raw IDs, and advanced controls',
        keywords: ['simple', 'technical', 'advanced', 'mode', 'detail'],
        icon: SlidersHorizontal,
        run: () => setAdvancedMode(!advancedMode),
      },
      {
        id: 'help-guides',
        group: 'Help & Session',
        label: 'Open In-App Help Guides (Help?)',
        description: 'Task-focused guides for every VIMAS screen',
        keywords: ['help', 'guide', 'manual', 'how to', 'documentation'],
        shortcut: ['Shift', '?'],
        icon: HelpCircle,
        run: () => onOpenHelp('guide'),
      },
      {
        id: 'help-troubleshoot',
        group: 'Help & Session',
        label: 'Open Troubleshooting Playbooks (Help!)',
        description: 'Step-by-step recovery for offline API, streams, or model issues',
        keywords: ['troubleshoot', 'error', 'fix', 'problem', 'offline', 'failed'],
        icon: LifeBuoy,
        run: () => onOpenHelp('troubleshoot'),
      },
      {
        id: 'help-shortcuts',
        group: 'Help & Session',
        label: 'View Keyboard Shortcuts Reference',
        description: 'See all desktop keyboard accelerators',
        keywords: ['keys', 'hotkeys', 'shortcuts', 'keyboard'],
        icon: Keyboard,
        run: () => onOpenHelp('shortcuts'),
      },
      {
        id: 'session-signout',
        group: 'Help & Session',
        label: 'Sign Out',
        description: 'Sign out of VIMAS on this device (with confirmation)',
        keywords: ['logout', 'exit', 'sign out', 'session'],
        icon: LogOut,
        run: () => onSignOut(),
      },
    );

    return items;
  }, [
    advancedMode,
    fontScale,
    highContrast,
    isAdmin,
    locale,
    onCycleFontScale,
    onNavigate,
    onOpenHelp,
    onSignOut,
    onToggleHighContrast,
    onToggleSound,
    setAdvancedMode,
    soundEnabled,
    toggleLocale,
  ]);

  const filtered = useMemo(() => {
    const trimmed = query.trim().toLowerCase();
    if (!trimmed) return commands;
    const terms = trimmed.split(/\s+/).filter(Boolean);
    return commands.filter((cmd) => {
      const haystack = `${cmd.label} ${cmd.description} ${cmd.group} ${cmd.keywords.join(' ')}`.toLowerCase();
      return terms.every((term) => haystack.includes(term));
    });
  }, [commands, query]);

  useEffect(() => {
    if (!open) return;
    setQuery('');
    setSelectedIndex(0);
    const frame = window.requestAnimationFrame(() => {
      inputRef.current?.focus();
    });
    return () => window.cancelAnimationFrame(frame);
  }, [open]);

  useEffect(() => {
    setSelectedIndex(0);
  }, [query]);

  useEffect(() => {
    if (!open) return;
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        setSelectedIndex((idx) => (filtered.length === 0 ? 0 : (idx + 1) % filtered.length));
        return;
      }
      if (event.key === 'ArrowUp') {
        event.preventDefault();
        setSelectedIndex((idx) =>
          filtered.length === 0 ? 0 : (idx - 1 + filtered.length) % filtered.length,
        );
        return;
      }
      if (event.key === 'Enter' && filtered[selectedIndex]) {
        event.preventDefault();
        const chosen = filtered[selectedIndex];
        onClose();
        chosen.run();
      }
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [filtered, onClose, open, selectedIndex]);

  if (!open) {
    return null;
  }

  return createPortal(
    <div
      className="modal-backdrop command-palette-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) {
          onClose();
        }
      }}
    >
      <section
        className="command-palette-shell"
        role="dialog"
        aria-modal="true"
        aria-label="Quick Command Palette"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="command-palette-search">
          <Search size={18} className="command-palette-search-icon" aria-hidden="true" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Jump to a screen, toggle sound/contrast/text size, or search help..."
            aria-label="Filter commands"
          />
          <button
            type="button"
            className="icon-button"
            onClick={onClose}
            aria-label="Close command palette"
            title="Close (Esc)"
          >
            <X size={16} />
          </button>
        </div>

        <div className="command-palette-list" role="listbox" aria-label="Available commands">
          {filtered.length === 0 ? (
            <div className="command-palette-empty">
              No matching command for “{query}”. Try searching for a screen name, “sound”, “contrast”, or “help”.
            </div>
          ) : (
            filtered.map((item, idx) => {
              const Icon = item.icon;
              const isSelected = idx === selectedIndex;
              const isCurrent = item.id === `nav-${currentPage}`;
              return (
                <button
                  key={item.id}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  className={`command-palette-item ${isSelected ? 'is-selected' : ''}`}
                  onMouseEnter={() => setSelectedIndex(idx)}
                  onClick={() => {
                    onClose();
                    item.run();
                  }}
                >
                  <span className="command-palette-item-icon" aria-hidden="true">
                    <Icon size={17} />
                  </span>
                  <span className="command-palette-item-copy">
                    <strong>
                      {item.label}
                      {isCurrent && <span className="command-current-pill">Current</span>}
                    </strong>
                    <small>{item.description}</small>
                  </span>
                  <span className="command-palette-item-meta">
                    <span className="command-group-tag">{item.group}</span>
                    {item.shortcut && (
                      <span className="kbd-group" aria-hidden="true">
                        {item.shortcut.map((key) => (
                          <kbd key={key} className="kbd-chip">{key}</kbd>
                        ))}
                      </span>
                    )}
                  </span>
                </button>
              );
            })
          )}
        </div>

        <div className="command-palette-footer">
          <span><kbd className="kbd-chip">↑</kbd> <kbd className="kbd-chip">↓</kbd> Navigate</span>
          <span><kbd className="kbd-chip">Enter</kbd> Run</span>
          <span><kbd className="kbd-chip">Esc</kbd> Close</span>
        </div>
      </section>
    </div>,
    document.body,
  );
}
