import { useEffect, useRef, useState } from 'react';
import {
  Aperture,
  ChevronLeft,
  ChevronRight,
  Pause,
  Play,
} from 'lucide-react';
import {
  LOGIN_CAROUSEL_INTERVAL_MS,
  LOGIN_STORY_SLIDES,
  computeCircularCountdown,
  getAssetByKey,
  nextSlideIndex,
  prevSlideIndex,
  shouldAutoAdvanceCarousel,
  type LoginStorySlide,
} from '../services/visualAssets';
import { VimasImage } from './VimasImage';

interface LoginVisualCarouselProps {
  slides?: LoginStorySlide[];
  intervalMs?: number;
}

function readReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false;
  }
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

const TIMER_RADIUS = 18;

export function LoginVisualCarousel({
  slides = LOGIN_STORY_SLIDES,
  intervalMs = LOGIN_CAROUSEL_INTERVAL_MS,
}: LoginVisualCarouselProps) {
  const [activeIndex, setActiveIndex] = useState(0);
  const [hoverOrFocusPaused, setHoverOrFocusPaused] = useState(false);
  const [manualPaused, setManualPaused] = useState(false);
  const [prefersReducedMotion, setPrefersReducedMotion] = useState<boolean>(readReducedMotion);
  const [elapsedMs, setElapsedMs] = useState(0);
  const [failedVideos, setFailedVideos] = useState<Record<string, boolean>>({});

  const videoRefs = useRef<Record<string, HTMLVideoElement | null>>({});
  const fallbackClockRef = useRef<number>(0);

  // Track OS / browser reduced-motion preference dynamically.
  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      return;
    }
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    const onChange = (event: MediaQueryListEvent) => {
      setPrefersReducedMotion(event.matches);
    };
    setPrefersReducedMotion(mq.matches);
    if (typeof mq.addEventListener === 'function') {
      mq.addEventListener('change', onChange);
      return () => mq.removeEventListener('change', onChange);
    }
    return undefined;
  }, []);

  const safeIndex = activeIndex < slides.length ? activeIndex : 0;
  const activeSlide = slides[safeIndex];
  const slideDurationMs = (activeSlide?.durationSec ?? intervalMs / 1000) * 1000;
  const isPaused = hoverOrFocusPaused || manualPaused;
  const autoAdvance = shouldAutoAdvanceCarousel(
    prefersReducedMotion,
    isPaused,
    slides.length,
  );
  const useVideoForActive = Boolean(
    activeSlide && !prefersReducedMotion && !failedVideos[activeSlide.id],
  );

  // Reset elapsed timer & rewind video cleanly when switching slides.
  useEffect(() => {
    setElapsedMs(0);
    fallbackClockRef.current = 0;

    for (const slide of slides) {
      const el = videoRefs.current[slide.id];
      if (!el) continue;
      if (slide.id !== activeSlide?.id) {
        el.pause();
        if (el.currentTime > 0.05) {
          try {
            el.currentTime = 0;
          } catch {
            // Ignore seek before metadata ready
          }
        }
      }
    }

    if (activeSlide && useVideoForActive) {
      const currentEl = videoRefs.current[activeSlide.id];
      if (currentEl) {
        try {
          currentEl.currentTime = 0;
        } catch {
          // Ignore seek before metadata ready
        }
        if (!isPaused) {
          void currentEl.play().catch(() => {
            // Browser autoplay restriction: fallback timer still drives progression cleanly
          });
        }
      }
    }
  }, [activeSlide?.id, slides, useVideoForActive]);

  // Play / pause active video cleanly without resetting its timestamp.
  useEffect(() => {
    if (!activeSlide || !useVideoForActive) return;
    const currentEl = videoRefs.current[activeSlide.id];
    if (!currentEl) return;
    if (isPaused || prefersReducedMotion) {
      currentEl.pause();
    } else {
      void currentEl.play().catch(() => {
        // Fallback timer continues cleanly if play promise rejects
      });
    }
  }, [activeSlide?.id, isPaused, prefersReducedMotion, useVideoForActive]);

  // Smooth circular countdown loop synced to active video currentTime (or monotonic clock fallback).
  useEffect(() => {
    if (!autoAdvance || !activeSlide) {
      return;
    }

    let rafId = 0;
    let lastTs = performance.now();

    const tick = (now: number) => {
      const dt = Math.min(250, Math.max(0, now - lastTs));
      lastTs = now;

      const el = useVideoForActive ? videoRefs.current[activeSlide.id] : null;
      const videoPlaying =
        el !== null &&
        !el.paused &&
        !el.ended &&
        el.readyState >= 2 &&
        Number.isFinite(el.duration) &&
        el.duration > 0;

      let nextElapsed: number;
      if (videoPlaying && el) {
        const durMs = el.duration * 1000;
        nextElapsed = Math.min(durMs, el.currentTime * 1000);
        fallbackClockRef.current = nextElapsed;
      } else {
        fallbackClockRef.current += dt;
        nextElapsed = fallbackClockRef.current;
      }

      if (nextElapsed >= slideDurationMs) {
        setActiveIndex((current) => nextSlideIndex(current, slides.length));
        return;
      }

      setElapsedMs(nextElapsed);
      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [autoAdvance, activeSlide?.id, slideDurationMs, slides.length, useVideoForActive]);

  const upcomingIndex = nextSlideIndex(safeIndex, slides.length);
  const previousIndex = prevSlideIndex(safeIndex, slides.length);
  const countdown = computeCircularCountdown(elapsedMs, slideDurationMs, TIMER_RADIUS);

  return (
    <section
      className={`login-story-panel ${prefersReducedMotion ? 'is-reduced-motion' : ''}`}
      aria-label="VIMAS live detection and alert showcase"
      aria-roledescription="carousel"
      onMouseEnter={() => setHoverOrFocusPaused(true)}
      onMouseLeave={() => setHoverOrFocusPaused(false)}
      onFocus={() => setHoverOrFocusPaused(true)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
          setHoverOrFocusPaused(false);
        }
      }}
    >
      {/* Top brand bar + circular seconds countdown timer */}
      <div className="login-story-topbar">
        <div className="login-story-brand">
          <div className="brand-mark login-story-mark">
            <Aperture size={22} strokeWidth={2.2} />
          </div>
          <div className="login-story-brand-copy">
            <strong>VIMAS</strong>
            <span>VISION-BASED INTELLIGENT MONITORING &amp; ALERT SYSTEM</span>
          </div>
        </div>

        <div className="login-story-top-right">
          <span className="login-story-counter" aria-live="off">
            {String(safeIndex + 1).padStart(2, '0')} / {String(slides.length).padStart(2, '0')}
          </span>

          {slides.length > 1 && (
            <button
              type="button"
              className={`login-story-timer ${isPaused || prefersReducedMotion ? 'is-paused' : ''}`}
              onClick={() => setManualPaused((paused) => !paused)}
              aria-pressed={manualPaused}
              aria-label={
                isPaused || prefersReducedMotion
                  ? `Paused at ${countdown.remainingSec} seconds remaining`
                  : `Next clip in ${countdown.remainingSec} seconds`
              }
              title={manualPaused ? 'Resume preview' : 'Pause preview'}
            >
              <svg
                className="login-story-timer-svg"
                width="44"
                height="44"
                viewBox="0 0 44 44"
                aria-hidden="true"
              >
                <circle
                  className="login-story-timer-track"
                  cx="22"
                  cy="22"
                  r={TIMER_RADIUS}
                />
                <circle
                  className="login-story-timer-arc"
                  cx="22"
                  cy="22"
                  r={TIMER_RADIUS}
                  strokeDasharray={countdown.circumference}
                  strokeDashoffset={countdown.dashOffset}
                />
              </svg>
              <span className="login-story-timer-sec">
                {countdown.remainingSec}s
              </span>
            </button>
          )}
        </div>
      </div>

      {/* Motionless pure-opacity crossfade video stage */}
      <div className="login-story-stage">
        {slides.map((slide, idx) => {
          const isCurrent = idx === safeIndex;
          const shouldMount =
            idx === 0 ||
            isCurrent ||
            idx === upcomingIndex ||
            idx === previousIndex;
          if (!shouldMount) {
            return null;
          }
          const asset = getAssetByKey(slide.assetKey);
          const renderVideo = !prefersReducedMotion && !failedVideos[slide.id];
          return (
            <div
              key={slide.id}
              className={`login-story-slide ${isCurrent ? 'is-active' : ''}`}
              aria-hidden={!isCurrent}
            >
              {renderVideo ? (
                <video
                  ref={(node) => {
                    videoRefs.current[slide.id] = node;
                  }}
                  className="login-story-video"
                  src={slide.videoSrc}
                  poster={asset.src}
                  muted
                  playsInline
                  preload={isCurrent || idx === 0 ? 'auto' : 'metadata'}
                  onEnded={() => {
                    if (isCurrent && autoAdvance) {
                      setActiveIndex((curr) => nextSlideIndex(curr, slides.length));
                    }
                  }}
                  onError={() => {
                    setFailedVideos((prev) =>
                      prev[slide.id] ? prev : { ...prev, [slide.id]: true },
                    );
                  }}
                />
              ) : (
                <VimasImage
                  asset={asset}
                  priority={idx === 0}
                  imgClassName="login-story-img"
                  fallbackLabel={slide.title}
                />
              )}
            </div>
          );
        })}
        <div className="login-story-scrim" aria-hidden="true" />
      </div>

      {/* Real frontend UI caption overlay + restrained navigation controls */}
      <div className="login-story-overlay">
        {activeSlide && (
          <div key={activeSlide.id} className="login-story-caption login-caption-animate">
            <span className="login-story-eyebrow">{activeSlide.eyebrow}</span>
            <h1>{activeSlide.title}</h1>
            <p>{activeSlide.caption}</p>
          </div>
        )}

        <div className="login-story-controls">
          <div className="login-story-dots" role="tablist" aria-label="Choose detection showcase clip">
            {slides.map((slide, idx) => {
              const isCurrent = idx === safeIndex;
              return (
                <button
                  key={slide.id}
                  type="button"
                  role="tab"
                  aria-selected={isCurrent}
                  aria-label={`Show ${slide.title} (${idx + 1} of ${slides.length})`}
                  className={`login-story-dot ${isCurrent ? 'is-active' : ''}`}
                  onClick={() => setActiveIndex(idx)}
                />
              );
            })}
          </div>

          <div className="login-story-nav">
            <button
              type="button"
              className="login-story-ctrl-btn"
              aria-label="Previous clip"
              title="Previous clip"
              onClick={() => setActiveIndex((curr) => prevSlideIndex(curr, slides.length))}
            >
              <ChevronLeft size={16} />
            </button>
            {!prefersReducedMotion && (
              <button
                type="button"
                className="login-story-ctrl-btn"
                aria-label={manualPaused ? 'Resume preview' : 'Pause preview'}
                aria-pressed={manualPaused}
                title={manualPaused ? 'Resume preview' : 'Pause preview'}
                onClick={() => setManualPaused((paused) => !paused)}
              >
                {manualPaused ? <Play size={14} /> : <Pause size={14} />}
              </button>
            )}
            <button
              type="button"
              className="login-story-ctrl-btn"
              aria-label="Next clip"
              title="Next clip"
              onClick={() => setActiveIndex((curr) => nextSlideIndex(curr, slides.length))}
            >
              <ChevronRight size={16} />
            </button>
          </div>
        </div>

        <p className="login-story-footnote">
          Illustrative detection &amp; alert previews · Actual capabilities depend on configured cameras, active models, and rules.
        </p>
      </div>
    </section>
  );
}
