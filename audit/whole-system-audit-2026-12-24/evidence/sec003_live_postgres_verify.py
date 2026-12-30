"""SEC-003 live PostgreSQL verification. Uses temporary 'sec003_pg_live_*' rows, isolated temp storage,
and removes every temporary row afterwards; asserts before/after row counts are identical."""
import shutil, sys, tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from sqlalchemy import bindparam, create_engine, func, select, text
from sqlalchemy.orm import sessionmaker
from app.core.config import settings
from app.database.models import (CaseSourceLink, Detection, Event, EventDetection, EventTrack, EvidenceAsset,
    IncidentCase, MediaSource, ModelSnapshot, ObjectTrack, ReviewRecord, User, VehicleSighting, VideoAnalysisJob)
from app.services.analysis.jobs import AnalysisManager
from app.services.observations import authorization as authz

eng = create_engine(settings.database_url)
SF = sessionmaker(bind=eng, expire_on_commit=False, autoflush=False)
TABLES = ["events","detections","object_tracks","evidence_assets","review_records","vehicle_sightings",
          "incident_cases","case_source_links","event_detections","event_tracks","video_analysis_jobs",
          "media_sources","model_snapshots","users"]
def counts():
    with eng.connect() as c:
        return {t: c.execute(text(f"select count(*) from {t}")).scalar() for t in TABLES}

tmp = Path(tempfile.mkdtemp(prefix="sec003_pg_live_storage_")).resolve()
settings.storage_dir = tmp
(tmp/"uploads"/"sources").mkdir(parents=True); (tmp/"evidence"/"vehicles").mkdir(parents=True)
TAG = "sec003_pg_live_" + uuid4().hex[:8]
before = counts(); print("BEFORE", before)
created = {"users": [], "jobs": [], "src": [], "snap": [], "cases": []}
results = []
def check(name, cond):
    results.append((name, bool(cond))); print(("PASS " if cond else "FAIL ") + name)

def seed(db, owner_id, tag):
    now = datetime.now(timezone.utc)
    vid = tmp/"uploads"/"sources"/f"{tag}.mp4"; vc = tmp/"evidence"/"vehicles"/f"veh_{tag}.jpg"; pc = tmp/"evidence"/"vehicles"/f"plt_{tag}.jpg"
    vid.write_bytes(b"x"); vc.write_bytes(b"\xff\xd8veh"); pc.write_bytes(b"\xff\xd8plt")
    snap = ModelSnapshot(id=str(uuid4()), snapshot_hash=uuid4().hex+uuid4().hex, model_name=TAG, model_role="general",
        model_format="onnx", confidence_threshold=0.35, iou_threshold=0.45, input_size=640, class_map={"2":"car"})
    src = MediaSource(id=str(uuid4()), source_fingerprint=f"{TAG}:{tag}:{uuid4()}", source_type="UPLOADED_VIDEO",
        display_name=vid.name, storage_domain="storage", original_key=f"uploads/sources/{vid.name}", created_by_id=owner_id)
    job = VideoAnalysisJob(id=str(uuid4()), user_id=owner_id, source_id=src.id, source_filename=vid.name, video_path=str(vid),
        original_video_path=str(vid), model_name=TAG, model_role="general", model_format="onnx", model_path="x.onnx",
        confidence=0.35, sampling_fps=2.0, inference_config={}, state="COMPLETED")
    db.add_all([snap, src]); db.flush(); db.add(job); db.flush()
    kw = dict(job_id=job.id, visibility_scope="PRIVATE_JOB", owner_user_id=owner_id)
    det = Detection(id=str(uuid4()), idempotency_key=f"{TAG}:{tag}:{uuid4()}", source_id=src.id, model_snapshot_id=snap.id, model_role="general",
        class_id=2, class_name="car", confidence=0.9, bbox_x1=.1,bbox_y1=.1,bbox_x2=.5,bbox_y2=.5, frame_width=640, frame_height=480,
        source_frame_index=1, source_timestamp_s=.5, observed_at=now, **kw)
    tr = ObjectTrack(id=str(uuid4()), track_scope=f"job:{job.id}", tracker_track_id=f"T-{tag}", tracker_type="iou", source_id=src.id,
        model_snapshot_id=snap.id, model_role="general", class_id=2, class_name="car", observation_count=1, first_timestamp_s=.5,
        last_timestamp_s=.5, first_observed_at=now, last_observed_at=now, **kw)
    ev = Event(id=str(uuid4()), event_type="vehicle_watchlist_match", title=f"{TAG} {tag}", severity="high", status="proposed",
        object_class="car", source_id=src.id, model_snapshot_id=snap.id, occurred_at=now, **kw)
    db.add_all([det, tr, ev]); db.flush()
    va = EvidenceAsset(id=str(uuid4()), asset_type="SNAPSHOT_IMAGE", mime_type="image/jpeg", display_name=vc.name, storage_domain="storage",
        storage_key=f"evidence/vehicles/{vc.name}", source_id=src.id, event_id=ev.id, created_by_id=owner_id, **kw)
    pa = EvidenceAsset(id=str(uuid4()), asset_type="SNAPSHOT_IMAGE", mime_type="image/jpeg", display_name=pc.name, storage_domain="storage",
        storage_key=f"evidence/vehicles/{pc.name}", source_id=src.id, event_id=ev.id, created_by_id=owner_id, **kw)
    db.add_all([va, pa]); db.flush()
    vs = VehicleSighting(id=str(uuid4()), source_scope_key=f"job:{job.id}:T-{tag}", source_id=src.id, track_id=tr.id, event_id=ev.id,
        created_by_id=owner_id, first_seen_at=now, last_seen_at=now, normalized_plate="T 000 TST", plate_compact="T000TST",
        plate_format_valid=True, vehicle_crop_evidence_id=va.id, plate_crop_evidence_id=pa.id, **kw)
    rv = ReviewRecord(id=str(uuid4()), target_type="EVENT", target_id=ev.id, event_id=ev.id, source_id=src.id, reviewer_id=owner_id,
        action="ADD_NOTE", notes=TAG, **kw)
    db.add_all([vs, rv]); db.flush()
    db.add_all([EventDetection(event_id=ev.id, detection_id=det.id, link_role="peak"), EventTrack(event_id=ev.id, track_id=tr.id)])
    db.commit()
    created["jobs"].append(job.id); created["src"].append(src.id); created["snap"].append(snap.id)
    return dict(job=job.id, ev=ev.id, det=det.id, tr=tr.id, va=va.id, pa=pa.id, vs=vs.id, rv=rv.id, vc=vc, pc=pc, vid=vid)

