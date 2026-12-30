import test from 'node:test';
import assert from 'node:assert/strict';

import {
  SUPPORTED_LANGUAGES,
  normalizeLocale,
  pickLocalized,
  translateText,
} from '../src/services/i18n.ts';
import { humanizeError } from '../src/services/errorMessages.ts';
import {
  getHelpTopicById,
  getRecommendedGuideForPage,
  searchHelpTopics,
} from '../src/services/helpTopics.ts';

test('supported languages include English and Kiswahili with clean normalization', () => {
  assert.deepEqual(
    SUPPORTED_LANGUAGES.map((l) => l.code),
    ['en', 'sw'],
  );
  assert.equal(normalizeLocale('sw'), 'sw');
  assert.equal(normalizeLocale('sw-TZ'), 'sw');
  assert.equal(normalizeLocale('Kiswahili'), 'sw');
  assert.equal(normalizeLocale('en'), 'en');
  assert.equal(normalizeLocale(null), 'en');
});

test('translateText translates core chrome, login, modals, search, and site types to Kiswahili cleanly', () => {
  assert.equal(translateText('Overview', 'sw'), 'Muhtasari');
  assert.equal(translateText('Sign in', 'sw'), 'Ingia');
  assert.equal(translateText('Create account', 'sw'), 'Fungua akaunti');
  assert.equal(translateText('Smart Event Search', 'sw'), 'Utafutaji Mahiri wa Matukio');
  assert.equal(translateText('Parse & search', 'sw'), 'Tafsiri na tafuta');
  assert.equal(translateText('Warehouse', 'sw'), 'Ghala');
  assert.equal(translateText('Home', 'sw'), 'Nyumbani');
  assert.equal(translateText('School', 'sw'), 'Shule');
  assert.equal(translateText('Hospital', 'sw'), 'Hospitali');
  assert.equal(translateText('Delete Camera', 'sw'), 'Futa Kamera');
  assert.equal(translateText('Resolve Case', 'sw'), 'Tatua Kesi');

  // Concise Auth copy, 2-step Register labels & floating popup errors
  assert.equal(translateText('Enter your email and password.', 'sw'), 'Weka barua pepe na nenosiri lako.');
  assert.equal(translateText('Enter your name and email.', 'sw'), 'Weka jina lako na barua pepe.');
  assert.equal(translateText('Create a strong password.', 'sw'), 'Unda nenosiri imara.');
  assert.equal(translateText('1 · Details', 'sw'), '1 · Taarifa');
  assert.equal(translateText('2 · Password', 'sw'), '2 · Nenosiri');
  assert.equal(translateText('Enter a valid email address.', 'sw'), 'Weka barua pepe sahihi.');
  assert.equal(translateText('Passwords do not match.', 'sw'), 'Manenosiri hayafanani.');
  assert.equal(translateText('This name is already registered.', 'sw'), 'Jina hili tayari limesajiliwa.');
  assert.equal(translateText('This email is already registered.', 'sw'), 'Barua pepe hii tayari imesajiliwa.');

  // Dynamic patterns preserve numbers and names
  assert.equal(translateText('Welcome, Sadick', 'sw'), 'Karibu, Sadick');
  assert.equal(translateText('Filters (3)', 'sw'), 'Vichujio (3)');
  assert.equal(translateText('Elapsed: 14s', 'sw'), 'Muda uliopita: 14s');
  assert.equal(translateText('  Overview  ', 'sw'), '  Muhtasari  ');

  // English mode returns untouched source text
  assert.equal(translateText('Overview', 'en'), 'Overview');
  assert.equal(pickLocalized('English', 'Kiswahili', 'sw'), 'Kiswahili');
});

test('humanizeError returns calm Kiswahili guidance with valid helpTopicId when locale is sw', () => {
  const offline = humanizeError(
    Object.assign(new Error('Cannot reach the VIMAS API. Failed to fetch'), { status: 0 }),
    undefined,
    'sw',
  );
  assert.match(offline.message, /seva ya ndani/i);
  assert.equal(offline.helpTopicId, 'troubleshoot-api-offline');
  assert.ok(getHelpTopicById(offline.helpTopicId, 'sw'));

  const forbidden = humanizeError(
    Object.assign(new Error('Forbidden'), { status: 403 }),
    undefined,
    'sw',
  );
  assert.match(forbidden.message, /ruhusa/i);
});

test('Help Center guides and troubleshooting playbooks localize cleanly to Kiswahili', () => {
  const guide = getRecommendedGuideForPage('search', 'sw');
  assert.match(guide.title, /Kiswahili/i);

  const results = searchHelpTopics('moshi', 'guide', 'sw');
  assert.ok(results.length >= 1);

  const recovery = getHelpTopicById('troubleshoot-api-offline', 'sw');
  assert.ok(recovery);
  assert.match(recovery.title, /API Haipatikani/i);
});
