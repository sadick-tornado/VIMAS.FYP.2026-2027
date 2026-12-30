import assert from 'node:assert/strict';
import test from 'node:test';

import {
  buildLiveSessionExportPayload,
  createLiveCameraContextState,
  ingestLiveAlertEvent,
  ingestLiveDetectionFrame,
  maskLivePlateForViewer,
  toLiveContextualFeedResponse,
} from '../src/services/liveContextualFeed.ts';
import { selectSynchronizedContextualWindow } from '../src/services/contextualOverlay.ts';
import { translateText } from '../src/services/i18n.ts';

test('live contextual feed narrates quiet opening, vehicles/plates, hazards, alerts, and scene clearing', () => {
  const t0 = Date.UTC(2026, 11, 24, 7, 0, 0);
  let state = createLiveCameraContextState('cam-1', 'North Gate Cam', t0);

  // Frame 1: quiet start (portrait corridor camera 576x1024)
  state = ingestLiveDetectionFrame(
    state,
    {
      camera_id: 'cam-1',
      camera_name: 'North Gate Cam',
      detections: [],
      frame_width: 576,
      frame_height: 1024,
      timestamp: new Date(t0).toISOString(),
    },
    { maskPlates: false },
  );
  assert.equal(state.items.length, 1);
  assert.match(state.items[0].headline, /Live stream active/i);

  // Frame 2: white car with license plate + smoke hazard
  state = ingestLiveDetectionFrame(
    state,
    {
      camera_id: 'cam-1',
      detections: [
        {
          class_name: 'car',
          confidence: 0.93,
          tracking_id: 7,
          vehicle_color: 'white',
          vehicle_type: 'car',
          plate_text: 'T 123 ABC',
          plate_confidence: 0.96,
          bbox: { x1: 0.1, y1: 0.4, x2: 0.45, y2: 0.8 },
        },
        {
          class_name: 'smoke',
          confidence: 0.88,
          source_model: 'fire_smoke',
          bbox: { x1: 0.7, y1: 0.2, x2: 0.95, y2: 0.5 },
        },
      ],
      frame_width: 576,
      frame_height: 1024,
      timestamp: new Date(t0 + 2500).toISOString(),
    },
    { maskPlates: false },
  );
  assert.ok(state.items.some((i) => i.category === 'plate' && i.headline.includes('T 123 ABC')));
  assert.ok(state.items.some((i) => i.category === 'hazard' && i.headline.toLowerCase().includes('smoke')));
  assert.ok(state.items.some((i) => i.category === 'vehicle' && i.channel === 'left'));

  // Ingest live alert event
  state = ingestLiveAlertEvent(
    state,
    {
      title: 'Watchlist Vehicle Alert',
      severity: 'high',
      watchlist_label: 'Priority Delivery',
      explanation: 'Plate matched watchlist rule.',
    },
    t0 + 3500,
  );
  assert.ok(state.items.some((i) => i.headline.includes('Watchlist Vehicle Alert')));

  // Frame 3: scene clears
  state = ingestLiveDetectionFrame(
    state,
    {
      camera_id: 'cam-1',
      detections: [],
      frame_width: 576,
      frame_height: 1024,
      timestamp: new Date(t0 + 6000).toISOString(),
    },
    { maskPlates: false },
  );
  assert.ok(state.items.some((i) => i.headline === 'Scene cleared'));

  // Compatible directly with ContextualVideoOverlay sync engine & Live Session JSON export
  const feed = toLiveContextualFeedResponse(state, false);
  assert.equal(feed.orientation, 'portrait');
  const synced = selectSynchronizedContextualWindow(feed.items, feed.snapshots, state.latestElapsedSec);
  assert.ok(synced.leftItems.length >= 1);
  assert.ok(synced.rightItems.length >= 1);

  const exported = buildLiveSessionExportPayload(state, ['YOLO26 nano', 'Fire/Smoke YOLO26n ONNX']);
  assert.equal(exported.export_format, 'vimas-live-session-json');
  assert.equal(exported.telemetry_frames_observed, 3);
});

test('viewer plate masking hides raw registration digits in live contextual narration and Kiswahili labels resolve', () => {
  assert.equal(maskLivePlateForViewer('T 123 ABC'), 'T *** ABC');
  assert.equal(maskLivePlateForViewer('MC 456 DEF'), 'MC *** DEF');

  const t0 = Date.UTC(2026, 11, 24, 8, 0, 0);
  let state = createLiveCameraContextState('cam-v', 'Viewer Gate', t0);
  state = ingestLiveDetectionFrame(
    state,
    {
      camera_id: 'cam-v',
      detections: [
        {
          class_name: 'car',
          confidence: 0.91,
          plate_text: 'T 999 XYZ',
          bbox: { x1: 0.2, y1: 0.3, x2: 0.6, y2: 0.7 },
        },
      ],
      frame_width: 1280,
      frame_height: 720,
      timestamp: new Date(t0 + 1000).toISOString(),
    },
    { maskPlates: true },
  );

  const serialized = JSON.stringify(state);
  assert.ok(!serialized.includes('T 999 XYZ'));
  assert.ok(serialized.includes('T *** XYZ'));

  assert.equal(translateText('Original Raw', 'sw'), 'Asili Bila AI');
  assert.equal(translateText('Dual View', 'sw'), 'Mwonekano Pacha');
  assert.equal(translateText('Live Timeline', 'sw'), 'Mfuatano wa Moja kwa Moja');
});
