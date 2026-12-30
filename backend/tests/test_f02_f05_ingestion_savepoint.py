"""Regression tests for VIMAS-AUD-FNC-002 (Undefined logger NameError & SAVEPOINT isolation).

Verifies:
1. Camera-linked completed VideoAnalysisJob triggering F05 events commits F02 + F05 rows
   cleanly with zero ``NameError`` and persists ``f02_ingest_status == 'SUCCEEDED'`` and
   ``f05_evaluation_status == 'SUCCEEDED'``.
2. When F05 post-ingestion raises after staging partial F05 mutations, the enclosing
   ``SAVEPOINT`` (``db.begin_nested()``) rolls back ONLY the partial F05 writes while all
   F02 detections/tracks/events/evidence AND F11 vehicle sightings remain committed, and
   ``f05_evaluation_status == 'FAILED'`` + redacted ``f05_evaluation_error`` are persisted.
3. ``backfill_unindexed_completed_jobs()`` isolates each job independently so one failing job
   does NOT roll back sibling jobs and explicitly records ``f02_ingest_status == 'FAILED'``.
4. ``AnalysisManager._execute_job`` surfaces F02 ingestion failures via persisted
   ``f02_ingest_status == 'FAILED'`` & ``f02_ingest_error`` on API responses instead of
   silently swallowing them in ``finally:``.
5. Alembic migration ``0020`` (``e2b47c9d1a63``) upgrades, backfills, downgrades, and
   re-upgrades cleanly.
6. Repo-wide static AST undefined-name (``F821``) guard confirms zero undefined identifiers
   across all Python files under ``backend/app/``.
"""

from __future__ import annotations

import ast
import builtins
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select

from app.core.config import settings
from app.database.models import (
    CameraAnalyticsRegion,
    CameraInventory,
    Detection,
    Event,
    ObjectTrack,
    Site,
    SiteArea,
    SiteZone,
    VehicleSighting,
    VideoAnalysisJob,
)
from app.database.session import get_db
from app.services.analysis.jobs import AnalysisJob, AnalysisManager
from app.services.observations.service import (
    backfill_unindexed_completed_jobs,
    ingest_completed_video_analysis_job,
)

ADMIN_PW = "Fnc002Admin!Pass#2026"


def _setup_admin(client):
    reg = client.post(
        "/api/auth/register",
        json={"name": "FNC002 Admin", "email": "fnc002-admin@example.com", "password": ADMIN_PW},
    )
    assert reg.status_code == 201, reg.text
    return reg.json()["user"], {"Authorization": f"Bearer {reg.json()['access_token']}"}


def _db_session(client):
    override = client.app.dependency_overrides[get_db]
    gen = override()
    return gen, next(gen)


def _seed_camera_with_f05_region(db, *, tag: str):
    site = Site(
        id=f"site-fnc002-{tag}",
        name=f"Site {tag}",
        code=f"F02-{tag.upper()}",
        facility_type="OFFICE",
        timezone="UTC",
        status="ACTIVE",
    )
    area = SiteArea(
        id=f"area-fnc002-{tag}",
        site_id=site.id,
        name=f"Area {tag}",
        area_type="BUILDING",
        status="ACTIVE",
    )
    zone = SiteZone(
        id=f"zone-fnc002-{tag}",
        site_id=site.id,
        area_id=area.id,
        name=f"Zone {tag}",
        code=f"ZN-{tag.upper()}",
        zone_type="ENTRANCE",
        status="ACTIVE",
    )
    cam = CameraInventory(
        id=f"cam-fnc002-{tag}",
        site_id=site.id,
        area_id=area.id,
        zone_id=zone.id,
        code=f"CAM-{tag.upper()}",
        name=f"Camera {tag}",
        purpose="GENERAL_MONITORING",
        camera_type="FIXED",
        status="ACTIVE",
    )
    region = CameraAnalyticsRegion(
        id=f"reg-fnc002-{tag}",
        camera_inventory_id=cam.id,
        site_id=site.id,
        area_id=area.id,
        site_zone_id=zone.id,
        name=f"Restricted Box {tag}",
        geometry_type="POLYGON",
        geometry_json={"points": [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]]},
        rule_config_json={
            "enabled_rules": ["entry", "occupancy"],
            "eligible_classes": ["person"],
            "debounce_observations": 2,
            "min_confidence": 0.3,
            "cooldown_seconds": 0,
        },
        status="ACTIVE",
        enabled=True,
    )
    for obj in (site, area, zone, cam, region):
        db.add(obj)
        db.flush()
    return site, area, zone, cam, region


