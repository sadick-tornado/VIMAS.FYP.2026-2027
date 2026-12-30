import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from 'react';
import {
  applyLocaleToDocument,
  LANGUAGE_CHANGED_EVENT,
  loadSavedLocale,
  persistLocale,
  pickLocalized,
  translateText,
  type Locale,
} from '../services/i18n';

interface I18nContextValue {
  locale: Locale;
  setLocale: (next: Locale) => void;
  toggleLocale: () => void;
  t: (englishText: string) => string;
  tx: (enText: string, swText: string) => string;
}

const I18nContext = createContext<I18nContextValue>({
  locale: 'en',
  setLocale: () => {},
  toggleLocale: () => {},
  t: (text) => text,
  tx: (enText) => enText,
});

// Safe whole-system DOM phrase translator backed by WeakMap originals so
// switching EN <-> SW is 100% lossless, reversible, and React-safe.
const originalTextMap = new WeakMap<Text, string>();
const originalAttrMap = new WeakMap<Element, Record<string, string>>();
const SKIP_TAGS = new Set(['SCRIPT', 'STYLE', 'CODE', 'PRE', 'NOSCRIPT', 'SVG', 'PATH']);
const TRANSLATABLE_ATTRS = ['placeholder', 'title', 'aria-label'] as const;

function shouldSkipElement(el: Element | null): boolean {
  let cursor: Element | null = el;
  while (cursor) {
    if (SKIP_TAGS.has(cursor.tagName)) return true;
    if (cursor.getAttribute('data-no-translate') === 'true') return true;
    cursor = cursor.parentElement;
  }
  return false;
}

function processNodeTree(root: Node, locale: Locale): void {
  if (typeof document === 'undefined') return;

  // Translate element attributes (placeholder, title, aria-label)
  const applyElementAttrs = (el: Element) => {
    if (shouldSkipElement(el)) return;
    let stored = originalAttrMap.get(el);
    for (const attr of TRANSLATABLE_ATTRS) {
      const currentVal = el.getAttribute(attr);
      if (currentVal === null) continue;
      if (locale === 'sw') {
        if (!stored) {
          stored = {};
          originalAttrMap.set(el, stored);
        }
        const sourceEn = stored[attr] ?? currentVal;
        const translated = translateText(sourceEn, 'sw');
        if (translated !== sourceEn) {
          stored[attr] = sourceEn;
          if (currentVal !== translated) {
            el.setAttribute(attr, translated);
          }
        }
      } else if (stored && stored[attr] !== undefined) {
        if (currentVal !== stored[attr]) {
          el.setAttribute(attr, stored[attr]);
        }
        delete stored[attr];
      }
    }
  };

  if (root.nodeType === Node.ELEMENT_NODE) {
    applyElementAttrs(root as Element);
    const elements = (root as Element).querySelectorAll('*');
    for (let i = 0; i < elements.length; i += 1) {
      applyElementAttrs(elements[i]);
    }
  }

  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let node = walker.nextNode() as Text | null;
  while (node) {
    const parent = node.parentElement;
    if (parent && !shouldSkipElement(parent)) {
      const current = node.nodeValue ?? '';
      if (locale === 'sw') {
        const savedEn = originalTextMap.get(node);
        // If React updated the text node to a new English string, track the new original
        const isKnownTranslated = savedEn !== undefined && translateText(savedEn, 'sw') === current;
        const sourceEn = isKnownTranslated ? savedEn : current;
        const translated = translateText(sourceEn, 'sw');
        if (translated !== sourceEn) {
          originalTextMap.set(node, sourceEn);
          if (current !== translated) {
            node.nodeValue = translated;
          }
        }
      } else {
        const savedEn = originalTextMap.get(node);
        if (savedEn !== undefined) {
          if (current !== savedEn) {
            node.nodeValue = savedEn;
          }
          originalTextMap.delete(node);
        }
      }
    }
    node = walker.nextNode() as Text | null;
  }
}

export function I18nProvider({ children }: { children: ReactNode }) {
  const [locale, setLocaleState] = useState<Locale>(loadSavedLocale);

  const setLocale = useCallback((next: Locale) => {
    setLocaleState(next);
    persistLocale(next);
    applyLocaleToDocument(next);
  }, []);

  const toggleLocale = useCallback(() => {
    setLocale(locale === 'en' ? 'sw' : 'en');
  }, [locale, setLocale]);

  useEffect(() => {
    applyLocaleToDocument(locale);
  }, [locale]);

  // Keep synced if language is changed outside React context
  useEffect(() => {
    const onChanged = (event: Event) => {
      const next = (event as CustomEvent<{ locale?: Locale }>).detail?.locale;
      if (next === 'en' || next === 'sw') {
        setLocaleState(next);
      }
    };
    window.addEventListener(LANGUAGE_CHANGED_EVENT, onChanged);
    return () => window.removeEventListener(LANGUAGE_CHANGED_EVENT, onChanged);
  }, []);

  // Whole-system live DOM phrase translator (covers all 18 views + modal portals)
  useEffect(() => {
    if (typeof document === 'undefined' || !document.body) return;

    let rafId: number | null = null;
    let applying = false;

    const runPass = () => {
      rafId = null;
      if (!document.body) return;
      applying = true;
      try {
        processNodeTree(document.body, locale);
      } finally {
        applying = false;
      }
    };

    runPass();

    if (locale !== 'sw') {
      return;
    }

    const observer = new MutationObserver(() => {
      if (applying || rafId !== null) return;
      rafId = window.requestAnimationFrame(runPass);
    });

    observer.observe(document.body, {
      subtree: true,
      childList: true,
      characterData: true,
    });

    return () => {
      observer.disconnect();
      if (rafId !== null) {
        window.cancelAnimationFrame(rafId);
      }
    };
  }, [locale]);

  const t = useCallback((englishText: string) => translateText(englishText, locale), [locale]);
  const tx = useCallback(
    (enText: string, swText: string) => pickLocalized(enText, swText, locale),
    [locale],
  );

  return (
    <I18nContext.Provider value={{ locale, setLocale, toggleLocale, t, tx }}>
      {children}
    </I18nContext.Provider>
  );
}

export function useI18n() {
  return useContext(I18nContext);
}
