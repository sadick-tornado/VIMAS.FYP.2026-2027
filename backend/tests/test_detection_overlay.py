"""Unit tests for the unified VIMAS Pro detection box & telemetry HUD renderer."""

from __future__ import annotations

import numpy as np

from app.services.ai.overlay import (
    draw_frame_telemetry_hud,
    draw_professional_detections,
    resolve_detection_style,
)
from app.services.analysis.engine import render_annotated_frame
from app.services.monitoring.manager import MonitoringService


def test_semantic_categories_assign_distinct_professional_colors():
    fire = resolve_detection_style("fire", "fire_smoke")
    smoke = resolve_detection_style("smoke", "fire_smoke")
    person = resolve_detection_style("person", "general")
    car = resolve_detection_style("car", "general")
    bag = resolve_detection_style("backpack", "general")
    dog = resolve_detection_style("dog", "general")
    laptop = resolve_detection_style("laptop", "general")

    assert fire.category == "fire" and fire.is_hazard is True and fire.display_label == "FIRE"
    assert smoke.category == "smoke" and smoke.is_hazard is True and smoke.display_label == "SMOKE"
    assert person.category == "person" and person.is_hazard is False and person.display_label == "person"
    assert car.category == "vehicle" and car.is_hazard is False
    assert bag.category == "bag"
    assert dog.category == "animal"
    assert laptop.category == "general"

    palette = {
        fire.accent_bgr,
        smoke.accent_bgr,
        person.accent_bgr,
        car.accent_bgr,
        bag.accent_bgr,
        dog.accent_bgr,
        laptop.accent_bgr,
    }
    assert len(palette) == 7


def test_draw_professional_detections_handles_all_categories_and_edge_cases():
    frame = np.full((720, 1280, 3), 48, dtype=np.uint8)
    detections = [
        {"class_name": "person", "source_model": "general", "confidence": 0.95, "tracking_id": "T1", "bbox": {"x1": 0.1, "y1": 0.2, "x2": 0.25, "y2": 0.85}},
        {"class_name": "car", "source_model": "general", "confidence": 0.91, "tracking_id": "T2", "bbox": {"x1": 0.22, "y1": 0.45, "x2": 0.48, "y2": 0.72}},
        {"class_name": "fire", "source_model": "fire_smoke", "confidence": 0.88, "tracking_id": "T3", "bbox": {"x1": 0.55, "y1": 0.02, "x2": 0.68, "y2": 0.25}},
        {"class_name": "smoke", "source_model": "fire_smoke", "confidence": 0.83, "tracking_id": "T4", "bbox_xyxy": [720, 40, 900, 260]},
        {"class_name": "backpack", "source_model": "general", "confidence": 0.77, "bbox": {"x1": 0.85, "y1": 0.75, "x2": 0.99, "y2": 0.99}},
        # Degenerate zero-area box should be safely skipped without error
        {"class_name": "person", "source_model": "general", "confidence": 0.5, "bbox": {"x1": 0.5, "y1": 0.5, "x2": 0.5, "y2": 0.5}},
    ]

    annotated = draw_professional_detections(frame, detections, top_safe_y=44)
    assert annotated.shape == frame.shape
    assert annotated.dtype == np.uint8
    assert not np.array_equal(annotated, frame)

    # Empty detections returns clean untouched copy
    empty = draw_professional_detections(frame, [])
    assert np.array_equal(empty, frame)
    assert empty is not frame


def test_monitoring_and_video_analysis_renderers_produce_valid_frames():
    frame = np.full((540, 960, 3), 32, dtype=np.uint8)
    dets = [
        {"class_name": "person", "source_model": "general", "confidence": 0.94, "tracking_id": 1, "bbox": {"x1": 0.15, "y1": 0.20, "x2": 0.35, "y2": 0.88}},
        {"class_name": "smoke", "source_model": "fire_smoke", "confidence": 0.86, "tracking_id": "T2", "bbox": {"x1": 0.52, "y1": 0.18, "x2": 0.72, "y2": 0.45}},
    ]

    live_out = MonitoringService._draw_detections(frame, dets)
    assert live_out.shape == frame.shape
    assert not np.array_equal(live_out, frame)

    analysis_out = render_annotated_frame(
        frame,
        detections=dets,
        frame_index=42,
        timestamp_seconds=1.75,
        was_inferenced=True,
        model_role="multi",
        sampling_fps=2.0,
    )
    assert analysis_out.shape == frame.shape
    assert not np.array_equal(analysis_out, frame)

    bottom_y = draw_frame_telemetry_hud(
        live_out,
        primary_text="CAM-01",
        status_text="LIVE",
        accent_bgr=(129, 185, 16),
        class_counts=[("PERSON", 1, (129, 185, 16)), ("SMOKE", 1, (11, 158, 245))],
    )
    assert 20 <= bottom_y <= 70
