import type { PageKey } from '../components/ui';

export const SHORTCUT_SAVE_EVENT = 'vimas:shortcut-save';

export interface ShortcutDefinition {
  id: string;
  keys: string[];
  label: string;
  category: 'Workspace' | 'Navigation' | 'Editing';
  page?: PageKey;
}

export const DESKTOP_SHORTCUTS: ShortcutDefinition[] = [
  { id: 'command-palette', keys: ['Ctrl', 'K'], label: 'Open Quick Command Palette', category: 'Workspace' },
  { id: 'help', keys: ['Shift', '?'], label: 'Open In-App Help & Troubleshooting', category: 'Workspace' },
  { id: 'focus-search', keys: ['/'], label: 'Focus search box on current screen', category: 'Workspace' },
  { id: 'save-form', keys: ['Ctrl', 'S'], label: 'Save active form changes', category: 'Editing' },
  { id: 'wall-fullscreen', keys: ['F'], label: 'Toggle full-screen multi-video wall (Multi-View only)', category: 'Workspace' },
  { id: 'wall-play-pause', keys: ['Space'], label: 'Play All / Pause All videos in full-screen wall', category: 'Workspace' },
  { id: 'wall-toggle-mode', keys: ['A'], label: 'Toggle Analyzed / Original videos in full-screen wall', category: 'Workspace' },
  { id: 'wall-mute', keys: ['M'], label: 'Mute / Unmute All in full-screen wall', category: 'Workspace' },
  { id: 'wall-fit', keys: ['Z'], label: 'Switch Full Frame (No Crop) / Zoom to Fill in full-screen wall', category: 'Workspace' },
  { id: 'close-overlay', keys: ['Esc'], label: 'Close open dialog, drawer, or popover', category: 'Workspace' },
  { id: 'nav-overview', keys: ['Alt', '1'], label: 'Go to Overview', category: 'Navigation', page: 'overview' },
  { id: 'nav-wall', keys: ['Alt', '2'], label: 'Go to Live Monitoring', category: 'Navigation', page: 'wall' },
  { id: 'nav-analysis', keys: ['Alt', '3'], label: 'Go to Video Analysis', category: 'Navigation', page: 'analysis' },
  { id: 'nav-events', keys: ['Alt', '4'], label: 'Go to Events', category: 'Navigation', page: 'events' },
  { id: 'nav-cases', keys: ['Alt', '5'], label: 'Go to Incident Cases', category: 'Navigation', page: 'cases' },
  { id: 'nav-reports', keys: ['Alt', '6'], label: 'Go to Reports & Insights', category: 'Navigation', page: 'reports' },
];

const ALT_NAV_PAGES: Record<string, PageKey> = {
  '1': 'overview',
  '2': 'wall',
  '3': 'analysis',
  '4': 'events',
  '5': 'cases',
  '6': 'reports',
};

export interface ShortcutTargetLike {
  tagName?: string;
  isContentEditable?: boolean;
  getAttribute?: (name: string) => string | null;
}

export function isEditableTarget(target: unknown): boolean {
  if (!target || typeof target !== 'object') {
    return false;
  }
  const el = target as ShortcutTargetLike;
  if (el.isContentEditable) {
    return true;
  }
  const tag = typeof el.tagName === 'string' ? el.tagName.toUpperCase() : '';
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
    return true;
  }
  const role = typeof el.getAttribute === 'function' ? el.getAttribute('role') : null;
  if (role === 'textbox' || role === 'combobox' || role === 'searchbox') {
    return true;
  }
  return false;
}

export type ResolvedShortcut =
  | { action: 'command-palette' }
  | { action: 'help' }
  | { action: 'focus-search' }
  | { action: 'save' }
  | { action: 'toggle-wall-fullscreen' }
  | { action: 'navigate'; page: PageKey };

export interface ShortcutContext {
  /** True ONLY when the active screen is Live Camera Wall or Video Analysis -> Multi-Video Wall. */
  isMultiViewActive?: boolean;
}

export interface KeyboardEventLike {
  key: string;
  ctrlKey: boolean;
  metaKey: boolean;
  altKey: boolean;
  shiftKey: boolean;
  target: unknown;
}

export function resolveGlobalShortcut(
  event: KeyboardEventLike,
  context: ShortcutContext = {},
): ResolvedShortcut | null {
  const key = event.key;
  const lower = key.toLowerCase();
  const hasPrimaryMod = event.ctrlKey || event.metaKey;

  // Ctrl+K / Cmd+K works even when focused inside inputs.
  if (hasPrimaryMod && !event.altKey && lower === 'k') {
    return { action: 'command-palette' };
  }

  // Ctrl+S / Cmd+S triggers form save cleanly without browser Save Page popup.
  if (hasPrimaryMod && !event.altKey && !event.shiftKey && lower === 's') {
    return { action: 'save' };
  }

  // Alt+1..6 jumps to the 6 core workspace screens.
  if (event.altKey && !hasPrimaryMod && !event.shiftKey && ALT_NAV_PAGES[key]) {
    return { action: 'navigate', page: ALT_NAV_PAGES[key] };
  }

  // Single-character shortcuts must NEVER fire while typing inside inputs.
  if (isEditableTarget(event.target)) {
    return null;
  }

  if (!hasPrimaryMod && !event.altKey && key === '?') {
    return { action: 'help' };
  }

  if (!hasPrimaryMod && !event.altKey && !event.shiftKey && key === '/') {
    return { action: 'focus-search' };
  }

  // F (or Shift+F) toggles Full-Screen Immersive Wall ONLY on Multi-View screens.
  if (context.isMultiViewActive && !hasPrimaryMod && !event.altKey && lower === 'f') {
    return { action: 'toggle-wall-fullscreen' };
  }

  return null;
}

export function focusActiveSearchInput(): boolean {
  if (typeof document === 'undefined') {
    return false;
  }
  const candidates = Array.from(
    document.querySelectorAll<HTMLInputElement>(
      'input[type="search"], input[placeholder*="Search" i], input[aria-label*="Search" i]',
    ),
  );
  const visible = candidates.find((input) => {
    if (input.disabled) return false;
    const rect = input.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  });
  if (!visible) {
    return false;
  }
  visible.focus();
  visible.select();
  return true;
}

export function dispatchShortcutSave(): void {
  if (typeof window === 'undefined') {
    return;
  }
  window.dispatchEvent(new CustomEvent(SHORTCUT_SAVE_EVENT));
}