def _make_completed_job(
    *,
    job_id: str,
    user_id: str,
    video_path: Path,
    site_id: str | None = None,
    area_id: str | None = None,
    zone_id: str | None = None,
    cam_inv_id: str | None = None,
) -> VideoAnalysisJob:
    video_path.parent.mkdir(parents=True, exist_ok=True)
    if not video_path.exists():
        video_path.write_bytes(b"FAKE-VIDEO-BYTES-FNC002-" + job_id.encode())
    return VideoAnalysisJob(
        id=job_id,
        user_id=user_id,
        source_filename=video_path.name,
        video_path=str(video_path),
        original_video_path=str(video_path),
        effective_processing_path=str(video_path),
        model_path="models/yolo26n.onnx",
        model_name="yolo26n",
        model_role="general",
        model_format="onnx",
        confidence=0.35,
        state="COMPLETED",
        progress=100.0,
        processed_frames=3,
        total_frames=3,
        resolution_width=640,
        resolution_height=480,
        source_fps=2.0,
        site_id=site_id,
        area_id=area_id,
        site_zone_id=zone_id,
        camera_inventory_id=cam_inv_id,
        results=[
            {
                "frame": 0,
                "timestamp": 0.5,
                "detections": [
                    {
                        "class_id": 0,
                        "class_name": "person",
                        "confidence": 0.91,
                        "tracking_id": "t1",
                        "bbox": {"x1": 0.02, "y1": 0.25, "x2": 0.08, "y2": 0.35},
                        "source_model": "general",
                    }
                ],
            },
            {
                "frame": 1,
                "timestamp": 1.0,
                "detections": [
                    {
                        "class_id": 0,
                        "class_name": "person",
                        "confidence": 0.93,
                        "tracking_id": "t1",
                        "bbox": {"x1": 0.45, "y1": 0.45, "x2": 0.55, "y2": 0.55},
                        "source_model": "general",
                    }
                ],
            },
            {
                "frame": 2,
                "timestamp": 1.5,
                "detections": [
                    {
                        "class_id": 0,
                        "class_name": "person",
                        "confidence": 0.94,
                        "tracking_id": "t1",
                        "bbox": {"x1": 0.46, "y1": 0.46, "x2": 0.56, "y2": 0.56},
                        "source_model": "general",
                    }
                ],
            },
        ],
        proposed_events={
            "general_events": [
                {
                    "event_id": f"gen-{job_id}-1",
                    "class_name": "person",
                    "start_seconds": 0.5,
                    "end_seconds": 1.0,
                    "start_frame": 0,
                    "end_frame": 1,
                    "max_confidence": 0.93,
                }
            ]
        },
        finished_at=datetime.now(timezone.utc),
    )


