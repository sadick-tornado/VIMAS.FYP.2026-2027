import { useMemo } from 'react';
import {
  Activity,
  Car,
  Flame,
  ScanLine,
  ShieldCheck,
  Sparkles,
  Users,
} from 'lucide-react';

import type {
  ContextualFeedItem,
  ContextualFeedResponse,
} from '../services/api';
import {
  formatOverlayTime,
  resolveOverlayLayoutGeometry,
  selectSynchronizedContextualWindow,
} from '../services/contextualOverlay';

export interface ContextualVideoOverlayProps {
  /** Whether the user enabled the Contextual Video Information Overlay toggle. */
  enabled: boolean;
  /** Time-synchronized feed retrieved from /api/analysis/{job_id}/contextual-feed. */
  feed: ContextualFeedResponse | null;
  /** Loading state while fetching the feed. */
  loading?: boolean;
  /** Current video playback timestamp in seconds. */
  currentTime: number;
  /** True intrinsic video width (px). */
  videoWidth: number;
  /** True intrinsic video height (px). */
  videoHeight: number;
  /** Measured stage container width (px). */
  stageWidth: number;
  /** Measured stage container height (px). */
  stageHeight: number;
  /** Optional explicit rendered video width (px) when zoomed/sized explicitly. */
  renderedVideoWidth?: number;
  /** Extra bottom offset (px) for landscape overlay so native <video controls> are never covered. */
  bottomClearancePx?: number;
  /** Compact variant for smaller inline panes vs full expanded/fullscreen stages. */
  compact?: boolean;
}

function CategoryIcon({ category }: { category: string }) {
  switch (category) {
    case 'hazard':
      return <Flame size={13} />;
    case 'plate':
      return <ScanLine size={13} />;
    case 'vehicle':
      return <Car size={13} />;
    case 'person':
      return <Users size={13} />;
    case 'event':
      return <ShieldCheck size={13} />;
    default:
      return <Activity size={13} />;
  }
}

function severityClass(item: ContextualFeedItem): string {
  if (item.category === 'hazard') {
    return item.severity === 'critical' ? 'is-critical' : 'is-warn';
  }
  if (item.category === 'plate') return 'is-plate';
  if (item.category === 'vehicle') return 'is-vehicle';
  if (item.category === 'person') return 'is-person';
  if (item.severity === 'good') return 'is-good';
  if (item.severity === 'info') return 'is-info';
  return 'is-neutral';
}

function ContextualCommentCard({
  item,
  isLatest,
  compact,
}: {
  item: ContextualFeedItem;
  isLatest: boolean;
  compact: boolean;
}) {
  return (
    <div
      className={`ctx-card ${severityClass(item)} ${isLatest ? 'is-latest' : ''} ${compact ? 'is-compact' : ''}`}
    >
      <div className="ctx-card-top">
        <span className="ctx-card-icon" aria-hidden="true">
          <CategoryIcon category={item.category} />
        </span>
        <strong className="ctx-card-headline">{item.headline}</strong>
        <span className="ctx-card-meta">{item.meta_label}</span>
      </div>
      <p className="ctx-card-detail">{item.detail}</p>
    </div>
  );
}

