"""CRUD endpoints for monitoring rules and camera safety zones."""
from fastapi import APIRouter, Depends, HTTPException
from app.core.permissions import require_permission
from app.core.tenancy import assert_site_access, site_scope_sql_condition
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.api.dependencies import current_user
from app.database.models import Camera, MonitoringRule, User, Zone
from app.database.session import get_db

router = APIRouter(tags=["rules and zones"])
class RuleInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    rule_type: str = Field(default="object_presence", pattern="^(restricted_zone|object_presence|time_schedule|line_crossing|proximity)$")
    description: str | None = None
    camera_ids: list[str] = []
    zone_id: str | None = None
    target_classes: list[str] = []
    conditions: dict = {}
    schedule: dict = {}
    severity: str = "attention"
    cooldown_seconds: int = Field(default=60, ge=0, le=86400)
    enabled: bool = True
class RulePatchInput(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    rule_type: str | None = Field(default=None, pattern="^(restricted_zone|object_presence|time_schedule|line_crossing|proximity)$")
    description: str | None = None
    camera_ids: list[str] | None = None
    zone_id: str | None = None
    target_classes: list[str] | None = None
    conditions: dict | None = None
    schedule: dict | None = None
    severity: str | None = None
    cooldown_seconds: int | None = Field(default=None, ge=0, le=86400)
    enabled: bool | None = None


class ZoneInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    camera_id: str
    polygon: list[tuple[float, float]] = Field(min_length=3)
    zone_type: str = "restricted"
    description: str | None = None
    enabled: bool = True


class ZonePatchInput(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    camera_id: str | None = None
    polygon: list[tuple[float, float]] | None = Field(default=None, min_length=3)
    zone_type: str | None = None
    description: str | None = None
    enabled: bool | None = None

def rule_dict(r): return {"id":r.id,"name":r.name,"rule_type":r.rule_type,"description":r.description,"camera_ids":r.camera_ids,"zone_id":r.zone_id,"target_classes":r.target_classes,"conditions":r.conditions,"schedule":r.schedule,"severity":r.severity,"cooldown_seconds":r.cooldown_seconds,"enabled":r.enabled}
def zone_dict(z): return {"id":z.id,"name":z.name,"camera_id":z.camera_id,"polygon":z.polygon,"zone_type":z.zone_type,"description":z.description,"enabled":z.enabled}

@router.get("/api/rules")
def list_rules(db: Session=Depends(get_db), _:User=Depends(current_user)): return [rule_dict(x) for x in db.scalars(select(MonitoringRule)).all()]
@router.post("/api/rules", status_code=201)
def create_rule(data:RuleInput, db:Session=Depends(get_db), _:User=Depends(require_permission("rules.manage"))):
    if data.zone_id is not None and db.get(Zone, data.zone_id) is None:
        raise HTTPException(404, "Zone not found")
    obj=MonitoringRule(**data.model_dump()); db.add(obj); db.commit(); db.refresh(obj); return rule_dict(obj)
@router.patch("/api/rules/{item_id}")
def update_rule(item_id:str,data:RulePatchInput,db:Session=Depends(get_db),_:User=Depends(require_permission("rules.manage"))):
    obj=db.get(MonitoringRule,item_id)
    if not obj: raise HTTPException(404,"Rule not found")
    patch = data.model_dump(exclude_unset=True)
    if "zone_id" in patch and patch["zone_id"] is not None and db.get(Zone, patch["zone_id"]) is None:
        raise HTTPException(404, "Zone not found")
    for k,v in patch.items(): setattr(obj,k,v)
    db.commit(); db.refresh(obj); return rule_dict(obj)
@router.delete("/api/rules/{item_id}",status_code=204)
def delete_rule(item_id:str,db:Session=Depends(get_db),_:User=Depends(require_permission("rules.manage"))):
    obj=db.get(MonitoringRule,item_id)
    if not obj: raise HTTPException(404,"Rule not found")
    db.delete(obj); db.commit()
@router.get("/api/zones")
def list_zones(db:Session=Depends(get_db), user:User=Depends(current_user)):
    stmt = select(Zone)
    site_cond = site_scope_sql_condition(Camera.site_id, user, allow_null=True)
    if site_cond is not None:
        stmt = stmt.join(Camera, Camera.id == Zone.camera_id).where(site_cond)
    return [zone_dict(x) for x in db.scalars(stmt).all()]
@router.post("/api/zones",status_code=201)
def create_zone(data:ZoneInput,db:Session=Depends(get_db), user:User=Depends(require_permission("rules.manage"))):
    cam = db.get(Camera,data.camera_id)
    if not cam: raise HTTPException(404,"Camera not found")
    if cam.site_id:
        assert_site_access(db, user, cam.site_id)
    for x,y in data.polygon:
        if not (0 <= x <= 1 and 0 <= y <= 1): raise HTTPException(422,"Polygon points must be normalized between 0 and 1")
    obj=Zone(**data.model_dump()); db.add(obj); db.commit(); db.refresh(obj); return zone_dict(obj)
@router.patch("/api/zones/{item_id}")
def update_zone(item_id:str,data:ZonePatchInput,db:Session=Depends(get_db),user:User=Depends(require_permission("rules.manage"))):
    obj=db.get(Zone,item_id)
    if not obj: raise HTTPException(404,"Zone not found")
    cam = db.get(Camera, obj.camera_id)
    if cam is not None and cam.site_id:
        assert_site_access(db, user, cam.site_id)
    patch = data.model_dump(exclude_unset=True)
    if "camera_id" in patch and patch["camera_id"] is not None:
        target_cam = db.get(Camera, patch["camera_id"])
        if target_cam is None:
            raise HTTPException(404, "Camera not found")
        if target_cam.site_id:
            assert_site_access(db, user, target_cam.site_id)
    if "polygon" in patch and patch["polygon"] is not None:
        for x,y in patch["polygon"]:
            if not (0 <= x <= 1 and 0 <= y <= 1): raise HTTPException(422,"Polygon points must be normalized between 0 and 1")
    for k,v in patch.items(): setattr(obj,k,v)
    db.commit(); db.refresh(obj); return zone_dict(obj)
@router.delete("/api/zones/{item_id}",status_code=204)
def delete_zone(item_id:str,db:Session=Depends(get_db),user:User=Depends(require_permission("rules.manage"))):
    obj=db.get(Zone,item_id)
    if not obj: raise HTTPException(404,"Zone not found")
    cam = db.get(Camera, obj.camera_id)
    if cam is not None and cam.site_id:
        assert_site_access(db, user, cam.site_id)
    dependent_rule = db.scalar(
        select(MonitoringRule.id).where(MonitoringRule.zone_id == item_id).limit(1)
    )
    if dependent_rule is not None:
        raise HTTPException(
            409,
            "Cannot delete zone while monitoring rules reference it; update or delete dependent rules first.",
        )
    try:
        db.delete(obj)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            409,
            "Cannot delete zone because dependent records still reference it.",
        ) from exc
