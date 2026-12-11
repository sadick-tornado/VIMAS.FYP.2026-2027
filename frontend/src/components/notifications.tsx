import { useEffect, useState } from 'react';
import { Check, Info, X } from 'lucide-react';

export type NotificationKind = 'info' | 'error' | 'success';

export interface NotificationItem {
  id: number;
  message: string;
  kind: NotificationKind;
  createdAt: number;
}

const notificationEvent = 'vimas:notification';
const notificationDuration = 6000;
let nextNotificationId = 0;
let lastNotificationKey = '';
let lastNotificationAt = 0;

export function notify(
  message: string,
  kind: NotificationKind = 'info',
): void {
  const text = message.trim();
  if (!text || typeof window === 'undefined') return;

  const now = Date.now();
  const key = `${kind}:${text}`;
  if (key === lastNotificationKey && now - lastNotificationAt < 500) {
    return;
  }
  lastNotificationKey = key;
  lastNotificationAt = now;

  const notification: NotificationItem = {
    id: ++nextNotificationId,
    message: text,
    kind,
    createdAt: now,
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
    Math.ceil(notificationDuration / 1000),
  );
  const Icon = notification.kind === 'success'
    ? Check
    : notification.kind === 'info'
      ? Info
      : X;

  useEffect(() => {
    const updateCountdown = () => {
      const remaining = notificationDuration - (Date.now() - notification.createdAt);
      if (remaining <= 0) {
        onClose(notification.id);
        return;
      }
      setSecondsLeft(Math.ceil(remaining / 1000));
    };

    const timer = window.setInterval(updateCountdown, 200);
    return () => window.clearInterval(timer);
  }, [notification.createdAt, notification.id, onClose]);

  return (
    <article
      className={`toast-card toast-${notification.kind}`}
      role={notification.kind === 'error' ? 'alert' : 'status'}
      aria-live={notification.kind === 'error' ? 'assertive' : 'polite'}
    >
      <span className="toast-icon" aria-hidden="true">
        <Icon size={16} />
      </span>
      <p className="toast-message">{notification.message}</p>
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
        style={{ animationDuration: `${notificationDuration}ms` }}
      />
    </article>
  );
}

export function NotificationViewport() {
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);

  useEffect(() => {
    const receiveNotification = (event: Event) => {
      const notification = (event as CustomEvent<NotificationItem>).detail;
      setNotifications(current => [notification, ...current]);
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
