import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { useConfirm } from './ConfirmDialog';

interface UnsavedChangesContextValue {
  hasUnsavedChanges: boolean;
  dirtyLabels: string[];
  setDirtyState: (id: string, isDirty: boolean, label: string) => void;
  confirmDiscardIfDirty: (actionVerb?: string) => Promise<boolean>;
}

const UnsavedChangesContext = createContext<UnsavedChangesContextValue>({
  hasUnsavedChanges: false,
  dirtyLabels: [],
  setDirtyState: () => {},
  confirmDiscardIfDirty: async () => true,
});

export function UnsavedChangesProvider({ children }: { children: ReactNode }) {
  const confirm = useConfirm();
  const dirtyMapRef = useRef<Map<string, string>>(new Map());
  const [dirtyLabels, setDirtyLabels] = useState<string[]>([]);

  const syncLabels = useCallback(() => {
    setDirtyLabels(Array.from(dirtyMapRef.current.values()));
  }, []);

  const setDirtyState = useCallback(
    (id: string, isDirty: boolean, label: string) => {
      const current = dirtyMapRef.current.get(id);
      if (isDirty) {
        if (current === label) return;
        dirtyMapRef.current.set(id, label);
        syncLabels();
      } else if (current !== undefined) {
        dirtyMapRef.current.delete(id);
        syncLabels();
      }
    },
    [syncLabels],
  );

  const hasUnsavedChanges = dirtyLabels.length > 0;

  // Browser tab close / reload protection (Nielsen #5 — Error Prevention).
  useEffect(() => {
    if (!hasUnsavedChanges) return;
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', handleBeforeUnload);
    return () => {
      window.removeEventListener('beforeunload', handleBeforeUnload);
    };
  }, [hasUnsavedChanges]);

  const confirmDiscardIfDirty = useCallback(
    async (actionVerb = 'leave this screen'): Promise<boolean> => {
      const labels = Array.from(dirtyMapRef.current.values());
      if (labels.length === 0) {
        return true;
      }
      const listText = labels.join(', ');
      const accepted = await confirm({
        title: 'Discard unsaved changes?',
        message: `You have unsaved edits in ${listText}. If you ${actionVerb} now, those changes will be lost.`,
        confirmLabel: 'Discard Changes',
        cancelLabel: 'Keep Editing',
        tone: 'warn',
      });
      if (accepted) {
        dirtyMapRef.current.clear();
        syncLabels();
      }
      return accepted;
    },
    [confirm, syncLabels],
  );

  return (
    <UnsavedChangesContext.Provider
      value={{
        hasUnsavedChanges,
        dirtyLabels,
        setDirtyState,
        confirmDiscardIfDirty,
      }}
    >
      {children}
    </UnsavedChangesContext.Provider>
  );
}

export function useUnsavedGuard(isDirty: boolean, label: string): void {
  const id = useId();
  const { setDirtyState } = useContext(UnsavedChangesContext);

  useEffect(() => {
    setDirtyState(id, isDirty, label);
  }, [id, isDirty, label, setDirtyState]);

  useEffect(() => {
    return () => {
      setDirtyState(id, false, label);
    };
  }, [id, label, setDirtyState]);
}

export function useUnsavedChangesCheck() {
  return useContext(UnsavedChangesContext);
}