def test_camera_linked_job_ingestion_commits_f02_and_f05_without_logger_nameerror(client):
    admin_user, _ = _setup_admin(client)
    vid = settings.storage_dir / "uploads" / "fnc002_happy.mp4"

    gen, db = _db_session(client)
    try:
        site, area, zone, cam, _ = _seed_camera_with_f05_region(db, tag="ok")
        job = _make_completed_job(
            job_id="job-fnc002-happy",
            user_id=admin_user["id"],
            video_path=vid,
            site_id=site.id,
            area_id=area.id,
            zone_id=zone.id,
            cam_inv_id=cam.id,
        )
        db.add(job)
        db.commit()

        summary = ingest_completed_video_analysis_job(db, job)
        db.commit()
        db.refresh(job)

        assert summary["detections_count"] == 3
        assert summary["tracks_count"] == 1
        assert summary["events_count"] == 1
        assert summary["f05_evaluation_status"] == "SUCCEEDED"
        assert summary["f05_events_count"] >= 1

        assert job.f02_ingested_at is not None
        assert job.f02_ingest_status == "SUCCEEDED"
        assert job.f02_ingest_error is None
        assert job.f05_evaluation_status == "SUCCEEDED"
        assert job.f05_evaluation_error is None

        dets = list(db.scalars(select(Detection).where(Detection.job_id == job.id)).all())
        tracks = list(db.scalars(select(ObjectTrack).where(ObjectTrack.job_id == job.id)).all())
        events = list(db.scalars(select(Event).where(Event.job_id == job.id)).all())
        assert len(dets) == 3
        assert len(tracks) == 1
        assert any(e.event_type == "general_temporal" for e in events)
        assert any(e.event_type.lower() == "zone_entry" for e in events)
    finally:
        gen.close()


def test_f05_failure_rolled_back_via_savepoint_preserving_f02_and_f11(client, monkeypatch):
    admin_user, _ = _setup_admin(client)
    vid = settings.storage_dir / "uploads" / "fnc002_savepoint.mp4"

    def _exploding_f05(db, *, job, camera_inventory_id=None, region_ids=None):
        # Stage a partial corrupt F05 event inside the SAVEPOINT, then crash!
        db.add(
            Event(
                id="ev-partial-corrupt-f05",
                job_id=job.id,
                source_id=job.source_id,
                event_type="ZONE_INTRUSION",
                title="Partial F05 row that MUST roll back",
                severity="high",
                status="new",
                occurred_at=datetime.now(timezone.utc),
            )
        )
        db.flush()
        raise RuntimeError("F05 blew up dialing rtsp://cam:SecretF05Pass!@10.0.0.5/live")

    monkeypatch.setattr(
        "app.services.analytics.service.evaluate_recorded_job_analytics",
        _exploding_f05,
    )

    gen, db = _db_session(client)
    try:
        site, area, zone, cam, _ = _seed_camera_with_f05_region(db, tag="sp")
        job = _make_completed_job(
            job_id="job-fnc002-savepoint",
            user_id=admin_user["id"],
            video_path=vid,
            site_id=site.id,
            area_id=area.id,
            zone_id=zone.id,
            cam_inv_id=cam.id,
        )
        db.add(job)
        db.commit()

        summary = ingest_completed_video_analysis_job(db, job)
        # Also persist an F11 VehicleSighting in the same outer transaction
        tr = db.scalar(select(ObjectTrack).where(ObjectTrack.job_id == job.id))
        assert tr is not None
        db.add(
            VehicleSighting(
                id="vs-fnc002-preserved",
                source_scope_key=f"job:{job.id}:track:1",
                source_id=job.source_id,
                job_id=job.id,
                track_id=tr.id,
                site_id=site.id,
                camera_inventory_id=cam.id,
                normalized_plate="T 123 ABC",
                plate_compact="T123ABC",
                visibility_scope="PRIVATE_JOB",
                owner_user_id=admin_user["id"],
            )
        )
        db.commit()
        db.refresh(job)

        assert summary["f05_evaluation_status"] == "FAILED"
        assert job.f02_ingested_at is not None
        assert job.f02_ingest_status == "SUCCEEDED"
        assert job.f05_evaluation_status == "FAILED"
        assert job.f05_evaluation_error is not None
        assert "RuntimeError" in job.f05_evaluation_error
        assert "SecretF05Pass!" not in job.f05_evaluation_error

        # Partial F05 write rolled back cleanly; ALL F02 + F11 rows survived!
        assert db.get(Event, "ev-partial-corrupt-f05") is None
        assert len(list(db.scalars(select(Detection).where(Detection.job_id == job.id)).all())) == 3
        assert len(list(db.scalars(select(ObjectTrack).where(ObjectTrack.job_id == job.id)).all())) == 1
        assert db.get(VehicleSighting, "vs-fnc002-preserved") is not None
    finally:
        gen.close()


