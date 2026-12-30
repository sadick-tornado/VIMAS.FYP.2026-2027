/**
 * F04 — Shared Frontend Stream Subscription Coordinator.
 *
 * Ensures that:
 * 1. Multiple UI consumers (e.g. a wall tile + priority sidebar card) displaying the same
 *    (cameraInventoryId, profile) share ONE backend F03 StreamSessionManager session.
 * 2. Active preview sessions never exceed the configured cap (default 4 on i5-6300U).
 * 3. Resizing or reordering a tile never restarts an already-active stream unless the
 *    profile genuinely changes.
 * 4. Unmounting or navigating away releases all UI-owned references cleanly.
 */

import type { StreamProfileName } from './wallLayout.ts';

export type SubscriptionPriority = 'focus' | 'wall' | 'sidebar';

export interface StreamAllocationCandidate {
  cameraInventoryId: string;
  profile: StreamProfileName;
  consumerId: string;
  priority: SubscriptionPriority;
  previewAvailable: boolean;
  userActivated: boolean;
  userPaused: boolean;
  connectionState: string;
}

export type TileDisplayStreamState =
  | 'STREAMING'
  | 'PAUSED_RESOURCE_LIMIT'
  | 'PAUSED_BY_USER'
  | 'NOT_CONFIGURED'
  | 'DISABLED'
  | 'OFFLINE'
  | 'AUTH_FAILED'
  | 'UNSUPPORTED'
  | 'ERROR'
  | 'READY_IDLE';

export interface StreamAllocationPlan {
  activeSessionKeys: string[];
  activePairs: Array<{ cameraInventoryId: string; profile: StreamProfileName }>;
  tileStates: Record<string, TileDisplayStreamState>;
  sharedSubscribers: Record<string, string[]>;
  capReached: boolean;
}

const PRIORITY_RANK: Record<SubscriptionPriority, number> = {
  focus: 0,
  wall: 1,
  sidebar: 2,
};

export function streamKey(cameraInventoryId: string, profile: StreamProfileName): string {
  return `${cameraInventoryId}:${profile}`;
}

export function classifyNonStreamingState(
  connectionState: string,
  previewAvailable: boolean,
  userPaused: boolean,
): TileDisplayStreamState {
  if (userPaused) return 'PAUSED_BY_USER';
  switch (connectionState) {
    case 'NOT_CONFIGURED':
      return 'NOT_CONFIGURED';
    case 'DISABLED':
      return 'DISABLED';
    case 'OFFLINE':
      return 'OFFLINE';
    case 'AUTH_FAILED':
      return 'AUTH_FAILED';
    case 'UNSUPPORTED':
      return 'UNSUPPORTED';
    case 'ERROR':
      return 'ERROR';
    default:
      return previewAvailable ? 'READY_IDLE' : 'NOT_CONFIGURED';
  }
}

/**
 * Deterministically allocate up to ``maxActiveStreams`` unique (camera, profile) sessions
 * across focused tiles, visible wall tiles, and optional sidebar consumers.
 */
