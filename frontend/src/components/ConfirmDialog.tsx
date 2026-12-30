import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { AlertTriangle, HelpCircle, OctagonAlert } from 'lucide-react';
import { Modal } from './ui';
import { playAudioCue } from '../services/audioFeedback';

export interface ConfirmOptions {
  title: string;
  message: string;
  confirmLabel: string;
  cancelLabel?: string;
  tone?: 'danger' | 'warn' | 'primary';
  consequences?: string;
}

type ConfirmFn = (options: ConfirmOptions) => Promise<boolean>;

interface ActiveConfirm extends ConfirmOptions {
  resolve: (accepted: boolean) => void;
}

const ConfirmContext = createContext<ConfirmFn | null>(null);

export function ConfirmProvider({ children }: { children: ReactNode }) {
  const [active, setActive] = useState<ActiveConfirm | null>(null);
  const queueRef = useRef<ActiveConfirm[]>([]);
  const activeRef = useRef<ActiveConfirm | null>(null);
  const confirmButtonRef = useRef<HTMLButtonElement | null>(null);
  const cancelButtonRef = useRef<HTMLButtonElement | null>(null);

  const showNext = useCallback(() => {
    const next = queueRef.current.shift() ?? null;
    activeRef.current = next;
    setActive(next);
    if (next && next.tone === 'danger') {
      playAudioCue('confirmPrompt');
    }
  }, []);

  const confirm = useCallback<ConfirmFn>(
    (options) =>
      new Promise<boolean>((resolve) => {
        const entry: ActiveConfirm = {
          cancelLabel: 'Cancel',
          tone: 'primary',
          ...options,
          resolve,
        };
        if (!activeRef.current) {
          activeRef.current = entry;
          setActive(entry);
          if (entry.tone === 'danger') {
            playAudioCue('confirmPrompt');
          }
        } else {
          queueRef.current.push(entry);
        }
      }),
    [],
  );

  const finish = useCallback(
    (accepted: boolean) => {
      const current = activeRef.current;
      if (!current) return;
      current.resolve(accepted);
      showNext();
    },
    [showNext],
  );

  // Move keyboard focus safely: for destructive dialogs, focus Cancel by default
  // to prevent accidental Enter slips; for non-destructive dialogs, focus Confirm.
  useEffect(() => {
    if (!active) return;
    const frame = window.requestAnimationFrame(() => {
      if (active.tone === 'danger') {
        cancelButtonRef.current?.focus();
      } else {
        confirmButtonRef.current?.focus();
      }
    });
    return () => window.cancelAnimationFrame(frame);
  }, [active]);

  // Resolve any remaining pending promises safely as false on unmount.
  useEffect(() => {
    return () => {
      if (activeRef.current) {
        activeRef.current.resolve(false);
      }
      for (const queued of queueRef.current) {
        queued.resolve(false);
      }
      queueRef.current = [];
    };
  }, []);

  const tone = active?.tone ?? 'primary';
  const ToneIcon =
    tone === 'danger'
      ? OctagonAlert
      : tone === 'warn'
        ? AlertTriangle
        : HelpCircle;

  const confirmBtnClass =
    tone === 'danger'
      ? 'button button-danger'
      : tone === 'warn'
        ? 'button button-warn'
        : 'button button-primary';

  return (
    <ConfirmContext.Provider value={confirm}>
      {children}
      <Modal
        open={Boolean(active)}
        onClose={() => finish(false)}
        title={active?.title ?? ''}
        size="small"
        footer={
          active ? (
            <div className="confirm-dialog-footer">
              <button
                ref={cancelButtonRef}
                type="button"
                className="button button-secondary"
                onClick={() => finish(false)}
              >
                {active.cancelLabel || 'Cancel'}
              </button>
              <button
                ref={confirmButtonRef}
                type="button"
                className={confirmBtnClass}
                onClick={() => finish(true)}
              >
                {active.confirmLabel}
              </button>
            </div>
          ) : undefined
        }
      >
        {active && (
          <div className={`confirm-dialog-body tone-${tone}`}>
            <div className={`confirm-dialog-icon tone-${tone}`} aria-hidden="true">
              <ToneIcon size={22} />
            </div>
            <div className="confirm-dialog-copy">
              <p className="confirm-dialog-message">{active.message}</p>
              {active.consequences && (
                <p className="confirm-dialog-consequence">{active.consequences}</p>
              )}
            </div>
          </div>
        )}
      </Modal>
    </ConfirmContext.Provider>
  );
}

export function useConfirm(): ConfirmFn {
  const ctx = useContext(ConfirmContext);
  if (!ctx) {
    throw new Error('useConfirm must be used within ConfirmProvider');
  }
  return ctx;
}
