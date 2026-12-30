import test from 'node:test';
import assert from 'node:assert/strict';

import { humanizeError } from '../src/services/errorMessages.ts';
import {
  HELP_TOPICS,
  getHelpTopicById,
  getRecommendedGuideForPage,
  searchHelpTopics,
} from '../src/services/helpTopics.ts';
import {
  DESKTOP_SHORTCUTS,
  isEditableTarget,
  resolveGlobalShortcut,
} from '../src/services/shortcuts.ts';
import {
  loadSoundAlertsEnabled,
  playAudioCue,
} from '../src/services/audioFeedback.ts';
import {
  loadFontScale,
  loadHighContrast,
  nextFontScale,
} from '../src/services/accessibilityPrefs.ts';

const ALL_PAGE_KEYS = [
  'overview',
  'wall',
  'analytics',
  'tracks',
  'vehicles',
  'search',
  'reports',
  'health',
  'cases',
  'live',
  'analysis',
  'events',
  'cameras',
  'sites',
  'resources',
  'settings',
  'users',
  'security-logs',
  'auth',
] as const;

test('humanizeError converts network and HTTP errors into polite actionable guidance with valid helpTopicId', () => {
  const cases: Array<{ input: unknown; expectedTopic: string; mustNotMatch?: RegExp }> = [
    {
      input: Object.assign(new Error('Cannot reach the VIMAS API. Failed to fetch'), { status: 0 }),
      expectedTopic: 'troubleshoot-api-offline',
      mustNotMatch: /Failed to fetch/,
    },
    {
      input: Object.assign(new Error('Request failed (401)'), { status: 401 }),
      expectedTopic: 'troubleshoot-auth-permission',
      mustNotMatch: /Request failed/,
    },
    {
      input: Object.assign(new Error('Forbidden'), { status: 403 }),
      expectedTopic: 'troubleshoot-auth-permission',
    },
    {
      input: Object.assign(new Error('Case not found'), { status: 404 }),
      expectedTopic: 'troubleshoot-conflict-409',
    },
    {
      input: Object.assign(new Error('Version conflict'), { status: 409 }),
      expectedTopic: 'troubleshoot-conflict-409',
    },
    {
      input: Object.assign(new Error('name: Field required'), { status: 422 }),
      expectedTopic: 'troubleshoot-video-analysis',
    },
    {
      input: Object.assign(new Error('Request failed (500)'), { status: 500 }),
      expectedTopic: 'troubleshoot-api-offline',
      mustNotMatch: /Request failed \(500\)/,
    },
    {
      input: new Error('Traceback (most recent call last):\n  File "app.py", line 12'),
      expectedTopic: 'troubleshoot-api-offline',
      mustNotMatch: /Traceback/i,
    },
  ];

  for (const item of cases) {
    const res = humanizeError(item.input);
    assert.ok(res.message.length > 8, 'Expected non-empty polite message');
    assert.ok(res.hint.length > 8, 'Expected concrete recovery hint');
    assert.equal(res.helpTopicId, item.expectedTopic);
    assert.ok(getHelpTopicById(res.helpTopicId), `Missing help topic: ${res.helpTopicId}`);
    if (item.mustNotMatch) {
      assert.doesNotMatch(res.message, item.mustNotMatch);
    }
  }
});

test('humanizeError infers stream and model troubleshooting playbooks from domain keywords', () => {
  const streamErr = humanizeError(new Error('RTSP stream connection timed out'));
  assert.equal(streamErr.helpTopicId, 'troubleshoot-camera-stream');

  const modelErr = humanizeError(new Error('ONNX fire/smoke model weights not loaded'));
  assert.equal(modelErr.helpTopicId, 'troubleshoot-model-unavailable');
});