export function computeStreamAllocationPlan(
  candidates: StreamAllocationCandidate[],
  maxActiveStreams = 4,
): StreamAllocationPlan {
  const cap = Math.max(1, Math.floor(maxActiveStreams));
  const ordered = candidates
    .map((c, idx) => ({ c, idx }))
    .sort((a, b) => {
      const pDiff = PRIORITY_RANK[a.c.priority] - PRIORITY_RANK[b.c.priority];
      if (pDiff !== 0) return pDiff;
      return a.idx - b.idx;
    });

  const activeSet = new Set<string>();
  const activePairs: Array<{ cameraInventoryId: string; profile: StreamProfileName }> = [];
  const sharedSubscribers: Record<string, string[]> = {};
  const tileStates: Record<string, TileDisplayStreamState> = {};
  let capReached = false;

  for (const { c } of ordered) {
    if (!c.previewAvailable || c.userPaused) {
      tileStates[c.consumerId] = classifyNonStreamingState(
        c.connectionState,
        c.previewAvailable,
        c.userPaused,
      );
      continue;
    }

    if (!c.userActivated) {
      tileStates[c.consumerId] = 'READY_IDLE';
      continue;
    }

    const key = streamKey(c.cameraInventoryId, c.profile);
    if (activeSet.has(key)) {
      // Reuse existing shared session — zero duplicate backend stream!
      sharedSubscribers[key].push(c.consumerId);
      tileStates[c.consumerId] = 'STREAMING';
      continue;
    }

    if (activeSet.size < cap) {
      activeSet.add(key);
      activePairs.push({ cameraInventoryId: c.cameraInventoryId, profile: c.profile });
      sharedSubscribers[key] = [c.consumerId];
      tileStates[c.consumerId] = 'STREAMING';
    } else {
      capReached = true;
      tileStates[c.consumerId] = 'PAUSED_RESOURCE_LIMIT';
    }
  }

  return {
    activeSessionKeys: Array.from(activeSet),
    activePairs,
    tileStates,
    sharedSubscribers,
    capReached,
  };
}

/**
 * Reference-counted coordinator tracking active UI subscriptions and deduplicating
 * backend start/stop calls.
 */
export class StreamSubscriptionCoordinator {
  private refs = new Map<string, Set<string>>();
  private pairByKey = new Map<string, { cameraInventoryId: string; profile: StreamProfileName }>();
  private maxStreams: number;

  constructor(maxStreams = 4) {
    this.maxStreams = Math.max(1, maxStreams);
  }

  setMaxStreams(maxStreams: number): void {
    this.maxStreams = Math.max(1, Math.floor(maxStreams));
  }

  getMaxStreams(): number {
    return this.maxStreams;
  }

  activeSessionCount(): number {
    return this.refs.size;
  }

  refCountFor(cameraInventoryId: string, profile: StreamProfileName): number {
    return this.refs.get(streamKey(cameraInventoryId, profile))?.size ?? 0;
  }

  subscribe(
    consumerId: string,
    cameraInventoryId: string,
    profile: StreamProfileName,
  ): { granted: boolean; needsBackendStart: boolean; key: string } {
    const key = streamKey(cameraInventoryId, profile);
    const existing = this.refs.get(key);
    if (existing) {
      existing.add(consumerId);
      return { granted: true, needsBackendStart: false, key };
    }
    if (this.refs.size >= this.maxStreams) {
      return { granted: false, needsBackendStart: false, key };
    }
    this.refs.set(key, new Set([consumerId]));
    this.pairByKey.set(key, { cameraInventoryId, profile });
    return { granted: true, needsBackendStart: true, key };
  }

  unsubscribe(
    consumerId: string,
    cameraInventoryId: string,
    profile: StreamProfileName,
  ): { needsBackendStop: boolean; key: string } {
    const key = streamKey(cameraInventoryId, profile);
    const holders = this.refs.get(key);
    if (!holders) {
      return { needsBackendStop: false, key };
    }
    holders.delete(consumerId);
    if (holders.size === 0) {
      this.refs.delete(key);
      this.pairByKey.delete(key);
      return { needsBackendStop: true, key };
    }
    return { needsBackendStop: false, key };
  }

  releaseConsumer(
    consumerId: string,
  ): Array<{ cameraInventoryId: string; profile: StreamProfileName }> {
    const toStop: Array<{ cameraInventoryId: string; profile: StreamProfileName }> = [];
    for (const [key, holders] of Array.from(this.refs.entries())) {
      if (holders.delete(consumerId) && holders.size === 0) {
        this.refs.delete(key);
        const pair = this.pairByKey.get(key);
        this.pairByKey.delete(key);
        if (pair) toStop.push(pair);
      }
    }
    return toStop;
  }

  releaseAll(): Array<{ cameraInventoryId: string; profile: StreamProfileName }> {
    const all = Array.from(this.pairByKey.values());
    this.refs.clear();
    this.pairByKey.clear();
    return all;
  }
}
