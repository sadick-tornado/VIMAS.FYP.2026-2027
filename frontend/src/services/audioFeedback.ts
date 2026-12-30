export type SoundCue = 'criticalAlert' | 'taskComplete' | 'confirmPrompt' | 'errorCue';

export const SOUND_STORAGE_KEY = 'vimas_sound_alerts';
export const SOUND_PREF_CHANGED_EVENT = 'vimas:sound-pref-changed';

export function loadSoundAlertsEnabled(): boolean {
  if (typeof window === 'undefined') {
    return true;
  }
  try {
    const raw = window.localStorage.getItem(SOUND_STORAGE_KEY);
    if (raw === null) {
      return true;
    }
    return raw !== 'false' && raw !== '0';
  } catch {
    return true;
  }
}

export function persistSoundAlertsEnabled(enabled: boolean): void {
  if (typeof window === 'undefined') {
    return;
  }
  try {
    window.localStorage.setItem(SOUND_STORAGE_KEY, enabled ? 'true' : 'false');
    window.dispatchEvent(
      new CustomEvent(SOUND_PREF_CHANGED_EVENT, { detail: { enabled } }),
    );
  } catch {
    // Storage unavailable in restricted browser context.
  }
}

type AudioContextCtor = typeof AudioContext;

let sharedAudioContext: AudioContext | null = null;

function getAudioContext(): AudioContext | null {
  if (typeof window === 'undefined') {
    return null;
  }
  const win = window as unknown as {
    AudioContext?: AudioContextCtor;
    webkitAudioContext?: AudioContextCtor;
  };
  const Ctor = win.AudioContext || win.webkitAudioContext;
  if (!Ctor) {
    return null;
  }
  try {
    if (!sharedAudioContext || sharedAudioContext.state === 'closed') {
      sharedAudioContext = new Ctor();
    }
    const ctx = sharedAudioContext;
    if (!ctx) {
      return null;
    }
    if (ctx.state === 'suspended') {
      void ctx.resume().catch(() => {});
    }
    return ctx;
  } catch {
    return null;
  }
}

interface ToneStep {
  frequency: number;
  startOffsetSec: number;
  durationSec: number;
  gain: number;
  type: OscillatorType;
}

const CUE_PATTERNS: Record<SoundCue, ToneStep[]> = {
  // ~150ms multimodal attention cue for urgent fire/smoke alerts
  criticalAlert: [
    { frequency: 880, startOffsetSec: 0, durationSec: 0.09, gain: 0.08, type: 'triangle' },
    { frequency: 1174.66, startOffsetSec: 0.11, durationSec: 0.12, gain: 0.08, type: 'triangle' },
  ],
  // Soft ascending two-note closure chime for completed analyses or saves
  taskComplete: [
    { frequency: 523.25, startOffsetSec: 0, durationSec: 0.09, gain: 0.055, type: 'sine' },
    { frequency: 659.25, startOffsetSec: 0.1, durationSec: 0.14, gain: 0.06, type: 'sine' },
  ],
  // Subtle low pulse for destructive confirmations
  confirmPrompt: [
    { frequency: 330, startOffsetSec: 0, durationSec: 0.11, gain: 0.05, type: 'sine' },
  ],
  // Soft muted double pulse for errors
  errorCue: [
    { frequency: 293.66, startOffsetSec: 0, durationSec: 0.08, gain: 0.05, type: 'triangle' },
    { frequency: 246.94, startOffsetSec: 0.1, durationSec: 0.1, gain: 0.05, type: 'triangle' },
  ],
};

export function playAudioCue(cue: SoundCue, overrideEnabled?: boolean): boolean {
  const enabled = overrideEnabled ?? loadSoundAlertsEnabled();
  if (!enabled) {
    return false;
  }
  const ctx = getAudioContext();
  if (!ctx) {
    return false;
  }

  try {
    const now = ctx.currentTime;
    const steps = CUE_PATTERNS[cue];
    for (const step of steps) {
      const osc = ctx.createOscillator();
      const gainNode = ctx.createGain();

      osc.type = step.type;
      osc.frequency.setValueAtTime(step.frequency, now + step.startOffsetSec);

      gainNode.gain.setValueAtTime(0.0001, now + step.startOffsetSec);
      gainNode.gain.linearRampToValueAtTime(
        step.gain,
        now + step.startOffsetSec + 0.015,
      );
      gainNode.gain.exponentialRampToValueAtTime(
        0.0001,
        now + step.startOffsetSec + step.durationSec,
      );

      osc.connect(gainNode);
      gainNode.connect(ctx.destination);

      osc.start(now + step.startOffsetSec);
      osc.stop(now + step.startOffsetSec + step.durationSec + 0.02);
    }
    return true;
  } catch {
    return false;
  }
}