ok = False
try:
    with SF() as db:
        owner = User(id=str(uuid4()), name=TAG+"_owner", email=f"{TAG}_owner@example.invalid", password_hash="x", role="operator", is_active=True)
        other = User(id=str(uuid4()), name=TAG+"_other", email=f"{TAG}_other@example.invalid", password_hash="x", role="operator", is_active=True)
        db.add_all([owner, other]); db.commit()
        created["users"] += [owner.id, other.id]
        mgr = AnalysisManager(session_factory=SF)

        # Scenario A: unlinked private job -> everything purged + crops unlinked
        A = seed(db, owner.id, "A")
        check("A: crops exist before delete", A["vc"].is_file() and A["pc"].is_file())
        check("A: delete_job returns True", mgr.delete_job(A["job"], owner.id) is True)
        with SF() as s:
            check("A: all derived rows purged", all(s.get(m, i) is None for m, i in
                [(Event,A["ev"]),(Detection,A["det"]),(ObjectTrack,A["tr"]),(EvidenceAsset,A["va"]),(EvidenceAsset,A["pa"]),(VehicleSighting,A["vs"]),(ReviewRecord,A["rv"])]))
        check("A: crop files removed from disk", not A["vc"].exists() and not A["pc"].exists() and not A["vid"].exists())

        # Scenario B: case-linked private job -> rows retained but still PRIVATE_JOB/owner, invisible to other user
        B = seed(db, owner.id, "B")
        case = IncidentCase(id=str(uuid4()), reference_code=f"CASE-PGLIVE-{uuid4().hex[:6].upper()}", title=TAG, category="SECURITY_REVIEW",
            priority="HIGH", status="OPEN", created_by_id=owner.id) if hasattr(IncidentCase, "created_by_id") else \
            IncidentCase(id=str(uuid4()), reference_code=f"CASE-PGLIVE-{uuid4().hex[:6].upper()}", title=TAG, category="SECURITY_REVIEW", priority="HIGH", status="OPEN")
        db.add(case); db.flush(); created["cases"].append(case.id)
        db.add(CaseSourceLink(id=str(uuid4()), case_id=case.id, source_type="F02_EVENT", event_id=B["ev"])); db.commit()
        check("B: delete_job returns True", mgr.delete_job(B["job"], owner.id) is True)
        with SF() as s:
            ev = s.get(Event, B["ev"]); tr = s.get(ObjectTrack, B["tr"]); vs = s.get(VehicleSighting, B["vs"]); va = s.get(EvidenceAsset, B["va"]); cs = s.get(IncidentCase, case.id)
            check("B: retained rows exist with job_id NULL (ON DELETE SET NULL on PG)", ev and tr and vs and va and ev.job_id is None and tr.job_id is None and vs.job_id is None and va.job_id is None)
            check("B: retained rows stay PRIVATE_JOB w/ owner", all(r.visibility_scope=="PRIVATE_JOB" and r.owner_user_id==owner.id for r in (ev,tr,vs,va,cs)))
            check("B: crops retained on disk", B["vc"].is_file() and B["pc"].is_file())
            for nm, model, cond_fn in (("events",Event,authz.visible_event_condition),):
                n_other = s.scalar(select(func.count()).select_from(model).where(model.id==B["ev"], cond_fn(other)))
                n_owner = s.scalar(select(func.count()).select_from(model).where(model.id==B["ev"], cond_fn(owner)))
                check("B: other user sees 0 retained events on PG", n_other == 0)
                check("B: owner sees retained event on PG", n_owner == 1)
            for nm, model, rid, fn in (("tracks",ObjectTrack,B["tr"],"visible_track_condition"),("detections",Detection,B["det"],"visible_detection_condition"),
                                       ("evidence",EvidenceAsset,B["va"],"visible_evidence_condition"),("sightings",VehicleSighting,B["vs"],"visible_vehicle_sighting_condition"),
                                       ("cases",IncidentCase,case.id,"visible_case_condition")):
                f = getattr(authz, fn, None)
                if f is None: check(f"B: {nm} condition fn {fn} exists", False); continue
                n_other = s.scalar(select(func.count()).select_from(model).where(model.id==rid, f(other)))
                n_owner = s.scalar(select(func.count()).select_from(model).where(model.id==rid, f(owner)))
                check(f"B: other user sees 0 retained {nm} on PG", n_other == 0)
                check(f"B: owner sees retained {nm} on PG", n_owner == 1)
    ok = all(r for _, r in results)
