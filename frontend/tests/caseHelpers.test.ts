import test from 'node:test';
import assert from 'node:assert/strict';

import {
  allowedCaseActions,
  buildCaseEventSearchHandoff,
  casePriorityMeta,
  caseStatusMeta,
  formatCaseElapsed,
} from '../src/services/caseHelpers.ts';

test('caseStatusMeta and casePriorityMeta provide explicit text and ARIA semantics', () => {
  assert.equal(caseStatusMeta('ESCALATED').tone, 'danger');
  assert.equal(caseStatusMeta('RESOLVED').tone, 'ok');
  assert.match(casePriorityMeta('CRITICAL').ariaLabel, /operator priority/i);
  assert.equal(casePriorityMeta('LOW').tone, 'muted');
});

test('allowedCaseActions enforces permission matrix and resolved-case immutability', () => {
  // Viewer cannot mutate anything
  const viewerOpen = allowedCaseActions('OPEN', {
    canManage: false,
    canReopen: false,
    isAdmin: false,
    alreadyAcknowledged: false,
    escalationLevel: 0,
  });
  assert.equal(viewerOpen.canAcknowledge, false);
  assert.equal(viewerOpen.canAssign, false);
  assert.equal(viewerOpen.canResolve, false);

  // Operator on OPEN case
  const opOpen = allowedCaseActions('OPEN', {
    canManage: true,
    canReopen: false,
    isAdmin: false,
    alreadyAcknowledged: false,
    escalationLevel: 0,
  });
  assert.equal(opOpen.canAcknowledge, true);
  assert.equal(opOpen.canEscalate, true);
  assert.equal(opOpen.canDeescalate, false);
  assert.equal(opOpen.canReopen, false);

  // Escalated case: operator cannot de-escalate or resolve unilaterally; admin can
  const opEscalated = allowedCaseActions('ESCALATED', {
    canManage: true,
    canReopen: false,
    isAdmin: false,
    alreadyAcknowledged: true,
    escalationLevel: 1,
  });
  assert.equal(opEscalated.canDeescalate, false);
  assert.equal(opEscalated.canResolve, false);

  const adminEscalated = allowedCaseActions('ESCALATED', {
    canManage: true,
    canReopen: true,
    isAdmin: true,
    alreadyAcknowledged: true,
    escalationLevel: 1,
  });
  assert.equal(adminEscalated.canDeescalate, true);
  assert.equal(adminEscalated.canResolve, true);

  // Resolved case blocks silent edits; admin can reopen, operator cannot
  const opResolved = allowedCaseActions('RESOLVED', {
    canManage: true,
    canReopen: false,
    isAdmin: false,
    alreadyAcknowledged: true,
    escalationLevel: 0,
  });
  assert.equal(opResolved.canEditMetadata, false);
  assert.equal(opResolved.canAddNote, false);
  assert.equal(opResolved.canReopen, false);

  const adminResolved = allowedCaseActions('RESOLVED', {
    canManage: true,
    canReopen: true,
    isAdmin: true,
    alreadyAcknowledged: true,
    escalationLevel: 0,
  });
  assert.equal(adminResolved.canReopen, true);
  assert.equal(adminResolved.canAssign, false);
});

test('formatCaseElapsed and buildCaseEventSearchHandoff handle edge cases cleanly', () => {
  assert.equal(formatCaseElapsed(null), '—');
  assert.equal(formatCaseElapsed(-5), '—');
  assert.equal(formatCaseElapsed(45), '45s');
  assert.equal(formatCaseElapsed(125), '2m 5s');
  assert.equal(formatCaseElapsed(7260), '2h 1m');

  const f = buildCaseEventSearchHandoff({ siteId: 's1', cameraId: 'c1', timezoneName: 'UTC' });
  assert.equal(f.site_id, 's1');
  assert.equal(f.camera_id, 'c1');
});
