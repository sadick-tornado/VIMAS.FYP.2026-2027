import { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  ArrowLeft,
  BookOpen,
  ChevronRight,
  HelpCircle,
  Keyboard,
  LifeBuoy,
  Search,
  Sparkles,
  X,
} from 'lucide-react';
import type { PageKey } from './ui';
import {
  getHelpTopicById,
  getRecommendedGuideForPage,
  searchHelpTopics,
  type HelpDrawerTab,
  type HelpTopic,
} from '../services/helpTopics';
import { DESKTOP_SHORTCUTS } from '../services/shortcuts';
import { useI18n } from './I18nProvider';

interface HelpDrawerProps {
  open: boolean;
  onClose: () => void;
  currentPage: PageKey;
  initialTab?: HelpDrawerTab;
  initialTopicId?: string | null;
}

export function HelpDrawer({
  open,
  onClose,
  currentPage,
  initialTab = 'guide',
  initialTopicId = null,
}: HelpDrawerProps) {
  const { locale } = useI18n();
  const [activeTab, setActiveTab] = useState<HelpDrawerTab>(initialTab);
  const [selectedTopicId, setSelectedTopicId] = useState<string | null>(initialTopicId);
  const [query, setQuery] = useState('');
  const searchRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) return;
    setActiveTab(initialTab);
    setSelectedTopicId(initialTopicId ?? null);
    setQuery('');
    const frame = window.requestAnimationFrame(() => {
      searchRef.current?.focus();
    });
    return () => window.cancelAnimationFrame(frame);
  }, [initialTab, initialTopicId, open]);

  useEffect(() => {
    if (!open) return;
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [onClose, open]);

  const recommended = useMemo(
    () => getRecommendedGuideForPage(currentPage, locale),
    [currentPage, locale],
  );

  const selectedTopic: HelpTopic | undefined = selectedTopicId
    ? getHelpTopicById(selectedTopicId, locale)
    : undefined;

  const visibleTopics = useMemo(() => {
    if (activeTab === 'shortcuts') return [];
    return searchHelpTopics(query, activeTab, locale);
  }, [activeTab, locale, query]);

  const shortcutCategories = useMemo(() => {
    const groups: Record<string, typeof DESKTOP_SHORTCUTS> = {
      Workspace: [],
      Navigation: [],
      Editing: [],
    };
    const trimmed = query.trim().toLowerCase();
    for (const item of DESKTOP_SHORTCUTS) {
      if (
        trimmed &&
        !`${item.label} ${item.keys.join(' ')} ${item.category}`.toLowerCase().includes(trimmed)
      ) {
        continue;
      }
      groups[item.category].push(item);
    }
    return groups;
  }, [query]);

  if (!open) {
    return null;
  }

  return createPortal(
    <div
      className="help-drawer-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) {
          onClose();
        }
      }}
    >
      <aside
        className="help-drawer"
        role="dialog"
        aria-modal="true"
        aria-label="VIMAS Help and Troubleshooting"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="help-drawer-header">
          <div className="help-drawer-title-group">
            <span className="help-drawer-eyebrow">IN-APP SUPPORT</span>
            <h2>Help &amp; Troubleshooting</h2>
          </div>
          <button
            type="button"
            className="icon-button"
            onClick={onClose}
            aria-label="Close help drawer"
            title="Close (Esc)"
          >
            <X size={18} />
          </button>
        </div>

        {/* Two-Mode Help switcher (Help? Guides vs Help! Troubleshooting + Shortcuts) */}
        <div className="help-mode-tabs" role="tablist" aria-label="Help modes">
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'guide'}
            className={`help-mode-tab ${activeTab === 'guide' ? 'is-active' : ''}`}
            onClick={() => {
              setActiveTab('guide');
              setSelectedTopicId(null);
            }}
          >
            <BookOpen size={15} />
            <span>Help? Guides</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'troubleshoot'}
            className={`help-mode-tab ${activeTab === 'troubleshoot' ? 'is-active' : ''}`}
            onClick={() => {
              setActiveTab('troubleshoot');
              setSelectedTopicId(null);
            }}
          >
            <LifeBuoy size={15} />
            <span>Help! Fix Issues</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'shortcuts'}
            className={`help-mode-tab ${activeTab === 'shortcuts' ? 'is-active' : ''}`}
            onClick={() => {
              setActiveTab('shortcuts');
              setSelectedTopicId(null);
            }}
          >
            <Keyboard size={15} />
            <span>Shortcuts</span>
          </button>
        </div>

        {/* Search input */}
        <div className="help-search-wrap">
          <Search size={16} aria-hidden="true" />
          <input
            ref={searchRef}
            type="search"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              if (selectedTopicId) setSelectedTopicId(null);
            }}
            placeholder={
              activeTab === 'troubleshoot'
                ? 'Search errors, offline API, camera streams, 409...'
                : activeTab === 'shortcuts'
                  ? 'Filter keyboard shortcuts...'
                  : 'Search guides (e.g., zones, cases, video analysis)...'
            }
            aria-label="Search help topics"
          />
        </div>

        <div className="help-drawer-body">
          {/* Selected Topic Detail View with Orientation Breadcrumb */}
          {selectedTopic ? (
            <div className="help-topic-detail">
              <div className="help-breadcrumb">
                <button
                  type="button"
                  className="help-back-btn"
                  onClick={() => setSelectedTopicId(null)}
                >
                  <ArrowLeft size={15} />
                  <span>
                    {selectedTopic.mode === 'guide' ? 'Help? Guides' : 'Help! Troubleshooting'}
                  </span>
                </button>
                <ChevronRight size={14} aria-hidden="true" />
                <span className="help-breadcrumb-current">{selectedTopic.title}</span>
              </div>

              <div className="help-topic-card-full">
                <span className={`help-topic-pill mode-${selectedTopic.mode}`}>
                  {selectedTopic.mode === 'guide' ? (
                    <>
                      <HelpCircle size={13} /> Task Guide (Help?)
                    </>
                  ) : (
                    <>
                      <LifeBuoy size={13} /> Recovery Playbook (Help!)
                    </>
                  )}
                </span>
                <h3>{selectedTopic.title}</h3>
                <p className="help-topic-summary">{selectedTopic.summary}</p>

                <ol className="help-steps-list">
                  {selectedTopic.steps.map((step, index) => (
                    <li key={index}>
                      <span className="help-step-num">{index + 1}</span>
                      <span>{step}</span>
                    </li>
                  ))}
                </ol>

                {selectedTopic.tips && selectedTopic.tips.length > 0 && (
                  <div className="help-tip-box">
                    <Sparkles size={15} aria-hidden="true" />
                    <div>
                      <strong>Good to know</strong>
                      {selectedTopic.tips.map((tip, index) => (
                        <p key={index}>{tip}</p>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </div>
          ) : activeTab === 'shortcuts' ? (
            <div className="help-shortcuts-list">
              {Object.entries(shortcutCategories).map(([category, list]) => {
                if (list.length === 0) return null;
                return (
                  <section key={category} className="help-shortcut-section">
                    <h4>{category}</h4>
                    <div className="help-shortcut-rows">
                      {list.map((entry) => (
                        <div key={entry.id} className="help-shortcut-row">
                          <span>{entry.label}</span>
                          <span className="kbd-group">
                            {entry.keys.map((key) => (
                              <kbd key={key} className="kbd-chip">{key}</kbd>
                            ))}
                          </span>
                        </div>
                      ))}
                    </div>
                  </section>
                );
              })}
            </div>
          ) : (
            <div className="help-topic-list">
              {/* Context-aware recommendation for current screen */}
              {activeTab === 'guide' && !query.trim() && (
                <button
                  type="button"
                  className="help-recommended-card"
                  onClick={() => setSelectedTopicId(recommended.id)}
                >
                  <span className="help-recommended-badge">
                    <Sparkles size={13} /> Recommended for this screen
                  </span>
                  <strong>{recommended.title}</strong>
                  <p>{recommended.summary}</p>
                </button>
              )}

              {visibleTopics.length === 0 ? (
                <div className="help-empty-state">
                  No help articles matched “{query}”. Try switching between <b>Help? Guides</b> and <b>Help! Fix Issues</b>.
                </div>
              ) : (
                visibleTopics.map((topic) => (
                  <button
                    key={topic.id}
                    type="button"
                    className="help-topic-row"
                    onClick={() => setSelectedTopicId(topic.id)}
                  >
                    <div className="help-topic-row-copy">
                      <strong>{topic.title}</strong>
                      <p>{topic.summary}</p>
                    </div>
                    <ChevronRight size={16} aria-hidden="true" />
                  </button>
                ))
              )}
            </div>
          )}
        </div>

        <div className="help-drawer-footer">
          <span>Press <kbd className="kbd-chip">Shift</kbd> + <kbd className="kbd-chip">?</kbd> anytime to open Help</span>
          <span>Press <kbd className="kbd-chip">Ctrl</kbd> + <kbd className="kbd-chip">K</kbd> for Quick Commands</span>
        </div>
      </aside>
    </div>,
    document.body,
  );
}