def test_backfill_unindexed_completed_jobs_isolates_corrupt_job_from_siblings(client, monkeypatch):
    admin_user, _ = _setup_admin(client)

    gen, db = _db_session(client)
    try:
        j1 = _make_completed_job(
            job_id="job-bf-1",
            user_id=admin_user["id"],
            video_path=settings.storage_dir / "uploads" / "bf1.mp4",
        )
        j2 = _make_completed_job(
            job_id="job-bf-2",
            user_id=admin_user["id"],
            video_path=settings.storage_dir / "uploads" / "bf2.mp4",
        )
        j3 = _make_completed_job(
            job_id="job-bf-3",
            user_id=admin_user["id"],
            video_path=settings.storage_dir / "uploads" / "bf3.mp4",
        )
        db.add_all([j1, j2, j3])
        db.commit()

        real_ingest = ingest_completed_video_analysis_job

        def _selective_fail(session, rec):
            if rec.id == "job-bf-2":
                raise ValueError("Corrupt payload in job-bf-2")
            return real_ingest(session, rec)

        monkeypatch.setattr(
            "app.services.observations.service.ingest_completed_video_analysis_job",
            _selective_fail,
        )

        res = backfill_unindexed_completed_jobs(db, limit=10)
        assert res["jobs_synced"] == 2
        assert res["jobs_failed"] == 1
        assert res["failed_job_ids"] == ["job-bf-2"]

        db.expire_all()
        r1 = db.get(VideoAnalysisJob, "job-bf-1")
        r2 = db.get(VideoAnalysisJob, "job-bf-2")
        r3 = db.get(VideoAnalysisJob, "job-bf-3")
        assert r1.f02_ingested_at is not None and r1.f02_ingest_status == "SUCCEEDED"
        assert r3.f02_ingested_at is not None and r3.f02_ingest_status == "SUCCEEDED"
        assert r2.f02_ingested_at is None
        assert r2.f02_ingest_status == "FAILED"
        assert "Corrupt payload" in (r2.f02_ingest_error or "")
        assert len(list(db.scalars(select(Detection).where(Detection.job_id == "job-bf-1")).all())) == 3
        assert len(list(db.scalars(select(Detection).where(Detection.job_id == "job-bf-3")).all())) == 3
    finally:
        gen.close()


def test_execute_job_surfaces_f02_ingest_failure_instead_of_swallowing(client, monkeypatch):
    admin_user, admin_hdr = _setup_admin(client)
    vid = settings.storage_dir / "uploads" / "exec_fail.mp4"
    vid.write_bytes(b"FAKE-MP4-EXEC")

    from app.services.analysis.jobs import analysis_manager

    # Run _execute_job directly with a stub engine that finishes COMPLETED, while F02 ingest fails
    fake_outcome = {
        "status": "COMPLETED",
        "processed_frames": 1,
        "total_frames": 1,
        "analyzed_frames_count": 1,
        "skipped_frames_count": 0,
        "results": [],
        "detection_summary": {},
        "proposed_events": {},
        "runtime_stats": {},
    }
    monkeypatch.setattr(analysis_manager._engine, "run_job", lambda req: fake_outcome)
    monkeypatch.setattr(
        "app.services.analysis.jobs.ingest_completed_video_analysis_job",
        lambda _db, _rec: (_ for _ in ()).throw(RuntimeError("Simulated F02 DB ingest error")),
    )

    job = AnalysisJob(
        id="job-fnc002-exec-fail",
        path=str(vid),
        original_video_path=str(vid),
        effective_processing_path=str(vid),
        model_path="models/yolo26n.onnx",
        owner_id=admin_user["id"],
        source_filename="exec_fail.mp4",
        state="QUEUED",
    )
    analysis_manager._persist(job)
    with analysis_manager._lock:
        analysis_manager._jobs[job.id] = job

    try:
        analysis_manager._execute_job(job)
        assert job.canonical_status == "COMPLETED"
        assert job.f02_ingest_status == "FAILED"
        assert "Simulated F02 DB ingest error" in (job.f02_ingest_error or "")

        # Verify persisted status & error are surfaced via GET /api/analysis/{job_id}
        res = client.get(f"/api/analysis/{job.id}", headers=admin_hdr)
        assert res.status_code == 200, res.text
        payload = res.json()
        assert payload["f02_ingest_status"] == "FAILED"
        assert "Simulated F02 DB ingest error" in (payload["f02_ingest_error"] or "")
    finally:
        with analysis_manager._lock:
            analysis_manager._jobs.pop(job.id, None)


