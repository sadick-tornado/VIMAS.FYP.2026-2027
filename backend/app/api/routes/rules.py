"""CRUD endpoints for monitoring rules and camera safety zones."""
from fastapi import APIRouter, Depends, HTTPException
from app.core.permissions import require_permission
from pydantic import BaseModel, Field
from sqlalchemy import select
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
class ZoneInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    camera_id: str
    polygon: list[tuple[float, float]] = Field(min_length=3)
    zone_type: str = "restricted"
    description: str | None = None
    enabled: bool = True

def rule_dict(r): return {"id":r.id,"name":r.name,"rule_type":r.rule_type,"description":r.description,"camera_ids":r.camera_ids,"zone_id":r.zone_id,"target_classes":r.target_classes,"conditions":r.conditions,"schedule":r.schedule,"severity":r.severity,"cooldown_seconds":r.cooldown_seconds,"enabled":r.enabled}
def zone_dict(z): return {"id":z.id,"name":z.name,"camera_id":z.camera_id,"polygon":z.polygon,"zone_type":z.zone_type,"description":z.description,"enabled":z.enabled}

@router.get("/api/rules")
def list_rules(db: Session=Depends(get_db), _:User=Depends(current_user)): return [rule_dict(x) for x in db.scalars(select(MonitoringRule)).all()]
@router.post("/api/rules", status_code=201)
def create_rule(data:RuleInput, db:Session=Depends(get_db), _:User=Depends(require_permission("rules.manage"))):
    obj=MonitoringRule(**data.model_dump()); db.add(obj); db.commit(); db.refresh(obj); return rule_dict(obj)
@router.patch("/api/rules/{item_id}")
def update_rule(item_id:str,data:RuleInput,db:Session=Depends(get_db),_:User=Depends(require_permission("rules.manage"))):
    obj=db.get(MonitoringRule,item_id)
    if not obj: raise HTTPException(404,"Rule not found")
    for k,v in data.model_dump().items(): setattr(obj,k,v)
    db.commit(); db.refresh(obj); return rule_dict(obj)
@router.delete("/api/rules/{item_id}",status_code=204)
def delete_rule(item_id:str,db:Session=Depends(get_db),_:User=Depends(require_permission("rules.manage"))):
    obj=db.get(MonitoringRule,item_id)
    if not obj: raise HTTPException(404,"Rule not found")
    db.delete(obj); db.commit()
@router.get("/api/zones")
def list_zones(db:Session=Depends(get_db),_:User=Depends(current_user)): return [zone_dict(x) for x in db.scalars(select(Zone)).all()]
@router.post("/api/zones",status_code=201)
def create_zone(data:ZoneInput,db:Session=Depends(get_db),_:User=Depends(require_permission("rules.manage"))):
    if not db.get(Camera,data.camera_id): raise HTTPException(404,"Camera not found")
    for x,y in data.polygon:
        if not (0 <= x <= 1 and 0 <= y <= 1): raise HTTPException(422,"Polygon points must be normalized between 0 and 1")
    obj=Zone(**data.model_dump()); db.add(obj); db.commit(); db.refresh(obj); return zone_dict(obj)
@router.patch("/api/zones/{item_id}")
def update_zone(item_id:str,data:ZoneInput,db:Session=Depends(get_db),_:User=Depends(require_permission("rules.manage"))):
    obj=db.get(Zone,item_id)
    if not obj: raise HTTPException(404,"Zone not found")
    for x,y in data.polygon:
        if not (0 <= x <= 1 and 0 <= y <= 1): raise HTTPException(422,"Polygon points must be normalized between 0 and 1")
    for k,v in data.model_dump().items(): setattr(obj,k,v)
    db.commit(); db.refresh(obj); return zone_dict(obj)
@router.delete("/api/zones/{item_id}",status_code=204)
def delete_zone(item_id:str,db:Session=Depends(get_db),_:User=Depends(require_permission("rules.manage"))):
    obj=db.get(Zone,item_id)
    if not obj: raise HTTPException(404,"Zone not found")
    db.delete(obj); db.commit()
