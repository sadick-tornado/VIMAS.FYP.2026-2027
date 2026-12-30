import { Globe } from 'lucide-react';
import { SUPPORTED_LANGUAGES, type Locale } from '../services/i18n';
import { useI18n } from './I18nProvider';

interface LanguageSwitcherProps {
  /** 'pill' for Topbar and Login utilities; 'segmented' for Account Preferences. */
  variant?: 'pill' | 'segmented';
}

export function LanguageSwitcher({ variant = 'pill' }: LanguageSwitcherProps) {
  const { locale, setLocale, tx } = useI18n();

  const handleSelect = (code: Locale) => {
    if (code !== locale) {
      setLocale(code);
    }
  };

  if (variant === 'segmented') {
    return (
      <div
        className="hci-segmented lang-switcher-segmented"
        role="group"
        aria-label={tx('Display language', 'Lugha ya mfumo')}
        data-no-translate="true"
      >
        {SUPPORTED_LANGUAGES.map((lang) => (
          <button
            key={lang.code}
            type="button"
            className={`hci-segment-btn ${locale === lang.code ? 'is-active' : ''}`}
            aria-pressed={locale === lang.code}
            onClick={() => handleSelect(lang.code)}
          >
            {lang.nativeLabel} ({lang.shortLabel})
          </button>
        ))}
      </div>
    );
  }

  return (
    <div
      className="lang-switcher"
      role="group"
      aria-label={tx('Switch language: English or Kiswahili', 'Badilisha lugha: Kiingereza au Kiswahili')}
      title={tx('Switch language (English / Kiswahili)', 'Badilisha lugha (Kiingereza / Kiswahili)')}
      data-no-translate="true"
    >
      <Globe size={14} className="lang-switcher-icon" aria-hidden="true" />
      {SUPPORTED_LANGUAGES.map((lang) => {
        const active = locale === lang.code;
        return (
          <button
            key={lang.code}
            type="button"
            className={`lang-switcher-btn ${active ? 'is-active' : ''}`}
            aria-pressed={active}
            aria-label={lang.nativeLabel}
            onClick={() => handleSelect(lang.code)}
          >
            {lang.shortLabel}
          </button>
        );
      })}
    </div>
  );
}
