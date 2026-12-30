"""Phase 3 AI/CV Regression Tests for Silent AI Failure Elimination (VIMAS-AUD-AI-006).

Verifies:
1. Live Fire & Smoke ``predict_frame()`` exceptions NEVER silently yield ``online`` /
   "no detection": camera transitions immediately to ``degraded_safety_detector_offline``,
   populates ``last_error`` with the safety offline banner, emits a critical
   ``system.detector_failure`` WebSocket alert, clears stale cached fire boxes, and emits
   ``system.detector_recovered`` when inference later succeeds.
2. Live Fire & Smoke startup/hot-swap load failures while general detection loads are
   surfaced as ``detector_health.fire_smoke == "FAILED"`` with ``safety_detector_degraded=True``,
   versioned ``model_cards``, and explicit ``degraded_banner`` in ``MonitoringService.status()``.
3. ``VehiclePipelineRuntime.infer_single_crop()`` returns structured ``stage_statuses``
   and ``stage_errors`` and sets ``degraded=True`` (and ``ok=False`` when all requested
   stages fail) instead of hiding OCR/attribute errors behind ``ok=True``.
4. ``enrich_frame_vehicles()`` propagates partial (``DEGRADED``) and total (``FAILED``)
   vehicle worker stage errors instead of silently returning ``plates_read: 0`` as healthy.
5. Frontend ``LiveMonitor.tsx`` wires ``system.detector_failure``, ``degraded_safety_detector_offline``,
   and the persistent ``role="alert"`` safety-offline banner.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np

from app.services.ai.detector_health import (
    CAMERA_STATUS_DEGRADED,
    CAMERA_STATUS_SAFETY_DEGRADED,
    FIRE_SMOKE_OFFLINE_BANNER,
    STATE_ACTIVE,
    STATE_DEGRADED,
    STATE_FAILED,
    CameraDetectorHealthTracker,
)
from app.services.ai.vehicle_worker import VehiclePipelineRuntime
from app.services.monitoring.manager import CameraPipeline, MonitoringService
from app.services.monitoring.tracking import CentroidTracker
from app.services.vehicles.consensus import TrackVehicleConsensusAccumulator
from app.services.vehicles.pipeline import enrich_frame_vehicles

REPO_ROOT = Path(__file__).resolve().parents[2]


class _FakeGeneralDetector:
    is_loaded = True

    def predict(self, frame):
        return []


class _FlakyFireDetector:
    is_loaded = True

    def __init__(self) -> None:
        self.should_fail = True

    def predict_frame(self, frame):
        if self.should_fail:
            raise RuntimeError("ONNX fire/smoke worker crashed: OOM")
        return [
            {
                "class_id": 0,
                "class_name": "fire",
                "confidence": 0.88,
                "source_model": "fire_smoke",
                "bbox": {"x1": 0.1, "y1": 0.1, "x2": 0.4, "y2": 0.4},
            }
        ]


def _make_pipeline(cam_id: str = "cam-01", cam_name: str = "Main Gate") -> CameraPipeline:
    dummy = SimpleNamespace(is_running=True, last_error=None)
    return CameraPipeline(
        camera_id=cam_id,
        camera_name=cam_name,
        source=dummy,
        worker=dummy,
        status="online",
        detector_health=CameraDetectorHealthTracker(
            general_enabled=True,
            fire_smoke_enabled=True,
            vehicle_enabled=False,
        ),
    )


def test_fire_smoke_predict_failure_degrades_camera_and_emits_ws_alert():
    alerts: list[dict] = []
    svc = MonitoringService(event_callback=alerts.append)
    svc._running = True
    svc._detector = _FakeGeneralDetector()
    flaky_fire = _FlakyFireDetector()
    svc._fire_detector = flaky_fire
    svc._general_enabled = True
    svc._fire_smoke_enabled_override = True
    svc._general_model_cfg = {"id": "m-gen", "name": "General", "sha256": "a" * 64}
    svc._fire_model_cfg = {"id": "m-fs", "name": "FireSmoke", "sha256": "b" * 64}

    pipeline = _make_pipeline()
    svc._pipelines[pipeline.camera_id] = pipeline

    frame = np.zeros((240, 320, 3), dtype=np.uint8)
    gen_tracker = CentroidTracker(id_prefix="t")
    fire_tracker = CentroidTracker(id_prefix="fs")

    # Inject deterministic fire/smoke failure while general detector succeeds
    merged, last_fs, any_ok, gen_err = svc._infer_frame(
        frame,
        now=10.0,
        last_fire_inference=0.0,
        general_tracker=gen_tracker,
        fire_tracker=fire_tracker,
        camera_id=pipeline.camera_id,
        cached_fire_tracked=[{"class_name": "fire", "source_model": "fire_smoke"}],
        pipeline=pipeline,
    )

    assert any_ok is True  # General detector succeeded
    assert gen_err is None
    assert merged == []  # Stale cached fire boxes are NOT returned as healthy
    assert pipeline.status == CAMERA_STATUS_SAFETY_DEGRADED
    assert FIRE_SMOKE_OFFLINE_BANNER in (pipeline.last_error or "")
    assert "ONNX fire/smoke worker crashed: OOM" in (pipeline.last_error or "")

    # Urgent critical WebSocket alert emitted
    assert len(alerts) == 1
    assert alerts[0]["type"] == "system.detector_failure"
    assert alerts[0]["severity"] == "critical"
    assert alerts[0]["detector"] == "fire_smoke"
    assert alerts[0]["camera_id"] == "cam-01"
    assert FIRE_SMOKE_OFFLINE_BANNER in (alerts[0]["banner"] or "")

    # Service status exposes structured detector_health, ModelCards, and rolling telemetry
    st = svc.status()
    dh = st["detector_health"]
    assert dh["fire_smoke"] == STATE_FAILED
    assert dh["safety_detector_degraded"] is True
    assert "Main Gate" in dh["degraded_safety_cameras"]
    assert FIRE_SMOKE_OFFLINE_BANNER in (dh["degraded_banner"] or "")
    assert len(dh["model_cards"]) == 2
    cam_row = st["active_cameras"][0]
    assert cam_row["status"] == CAMERA_STATUS_SAFETY_DEGRADED
    assert cam_row["detector_states"]["fire_smoke"]["state"] == STATE_FAILED
    assert cam_row["detector_states"]["fire_smoke"]["consecutive_failures"] == 1
    assert cam_row["telemetry"]["stage_errors_count"] >= 1

    # When fire/smoke detector recovers on a later cycle, status recovers and emits recovery WS notice
    flaky_fire.should_fail = False
    merged_ok, _, _, _ = svc._infer_frame(
        frame,
        now=15.0,
        last_fire_inference=last_fs,
        general_tracker=gen_tracker,
        fire_tracker=fire_tracker,
        camera_id=pipeline.camera_id,
        pipeline=pipeline,
    )
    assert len(merged_ok) == 1
    eff_st, eff_err = pipeline.detector_health.effective_camera_status()
    assert eff_st == "online"
    assert eff_err is None
    assert alerts[-1]["type"] == "system.detector_recovered"
    assert alerts[-1]["detector"] == "fire_smoke"


def test_fire_smoke_load_failure_status_never_masquerades_as_healthy():
    svc = MonitoringService()
    svc._running = True
    svc._detector = _FakeGeneralDetector()
    svc._fire_detector = None
    svc._fire_load_error = "Corrupt ONNX weights header"
    svc._fire_model_cfg = {"id": "m-fs", "name": "FireSmoke", "sha256": "c" * 64}

    pipeline = _make_pipeline()
    pipeline.detector_health = CameraDetectorHealthTracker(
        general_enabled=True,
        fire_smoke_enabled=False,
        fire_smoke_load_error=svc._fire_load_error,
    )
    eff_st, eff_err = pipeline.detector_health.effective_camera_status()
    pipeline.status = eff_st
    pipeline.last_error = eff_err
    svc._pipelines[pipeline.camera_id] = pipeline

    st = svc.status()
    assert st["detector_health"]["fire_smoke"] == STATE_FAILED
    assert st["detector_health"]["safety_detector_degraded"] is True
    assert "Corrupt ONNX weights header" in (st["detector_health"]["degraded_banner"] or "")
    assert st["active_cameras"][0]["status"] == CAMERA_STATUS_SAFETY_DEGRADED


def test_vehicle_worker_and_pipeline_propagate_stage_errors():
    # Build a minimal VehiclePipelineRuntime instance without loading real weights
    rt = VehiclePipelineRuntime.__new__(VehiclePipelineRuntime)
    rt.ocr_model = "cct-s-v2-global-model"
    rt.stages = {
        "anpr": {"enabled": True, "ready": True},
        "vehicle_attributes": {"enabled": True, "ready": False, "error": "OpenVINO XML missing"},
        "vehicle_make_model": {"enabled": False, "ready": False},
    }

    class _ExplodingAlpr:
        def predict(self, crop):
            raise RuntimeError("FastPlateOCR runtime crash")

    rt.alpr = _ExplodingAlpr()
    rt.ov_attrs = None
    rt.ov_color_idx = None
    rt.ov_type_idx = None
    rt.dino_sess = None
    rt.dino_input_name = None

    crop = np.full((120, 180, 3), 120, dtype=np.uint8)

    # Case A: All requested stages fail -> ok=False, degraded=True, structured stage_statuses populated
    res_all_fail = rt.infer_single_crop(
        crop,
        run_anpr=True,
        run_attributes=True,
        run_make_model=False,
        min_crop_width=72,
    )
    assert res_all_fail["ok"] is False
    assert res_all_fail["degraded"] is True
    assert res_all_fail["stage_statuses"]["anpr"]["state"] == STATE_FAILED
    assert "FastPlateOCR runtime crash" in res_all_fail["stage_errors"]["anpr"]
    assert res_all_fail["stage_statuses"]["vehicle_attributes"]["state"] == STATE_FAILED
    assert "OpenVINO XML missing" in res_all_fail["stage_errors"]["vehicle_attributes"]

    # Case B: Partial stage failure (ANPR fails, attributes succeeds) -> enrich_frame_vehicles reports DEGRADED
    class _PartialFaultSession:
        def infer_vehicle_crops(self, crops, **kwargs):
            return [
                {
                    "ok": True,
                    "degraded": True,
                    "plate": None,
                    "plate_error": "OCR timeout",
                    "attributes": {
                        "vehicle_color": "white",
                        "vehicle_color_confidence": 0.91,
                        "vehicle_type": "car",
                        "vehicle_type_confidence": 0.88,
                        "model": "vehicle-attributes-recognition-barrier-0039",
                    },
                    "stage_statuses": {
                        "anpr": {"state": "FAILED", "error": "OCR timeout"},
                        "vehicle_attributes": {"state": "ACTIVE", "error": None},
                    },
                    "stage_errors": {"anpr": "OCR timeout"},
                    "latency_ms": {"attributes_ms": 5.0},
                }
            ]

    frame = np.full((300, 400, 3), 140, dtype=np.uint8)
    dets = [{"class_name": "car", "track_id": "t1", "bbox": {"x1": 50, "y1": 50, "x2": 230, "y2": 180}}]
    acc = TrackVehicleConsensusAccumulator()
    summary = enrich_frame_vehicles(
        frame,
        dets,
        accumulator=acc,
        config={"enabled": True, "anpr_enabled": True, "attributes_enabled": True, "make_model_enabled": False},
        session=_PartialFaultSession(),  # type: ignore[arg-type]
    )
    assert summary["degraded"] is True
    assert summary["vehicle_pipeline_state"] == STATE_DEGRADED
    assert summary["stage_errors"]["anpr"] == "OCR timeout"
    assert dets[0]["vehicle_color"] == "white"  # Surviving stage still works cleanly

    # Case C: Health tracker surfaces degraded vehicle pipeline cleanly
    tracker = CameraDetectorHealthTracker(general_enabled=True, fire_smoke_enabled=False, vehicle_enabled=True)
    tracker.record_failure("vehicle_pipeline", "anpr: OCR timeout", degraded_only=True)
    cam_st, cam_err = tracker.effective_camera_status()
    assert cam_st == CAMERA_STATUS_DEGRADED
    assert "OCR timeout" in (cam_err or "")


def test_frontend_live_monitor_wires_detector_failure_banner():
    live_tsx = (REPO_ROOT / "frontend" / "src" / "views" / "LiveMonitor.tsx").read_text(encoding="utf-8")
    assert "system.detector_failure" in live_tsx
    assert "system.detector_recovered" in live_tsx
    assert "degraded_safety_detector_offline" in live_tsx
    assert "Fire/Smoke detection unavailable" in live_tsx
    assert 'role="alert"' in live_tsx
