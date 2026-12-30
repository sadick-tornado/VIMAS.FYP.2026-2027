import {
  createContext,
  useContext,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { ChevronRight, Info, SlidersHorizontal, X } from 'lucide-react';

export interface UiModeContextValue {
  advancedMode: boolean;
  setAdvancedMode: (next: boolean) => void;
}

export const ADVANCED_UI_STORAGE_KEY = 'vimas_advanced_ui';

export const UiModeContext = createContext<UiModeContextValue>({
  advancedMode: false,
  setAdvancedMode: () => {},
});

export function useUiMode(): UiModeContextValue {
  return useContext(UiModeContext);
}

export function loadSavedAdvancedMode(): boolean {
  try {
    return localStorage.getItem(ADVANCED_UI_STORAGE_KEY) === 'true';
  } catch {
    return false;
  }
}

export function persistAdvancedMode(enabled: boolean): void {
  try {
    localStorage.setItem(ADVANCED_UI_STORAGE_KEY, enabled ? 'true' : 'false');
  } catch {
    // Persistence is optional.
  }
}

/**
 * Progressive disclosure drawer for technical diagnostics, raw IDs, hashes,
 * advanced parameters, and methodology details. Collapsed by default unless
 * the user clicks to open it or has enabled Technical Mode.
 */
export function TechnicalDetails({
  summary = 'Technical details',
  badge,
  defaultOpen,
  className = '',
  children,
}: {
  summary?: string;
  badge?: string | number;
  defaultOpen?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const { advancedMode } = useUiMode();
  const [open, setOpen] = useState<boolean>(Boolean(defaultOpen || advancedMode));

  useEffect(() => {
    if (advancedMode) {
      setOpen(true);
    }
  }, [advancedMode]);

  return (
    <details
      className={`tech-details ${className}`.trim()}
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary className="tech-details-summary">
        <ChevronRight size={14} className="tech-details-chevron" aria-hidden="true" />
        <SlidersHorizontal size={13} className="tech-details-icon" aria-hidden="true" />
        <span>{summary}</span>
        {badge !== undefined && badge !== null && badge !== '' && (
          <span className="tech-details-badge">{badge}</span>
        )}
      </summary>
      <div className="tech-details-body">{children}</div>
    </details>
  );
}

/**
 * Compact (i) info button with an accessible click popover that replaces bulky
 * permanent multi-sentence disclaimer banners while keeping truthful context
 * one click away.
 */
export function InfoHint({
  text,
  title = 'About this view',
  label = 'More information',
  align = 'right',
}: {
  text: string;
  title?: string;
  label?: string;
  align?: 'left' | 'right';
}) {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLSpanElement | null>(null);
  const popId = useId();

  useEffect(() => {
    if (!open) return;
    const onDown = (event: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    window.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [open]);

  return (
    <span className="info-hint" ref={wrapRef}>
      <button
        type="button"
        className={`info-hint-trigger ${open ? 'is-open' : ''}`}
        aria-label={label}
        aria-expanded={open}
        aria-controls={popId}
        title={title}
        onClick={() => setOpen((v) => !v)}
      >
        <Info size={14} aria-hidden="true" />
      </button>
      {open && (
        <div
          id={popId}
          role="dialog"
          aria-label={title}
          className={`info-hint-popover align-${align}`}
        >
          <div className="info-hint-head">
            <strong>{title}</strong>
            <button
              type="button"
              className="info-hint-close"
              aria-label="Close note"
              onClick={() => setOpen(false)}
            >
              <X size={13} />
            </button>
          </div>
          <p>{text}</p>
        </div>
      )}
    </span>
  );
}