finally:
    with eng.begin() as c:
        ids = lambda k: tuple(created[k]) or ("",)
        jobs, srcs, snaps, users, cases = ids("jobs"), ids("src"), ids("snap"), ids("users"), ids("cases")
        for sql in (
            "delete from case_source_links where case_id in :cases",
            "delete from case_activities where case_id in :cases",
            "delete from incident_cases where id in :cases",
            "delete from vehicle_sightings where source_id in :srcs",
            "delete from review_records where source_id in :srcs",
            "delete from event_detections where event_id in (select id from events where source_id in :srcs)",
            "delete from event_tracks where event_id in (select id from events where source_id in :srcs)",
            "delete from evidence_assets where source_id in :srcs",
            "delete from events where source_id in :srcs",
            "delete from detections where source_id in :srcs",
            "delete from object_tracks where source_id in :srcs",
            "delete from video_analysis_jobs where id in :jobs",
            "delete from media_sources where id in :srcs",
            "delete from model_snapshots where id in :snaps",
            "delete from audit_logs where user_id in :users",
            "delete from users where id in :users"):
            try:
                with c.begin_nested():
                    params = dict(cases=list(cases), srcs=list(srcs), jobs=list(jobs), snaps=list(snaps), users=list(users))
                    stmt = text(sql).bindparams(*[bindparam(k, expanding=True) for k in params if f":{k}" in sql])
                    c.execute(stmt, params)
            except Exception as e:
                print("cleanup note:", sql.split()[2], type(e).__name__, str(e).splitlines()[0][:120])
    shutil.rmtree(tmp, ignore_errors=True)
    after = counts(); print("AFTER ", after)
    same = before == after
    print("COUNTS_IDENTICAL", same, "| TEST_OK", ok)
    sys.exit(0 if (same and ok) else 1)