test('helpTopics provides complete Help? guides for every PageKey and 6 Help! recovery playbooks', () => {
  const guides = HELP_TOPICS.filter((t) => t.mode === 'guide');
  const playbooks = HELP_TOPICS.filter((t) => t.mode === 'troubleshoot');

  assert.equal(guides.length, 13);
  assert.equal(playbooks.length, 6);

  for (const topic of HELP_TOPICS) {
    assert.ok(topic.title.trim().length > 0);
    assert.ok(topic.summary.trim().length > 0);
    assert.ok(topic.steps.length >= 2, `Expected actionable steps in ${topic.id}`);
  }

  for (const page of ALL_PAGE_KEYS) {
    const rec = getRecommendedGuideForPage(page);
    assert.equal(rec.mode, 'guide');
    assert.ok(
      rec.relatedPages.includes(page),
      `Expected a dedicated Help? guide mapping for page "${page}"`,
    );
  }

  const rtspResults = searchHelpTopics('rtsp stream', 'troubleshoot');
  assert.ok(rtspResults.some((t) => t.id === 'troubleshoot-camera-stream'));

  const zoneResults = searchHelpTopics('polygon', 'guide');
  assert.ok(zoneResults.some((t) => t.id === 'guide-zone-analytics'));
});

test('shortcuts guards editable inputs while allowing Ctrl+K, Ctrl+S, and Alt+1..6 safely', () => {
  assert.equal(isEditableTarget({ tagName: 'INPUT' }), true);
  assert.equal(isEditableTarget({ tagName: 'TEXTAREA' }), true);
  assert.equal(isEditableTarget({ tagName: 'SELECT' }), true);
  assert.equal(isEditableTarget({ tagName: 'DIV', isContentEditable: true }), true);
  assert.equal(isEditableTarget({ tagName: 'DIV', getAttribute: () => 'textbox' }), true);
  assert.equal(isEditableTarget({ tagName: 'BUTTON' }), false);
  assert.equal(isEditableTarget(null), false);

  const inputTarget = { tagName: 'INPUT' };
  const bodyTarget = { tagName: 'BODY' };

  // Single-character shortcuts MUST NOT fire inside form fields
  assert.equal(
    resolveGlobalShortcut({
      key: '?',
      ctrlKey: false,
      metaKey: false,
      altKey: false,
      shiftKey: true,
      target: inputTarget,
    }),
    null,
  );
  assert.equal(
    resolveGlobalShortcut({
      key: '/',
      ctrlKey: false,
      metaKey: false,
      altKey: false,
      shiftKey: false,
      target: inputTarget,
    }),
    null,
  );

  // Outside inputs, ? opens Help and / focuses search
  assert.deepEqual(
    resolveGlobalShortcut({
      key: '?',
      ctrlKey: false,
      metaKey: false,
      altKey: false,
      shiftKey: true,
      target: bodyTarget,
    }),
    { action: 'help' },
  );
  assert.deepEqual(
    resolveGlobalShortcut({
      key: '/',
      ctrlKey: false,
      metaKey: false,
      altKey: false,
      shiftKey: false,
      target: bodyTarget,
    }),
    { action: 'focus-search' },
  );

  // Ctrl+K and Ctrl+S work even while inside inputs
  assert.deepEqual(
    resolveGlobalShortcut({
      key: 'k',
      ctrlKey: true,
      metaKey: false,
      altKey: false,
      shiftKey: false,
      target: inputTarget,
    }),
    { action: 'command-palette' },
  );
  assert.deepEqual(
    resolveGlobalShortcut({
      key: 's',
      ctrlKey: true,
      metaKey: false,
      altKey: false,
      shiftKey: false,
      target: inputTarget,
    }),
    { action: 'save' },
  );

  // Alt+1..6 jump to core screens
  assert.deepEqual(
    resolveGlobalShortcut({
      key: '2',
      ctrlKey: false,
      metaKey: false,
      altKey: true,
      shiftKey: false,
      target: bodyTarget,
    }),
    { action: 'navigate', page: 'wall' },
  );
  assert.ok(DESKTOP_SHORTCUTS.length >= 10);
});

test('audioFeedback defaults to enabled and safely no-ops without Web Audio API in Node', () => {
  assert.equal(loadSoundAlertsEnabled(), true);
  assert.equal(playAudioCue('criticalAlert'), false);
  assert.equal(playAudioCue('taskComplete', false), false);
});

test('accessibilityPrefs defaults to 100% scale, standard contrast, and cycles presets cleanly', () => {
  assert.equal(loadFontScale(), '100');
  assert.equal(loadHighContrast(), false);
  assert.equal(nextFontScale('100'), '110');
  assert.equal(nextFontScale('110'), '120');
  assert.equal(nextFontScale('120'), '100');
});