def test_alembic_0020_analysis_job_ingest_status_upgrade_downgrade_cycle(tmp_path, monkeypatch):
    backend_dir = Path(__file__).resolve().parents[1]
    db_path = tmp_path / "alembic_0020_cycle.db"
    db_url = f"sqlite:///{db_path}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setattr(settings, "database_url", db_url)
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "d7a83f1c9e42")
    command.upgrade(cfg, "e2b47c9d1a63")

    eng = create_engine(db_url)
    try:
        cols = {c["name"] for c in inspect(eng).get_columns("video_analysis_jobs")}
        expected = {
            "f02_ingest_status",
            "f02_ingest_error",
            "f05_evaluation_status",
            "f05_evaluation_error",
        }
        assert expected.issubset(cols)
    finally:
        eng.dispose()

    command.downgrade(cfg, "d7a83f1c9e42")
    eng = create_engine(db_url)
    try:
        cols = {c["name"] for c in inspect(eng).get_columns("video_analysis_jobs")}
        assert "f02_ingest_status" not in cols
        assert "f05_evaluation_status" not in cols
    finally:
        eng.dispose()

    command.upgrade(cfg, "e2b47c9d1a63")
    eng = create_engine(db_url)
    try:
        cols = {c["name"] for c in inspect(eng).get_columns("video_analysis_jobs")}
        assert "f02_ingest_status" in cols
        assert "f05_evaluation_status" in cols
    finally:
        eng.dispose()


