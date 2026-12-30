import { useEffect, useId, useRef, useState } from 'react';
import { Check, Moon, Palette, Sparkles, Sun, X } from 'lucide-react';
import {
  getThemeById,
  VIMAS_THEMES,
  type ThemeMode,
  type VimasTheme,
} from '../services/themes';

export interface ThemePickerProps {
  committedThemeId: string;
  previewThemeId: string | null;
  onPreviewTheme: (themeId: string | null) => void;
  onSelectTheme: (themeId: string) => void;
  compact?: boolean;
}

type FilterMode = 'all' | ThemeMode;

export function ThemePicker({
  committedThemeId,
  previewThemeId,
  onPreviewTheme,
  onSelectTheme,
  compact = false,
}: ThemePickerProps) {
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState<FilterMode>('all');
  const rootRef = useRef<HTMLDivElement | null>(null);
  const panelId = useId();

  const committedTheme = getThemeById(committedThemeId);
  const previewTheme = previewThemeId ? getThemeById(previewThemeId) : null;
  const activeDisplayTheme = previewTheme ?? committedTheme;

  const lightCount = VIMAS_THEMES.filter((t) => t.mode === 'light').length;
  const darkCount = VIMAS_THEMES.filter((t) => t.mode === 'dark').length;
  const filteredThemes =
    filter === 'all'
      ? VIMAS_THEMES
      : VIMAS_THEMES.filter((t) => t.mode === filter);

  const closePicker = () => {
    setOpen(false);
    onPreviewTheme(null);
  };

  // Close on Escape or outside click and revert any uncommitted hover preview.
  useEffect(() => {
    if (!open) return;

    const handlePointerDown = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
        onPreviewTheme(null);
      }
    };

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setOpen(false);
        onPreviewTheme(null);
      }
    };

    window.addEventListener('mousedown', handlePointerDown);
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.removeEventListener('mousedown', handlePointerDown);
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [open, onPreviewTheme]);

  // Clear preview if component unmounts while open.
  useEffect(() => {
    return () => {
      onPreviewTheme(null);
    };
  }, [onPreviewTheme]);

  const handleSelect = (theme: VimasTheme) => {
    onSelectTheme(theme.id);
    onPreviewTheme(null);
  };

  return (
    <div className="theme-picker" ref={rootRef}>
      <button
        type="button"
        className={`theme-picker-trigger ${open ? 'is-open' : ''} ${compact ? 'is-compact' : ''}`}
        aria-expanded={open}
        aria-controls={panelId}
        aria-label={`Choose theme (current: ${committedTheme.name})`}
        title={`Theme: ${committedTheme.name} — hover to live preview, click to apply`}
        onClick={() => {
          if (open) {
            closePicker();
          } else {
            setOpen(true);
          }
        }}
      >
        <span
          className="theme-trigger-dot"
          style={{ background: activeDisplayTheme.accentGradient }}
          aria-hidden="true"
        />
        <Palette size={15} aria-hidden="true" />
        {!compact && (
          <span className="theme-trigger-name">{activeDisplayTheme.name}</span>
        )}
      </button>

      {open && (
        <section
          id={panelId}
          className="theme-picker-popover"
          role="dialog"
          aria-label="Theme studio with live preview"
        >
          <div className="theme-picker-header">
            <div className="theme-picker-title-group">
              <div className="theme-picker-title-row">
                <Sparkles size={15} aria-hidden="true" />
                <h3>Theme Studio</h3>
                <span className="theme-count-pill">{VIMAS_THEMES.length} gradients</span>
              </div>
              <p className="theme-picker-status" aria-live="polite">
                {previewTheme && previewTheme.id !== committedTheme.id ? (
                  <>
                    Previewing <strong>{previewTheme.name}</strong> — click to keep permanently
                  </>
                ) : (
                  <>
                    Active: <strong>{committedTheme.name}</strong> · Hover any theme to preview live
                  </>
                )}
              </p>
            </div>
            <button
              type="button"
              className="icon-button theme-picker-close"
              onClick={closePicker}
              aria-label="Close theme studio"
              title="Close"
            >
              <X size={16} />
            </button>
          </div>

          <div className="theme-filter-bar" role="tablist" aria-label="Filter themes by brightness">
            <button
              type="button"
              role="tab"
              aria-selected={filter === 'all'}
              className={`theme-filter-btn ${filter === 'all' ? 'is-active' : ''}`}
              onClick={() => setFilter('all')}
            >
              All ({VIMAS_THEMES.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={filter === 'light'}
              className={`theme-filter-btn ${filter === 'light' ? 'is-active' : ''}`}
              onClick={() => setFilter('light')}
            >
              <Sun size={13} aria-hidden="true" />
              Light ({lightCount})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={filter === 'dark'}
              className={`theme-filter-btn ${filter === 'dark' ? 'is-active' : ''}`}
              onClick={() => setFilter('dark')}
            >
              <Moon size={13} aria-hidden="true" />
              Dark ({darkCount})
            </button>
          </div>

          <div
            className="theme-swatch-grid"
            onMouseLeave={() => onPreviewTheme(null)}
            onBlur={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
                onPreviewTheme(null);
              }
            }}
          >
            {filteredThemes.map((theme) => {
              const isCommitted = theme.id === committedTheme.id;
              const isPreviewing = previewThemeId === theme.id;

              return (
                <button
                  key={theme.id}
                  type="button"
                  className={`theme-swatch-card ${isCommitted ? 'is-selected' : ''} ${
                    isPreviewing ? 'is-previewing' : ''
                  }`}
                  aria-pressed={isCommitted}
                  onMouseEnter={() => onPreviewTheme(theme.id)}
                  onFocus={() => onPreviewTheme(theme.id)}
                  onClick={() => handleSelect(theme)}
                >
                  <div
                    className="theme-swatch-preview"
                    style={{ background: theme.swatchGradient }}
                    aria-hidden="true"
                  >
                    <span
                      className="theme-swatch-sidebar-mini"
                      style={{ background: theme.tokens.sidebarGradient }}
                    />
                    <span className="theme-swatch-canvas-mini">
                      <span
                        className="theme-swatch-card-mini"
                        style={{
                          background: theme.tokens.panelGradient,
                          borderColor: theme.tokens.lineStrong,
                        }}
                      />
                      <span
                        className="theme-swatch-accent-mini"
                        style={{ background: theme.accentGradient }}
                      />
                    </span>
                    <span className={`theme-mode-chip mode-${theme.mode}`}>
                      {theme.mode === 'light' ? <Sun size={10} /> : <Moon size={10} />}
                    </span>
                  </div>

                  <div className="theme-swatch-meta">
                    <div className="theme-swatch-name-row">
                      <strong>{theme.name}</strong>
                      {isCommitted && (
                        <span className="theme-active-check" title="Saved active theme">
                          <Check size={12} strokeWidth={2.8} />
                        </span>
                      )}
                    </div>
                    <span className="theme-swatch-tagline">{theme.tagline}</span>
                  </div>
                </button>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}