export function ContextualVideoOverlay({
  enabled,
  feed,
  loading = false,
  currentTime,
  videoWidth,
  videoHeight,
  stageWidth,
  stageHeight,
  renderedVideoWidth,
  bottomClearancePx = 14,
  compact = false,
}: ContextualVideoOverlayProps) {
  const effectiveW = videoWidth > 0 ? videoWidth : (feed?.width ?? 16);
  const effectiveH = videoHeight > 0 ? videoHeight : (feed?.height ?? 9);

  const geometry = useMemo(
    () =>
      resolveOverlayLayoutGeometry({
        videoWidth: effectiveW,
        videoHeight: effectiveH,
        stageWidth,
        stageHeight,
        renderedVideoWidth,
        minGutterPx: compact ? 112 : 136,
      }),
    [effectiveW, effectiveH, stageWidth, stageHeight, renderedVideoWidth, compact],
  );

  const synced = useMemo(
    () =>
      selectSynchronizedContextualWindow(
        feed?.items ?? [],
        feed?.snapshots ?? [],
        currentTime,
        {
          maxVisiblePerRail: compact ? 4 : 6,
          maxVisibleLandscape: compact ? 2 : 3,
        },
      ),
    [feed?.items, feed?.snapshots, currentTime, compact],
  );

  if (!enabled) return null;
  if (!feed && !loading) return null;

  const snap = synced.activeSnapshot;
  const liveSummary = loading
    ? 'Loading video context…'
    : snap
      ? snap.summary
      : feed && feed.total_items > 0
        ? 'Press play to view live scene insights'
        : 'No analysis entries recorded for this video';

  // -------------------------------------------------------------------------
  // MODE 1: PORTRAIT VIDEOS — LEFT & RIGHT EMPTY BLACK SPACE LIVESTREAM RAILS
  // -------------------------------------------------------------------------
  if (geometry.mode === 'portrait-side-rails') {
    const railStyle = { width: `${geometry.sideGutterPx}px` };

    return (
      <div
        className={`ctx-overlay-layer is-portrait-rails ${compact ? 'is-compact' : ''}`}
        aria-live="polite"
        aria-label="Contextual video information overlay"
      >
        {/* LEFT EMPTY BLACK SPACE: Bottom-to-Top Live Scene Commentary */}
        <div className="ctx-rail ctx-rail-left" style={railStyle}>
          <div className="ctx-rail-header">
            <Sparkles size={12} />
            <span>Scene Activity</span>
          </div>
          <div className="ctx-rail-scroll-mask">
            <div className="ctx-rail-feed">
              {synced.leftItems.length === 0 ? (
                <div className="ctx-empty-hint">
                  <span>{formatOverlayTime(currentTime)}</span> · Listening for activity…
                </div>
              ) : (
                synced.leftItems.map((item) => (
                  <ContextualCommentCard
                    key={item.id}
                    item={item}
                    isLatest={item.id === synced.latestItemId}
                    compact={compact}
                  />
                ))
              )}
            </div>
          </div>
        </div>

        {/* RIGHT EMPTY BLACK SPACE: Live Status Chip + Bottom-to-Top Highlights, Plates & Alerts */}
        <div className="ctx-rail ctx-rail-right" style={railStyle}>
          <div className={`ctx-live-chip ${snap?.hazard_active ? 'is-hazard' : ''}`}>
            <span className="ctx-live-dot" aria-hidden="true" />
            <div className="ctx-live-chip-copy">
              <div className="ctx-live-chip-row">
                <strong>At {formatOverlayTime(currentTime)}</strong>
                {snap ? <small>Frame {snap.frame}</small> : null}
              </div>
              <span>{liveSummary}</span>
              {snap && snap.active_plates.length > 0 ? (
                <div className="ctx-live-plates">
                  {snap.active_plates.map((pl) => (
                    <code key={pl}>{pl}</code>
                  ))}
                </div>
              ) : null}
            </div>
          </div>

          <div className="ctx-rail-scroll-mask">
            <div className="ctx-rail-feed">
              {synced.rightItems.length === 0 ? (
                <div className="ctx-empty-hint">
                  Highlights, alerts &amp; plates appear here as playback reaches them.
                </div>
              ) : (
                synced.rightItems.map((item) => (
                  <ContextualCommentCard
                    key={item.id}
                    item={item}
                    isLatest={item.id === synced.latestItemId}
                    compact={compact}
                  />
                ))
              )}
            </div>
          </div>
        </div>
      </div>
    );
  }

  // -------------------------------------------------------------------------
  // MODE 2: LANDSCAPE VIDEOS — NON-OBSTRUCTIVE TRANSLUCENT OVERLAY
  // Never changes video dimensions and keeps the central frame completely clear.
  // -------------------------------------------------------------------------
  return (
    <div
      className={`ctx-overlay-layer is-landscape-overlay ${compact ? 'is-compact' : ''}`}
      aria-live="polite"
      aria-label="Contextual video information overlay"
    >
      {/* Top-Left Compact Live Status Pill */}
      <div className={`ctx-landscape-status ${snap?.hazard_active ? 'is-hazard' : ''}`}>
        <span className="ctx-live-dot" aria-hidden="true" />
        <strong>{formatOverlayTime(currentTime)}</strong>
        <span className="ctx-landscape-sep">·</span>
        <span className="ctx-landscape-summary">{liveSummary}</span>
        {snap && snap.active_plates.length > 0 ? (
          <code className="ctx-landscape-plate">{snap.active_plates[0]}</code>
        ) : null}
      </div>

      {/* Bottom-Left Slim Rising Narrative Feed (Above Controls, Zero Center Obstruction) */}
      {synced.visibleItems.length > 0 ? (
        <div
          className="ctx-landscape-feed-wrap"
          style={{ bottom: `${bottomClearancePx}px` }}
        >
          <div className="ctx-landscape-feed">
            {synced.visibleItems.map((item) => (
              <ContextualCommentCard
                key={item.id}
                item={item}
                isLatest={item.id === synced.latestItemId}
                compact={true}
              />
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}