def test_repo_wide_zero_undefined_names_f821():
    """Static AST F821 check guaranteeing zero undefined identifiers across backend/app/."""
    builtin_names = set(dir(builtins)) | {
        "__file__",
        "__name__",
        "__doc__",
        "__package__",
        "__spec__",
        "__annotations__",
    }
    issues: list[tuple[str, int, str]] = []

    def check_file(path: Path) -> None:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

        def walk_scope(body, outer_scopes, is_class: bool = False) -> None:
            local_defs: set[str] = set()

            def hoist(stmts) -> None:
                for st in stmts:
                    if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        local_defs.add(st.name)
                    elif isinstance(st, ast.Import):
                        for alias in st.names:
                            local_defs.add(alias.asname or alias.name.split(".")[0])
                    elif isinstance(st, ast.ImportFrom):
                        for alias in st.names:
                            local_defs.add("*" if alias.name == "*" else (alias.asname or alias.name))
                    elif isinstance(st, ast.ExceptHandler):
                        if st.name:
                            local_defs.add(st.name)
                        hoist(st.body)
                    elif isinstance(
                        st,
                        (
                            ast.If,
                            ast.For,
                            ast.AsyncFor,
                            ast.While,
                            ast.With,
                            ast.AsyncWith,
                            ast.Try,
                            ast.TryStar,
                            ast.Match,
                        ),
                    ):
                        for child in ast.iter_child_nodes(st):
                            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                                local_defs.add(child.id)
                            elif isinstance(child, ast.withitem) and child.optional_vars:
                                for sub in ast.walk(child.optional_vars):
                                    if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                                        local_defs.add(sub.id)
                            elif isinstance(child, (ast.Tuple, ast.List)):
                                for sub in ast.walk(child):
                                    if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                                        local_defs.add(sub.id)
                        for attr in ("body", "orelse", "finalbody", "handlers", "cases"):
                            val = getattr(st, attr, None)
                            if isinstance(val, list):
                                hoist(val)
                    elif isinstance(st, ast.match_case):
                        for sub in ast.walk(st.pattern):
                            if isinstance(sub, (ast.MatchAs, ast.MatchStar)) and sub.name:
                                local_defs.add(sub.name)
                            elif isinstance(sub, ast.MatchMapping) and sub.rest:
                                local_defs.add(sub.rest)
                        hoist(st.body)
                    else:
                        for sub in ast.walk(st):
                            if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                                continue
                            if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                                local_defs.add(sub.id)
                            elif isinstance(sub, ast.NamedExpr):
                                local_defs.add(sub.target.id)

            hoist(body)
            all_visible = set(builtin_names) | local_defs
            for sc in outer_scopes:
                all_visible |= sc
            if "*" in all_visible:
                return

            def check_expr(expr, vis: set[str]) -> None:
                if expr is None:
                    return
                if isinstance(expr, ast.Name) and isinstance(expr.ctx, ast.Load):
                    if expr.id not in vis:
                        issues.append((str(path), expr.lineno, expr.id))
                elif isinstance(expr, ast.Lambda):
                    args = {
                        a.arg for a in expr.args.posonlyargs + expr.args.args + expr.args.kwonlyargs
                    }
                    if expr.args.vararg:
                        args.add(expr.args.vararg.arg)
                    if expr.args.kwarg:
                        args.add(expr.args.kwarg.arg)
                    for d in expr.args.defaults + expr.args.kw_defaults:
                        check_expr(d, vis)
                    check_expr(expr.body, vis | args)
                elif isinstance(expr, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                    cvis = set(vis)
                    for gen in expr.generators:
                        check_expr(gen.iter, cvis)
                        for sub in ast.walk(gen.target):
                            if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                                cvis.add(sub.id)
                        for ifc in gen.ifs:
                            check_expr(ifc, cvis)
                    if isinstance(expr, ast.DictComp):
                        check_expr(expr.key, cvis)
                        check_expr(expr.value, cvis)
                    else:
                        check_expr(expr.elt, cvis)
                else:
                    for ch in ast.iter_child_nodes(expr):
                        check_expr(ch, vis)

            next_outer = outer_scopes if is_class else outer_scopes + [local_defs]
            for st in body:
                if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for d in st.decorator_list:
                        check_expr(d, all_visible)
                    for d in st.args.defaults + st.args.kw_defaults:
                        check_expr(d, all_visible)
                    fargs = {
                        a.arg for a in st.args.posonlyargs + st.args.args + st.args.kwonlyargs
                    }
                    if st.args.vararg:
                        fargs.add(st.args.vararg.arg)
                    if st.args.kwarg:
                        fargs.add(st.args.kwarg.arg)
                    walk_scope(st.body, next_outer + [fargs])
                elif isinstance(st, ast.ClassDef):
                    for d in st.decorator_list:
                        check_expr(d, all_visible)
                    for b in st.bases:
                        check_expr(b, all_visible)
                    for kw in st.keywords:
                        check_expr(kw.value, all_visible)
                    walk_scope(st.body, next_outer, is_class=True)
                else:
                    def walk_stmt(node) -> None:
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                            walk_scope([node], next_outer)
                            return
                        if isinstance(node, ast.AnnAssign):
                            check_expr(node.target, all_visible)
                            check_expr(node.value, all_visible)
                            return
                        if isinstance(node, ast.expr):
                            check_expr(node, all_visible)
                            return
                        for ch in ast.iter_child_nodes(node):
                            walk_stmt(ch)

                    walk_stmt(st)

        walk_scope(tree.body, [])

    app_dir = Path(__file__).resolve().parents[1] / "app"
    for py_file in sorted(app_dir.rglob("*.py")):
        check_file(py_file)
    assert issues == [], f"Undefined names (F821) detected: {issues}"
