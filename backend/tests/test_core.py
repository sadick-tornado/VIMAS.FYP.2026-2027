from datetime import datetime
from zoneinfo import ZoneInfo
from app.core.security import create_access_token, decrypt_secret, encrypt_secret, hash_password, read_access_token, verify_password
from app.services.rules.engine import RuleEngine
from app.services.monitoring.tracking import CentroidTracker

def test_password_hash_and_token_roundtrip():
    hashed=hash_password("long-demo-password")
    assert hashed.startswith("scrypt$") and verify_password("long-demo-password",hashed)
    assert not verify_password("wrong-password",hashed)
    token=create_access_token("user-1",expires_minutes=5)
    assert read_access_token(token)=="user-1"
    assert read_access_token(token+"x") is None

def test_camera_secret_encryption_roundtrip():
    encrypted=encrypt_secret("camera-password")
    assert encrypted and encrypted!="camera-password"
    assert decrypt_secret(encrypted)=="camera-password"
    assert decrypt_secret(None) is None

def test_polygon_and_schedule():
    polygon=[[.1,.1],[.9,.1],[.9,.9],[.1,.9]]
    assert RuleEngine.contains((.5,.5),polygon)
    assert not RuleEngine.contains((.95,.5),polygon)
    rule=RuleEngine()
    schedule={"timezone":"Europe/London","days":[0],"start_time":"08:00","end_time":"17:00"}
    assert rule.schedule_active(schedule,datetime(2026,1,5,10,tzinfo=ZoneInfo("Europe/London")))
    assert not rule.schedule_active(schedule,datetime(2026,1,5,20,tzinfo=ZoneInfo("Europe/London")))

def test_rule_evaluation_and_cooldown():
    engine=RuleEngine();det=[{"class_name":"person","confidence":.9,"tracking_id":"t1","bbox":{"x1":.4,"y1":.4,"x2":.6,"y2":.6}}]
    rules=[{"id":"r1","name":"Restricted person","rule_type":"object_presence","enabled":True,"target_classes":["person"],"camera_ids":["c1"],"cooldown_seconds":30,"severity":"high"}]
    first=engine.evaluate("c1",det,rules,[],at=datetime(2026,1,1,tzinfo=ZoneInfo("UTC")))
    second=engine.evaluate("c1",det,rules,[],at=datetime(2026,1,1,0,0,10,tzinfo=ZoneInfo("UTC")))
    assert len(first)==1 and first[0].severity=="high"
    assert second==[]

def test_tracker_assigns_stable_temporary_ids():
    tracker=CentroidTracker()
    first=tracker.update([{"class_name":"person","bbox":{"x1":.1,"y1":.1,"x2":.2,"y2":.2}}],now=1)
    second=tracker.update([{"class_name":"person","bbox":{"x1":.11,"y1":.1,"x2":.21,"y2":.2}}],now=2)
    assert first[0]["tracking_id"]==second[0]["tracking_id"]

def test_proximity_requires_both_configured_model_classes():
    engine=RuleEngine()
    person={"class_name":"person","confidence":.91,"tracking_id":"p1","bbox":{"x1":.40,"y1":.40,"x2":.50,"y2":.50}}
    hazard={"class_name":"snake","confidence":.88,"tracking_id":"s1","bbox":{"x1":.51,"y1":.40,"x2":.61,"y2":.50}}
    rule={"id":"near","name":"Potential proximity","rule_type":"proximity","enabled":True,"camera_ids":["cam"],"target_classes":["person"],"conditions":{"class_a":"person","class_b":"snake","distance_threshold":.2},"cooldown_seconds":10}
    assert len(engine.evaluate("cam",[person,hazard],[rule],[]))==1
    assert engine.evaluate("cam",[person],[rule],[])==[]
