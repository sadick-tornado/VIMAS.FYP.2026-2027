import { useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Info,
  LifeBuoy,
  OctagonAlert,
  X,
} from 'lucide-react';
import { playAudioCue } from '../services/audioFeedback';
import { humanizeError } from '../services/errorMessages';
import { openHelpDrawer } from '../services/helpTopics';

export type NotificationKind = 'info' | 'error' | 'success' | 'warn';

export interface NotifyOptions {
  hint?: string;
  actionLabel?: string;
  onAction?: () => void;
  helpTopicId?: string;
  durationMs?: number;
  silent?: boolean;
}

export interface NotificationItem {
  id: number;
  message: string;
  hint?: string;
  kind: NotificationKind;
  createdAt: number;
  durationMs: number;
  actionLabel?: string;
  onAction?: () => void;
  helpTopicId?: string;
}

const notificationEvent = 'vimas:notification';
const DEFAULT_DURATION_MS = 6000;
const ACTIONABLE_DURATION_MS = 8500;

let nextNotificationId = 0;
let lastNotificationKey = '';
let lastNotificationAt = 0;

export function notify(
  message: string,
  kind: NotificationKind = 'info',
  options?: NotifyOptions,
): void {
  const rawText = message.trim();
  if (!rawText || typeof window === 'undefined') return;

  let displayMessage = rawText;
  let displayHint = options?.hint;
  let helpTopicId = options?.helpTopicId;

  if (kind === 'error') {
    const humanized = humanizeError(rawText);
    displayMessage = humanized.message;
    displayHint = displayHint ?? humanized.hint;
    helpTopicId = helpTopicId ?? humanized.helpTopicId;
  }

  const now = Date.now();
  const key = `${kind}:${displayMessage}`;
  if (key === lastNotificationKey && now - lastNotificationAt < 500) {
    return;
  }
  lastNotificationKey = key;
  lastNotificationAt = now;

  const durationMs =
    options?.durationMs ??
    (options?.actionLabel || kind === 'error' ? ACTIONABLE_DURATION_MS : DEFAULT_DURATION_MS);

  if (!options?.silent) {
    if (kind === 'error') {
      playAudioCue('errorCue');
    }
  }

  const notification: NotificationItem = {
    id: ++nextNotificationId,
    message: displayMessage,
    hint: displayHint,
    kind,
    createdAt: now,
    durationMs,
    actionLabel: options?.actionLabel,
    onAction: options?.onAction,
    helpTopicId,
  };
  window.dispatchEvent(new CustomEvent(notificationEvent, { detail: notification }));
}

function NotificationCard({
  notification,
  onClose,
}: {
  notification: NotificationItem;
  onClose: (id: number) => void;
}) {
  const [secondsLeft, setSecondsLeft] = useState(
    Math.ceil(notification.durationMs / 1000),
  );
  const Icon =
    notification.kind === 'success'
      ? CheckCircle2
      : notification.kind === 'warn'
        ? AlertTriangle
        : notification.kind === 'info'
          ? Info
          : OctagonAlert;

  useEffect(() => {
    const updateCountdown = () => {
      const remaining = notification.durationMs - (Date.now() - notification.createdAt);
      if (remaining <= 0) {
        onClose(notification.id);
        return;
      }
      setSecondsLeft(Math.ceil(remaining / 1000));
    };

    const timer = window.setInterval(updateCountdown, 200);
    return () => window.clearInterval(timer);
  }, [notification.createdAt, notification.durationMs, notification.id, onClose]);

  const handleAction = () => {
    notification.onAction?.();
    onClose(notification.id);
  };

  const handleTroubleshoot = () => {
    openHelpDrawer({
      tab: 'troubleshoot',
      topicId: notification.helpTopicId,
    });
    onClose(notification.id);
  };

  return (
    <article
      className={`toast-card toast-${notification.kind}`}
      role={notification.kind === 'error' ? 'alert' : 'status'}
      aria-live={notification.kind === 'error' ? 'assertive' : 'polite'}
    >
      <span className="toast-icon" aria-hidden="true">
        <Icon size={17} />
      </span>
      <div className="toast-body">
        <p className="toast-message">{notification.message}</p>
        {notification.hint && (
          <p className="toast-hint">{notification.hint}</p>
        )}
        {(notification.actionLabel || notification.helpTopicId) && (
          <div className="toast-actions">
            {notification.actionLabel && notification.onAction && (
              <button
                type="button"
                className="toast-action-btn"
                onClick={handleAction}
              >
                {notification.actionLabel}
              </button>
            )}
            {notification.helpTopicId && (
              <button
                type="button"
                className="toast-troubleshoot-btn"
                onClick={handleTroubleshoot}
              >
                <LifeBuoy size={13} aria-hidden="true" />
                <span>Troubleshoot</span>
              </button>
            )}
          </div>
        )}
      </div>
      <span className="toast-countdown" aria-label={`${secondsLeft} seconds remaining`}>
        {secondsLeft}s
      </span>
      <button
        type="button"
        className="toast-close"
        aria-label="Dismiss notification"
        onClick={() => onClose(notification.id)}
      >
        <X size={15} />
      </button>
      <span
        className="toast-progress"
        style={{ animationDuration: `${notification.durationMs}ms` }}
      />
    </article>
  );
}

export function NotificationViewport() {
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);

  useEffect(() => {
    const receiveNotification = (event: Event) => {
      const notification = (event as CustomEvent<NotificationItem>).detail;
      setNotifications(current => [notification, ...current].slice(0, 5));
    };

    window.addEventListener(notificationEvent, receiveNotification);
    return () => window.removeEventListener(notificationEvent, receiveNotification);
  }, []);

  const closeNotification = (id: number) => {
    setNotifications(current => current.filter(item => item.id !== id));
  };

  return (
    <div className="toast-viewport" aria-label="Notifications">
      {notifications.map(notification => (
        <NotificationCard
          key={notification.id}
          notification={notification}
          onClose={closeNotification}
        />
      ))}
    </div>
  );
}
