"""Incident/event API. Only events emitted by real rules or marked demo are shown."""
from datetime import datetime
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.api.dependencies import current_user
from app.core.permissions import require_permission
from app.core.config import settings
from app.database.models import Event, User
from app.database.session import get_db

router=APIRouter(prefix="/api/events",tags=["events"])
class EventUpdate(BaseModel): status:str

def event_dict(e):
    stamp=e.occurred_at.isoformat()
    return {"id":e.id,"camera_id":e.camera_id,"rule_id":e.rule_id,"object_class":e.object_class,"confidence":e.confidence,"severity":e.severity,"title":e.title,"explanation":e.explanation,"description":e.explanation,"status":e.status,"snapshot_path":e.snapshot_path,"clip_path":e.clip_path,"metadata":e.metadata_json,"is_demo":e.is_demo,"occurred_at":stamp,"timestamp":stamp,"created_at":stamp,"acknowledged_at":e.acknowledged_at.isoformat() if e.acknowledged_at else None}
@router.get("")
def list_events(search:str|None=None,camera_id:str|None=None,severity:str|None=None,status:str|None=None,from_date:datetime|None=None,to_date:datetime|None=None,limit:int=Query(100,ge=1,le=500),offset:int=Query(0,ge=0),db:Session=Depends(get_db),_:User=Depends(current_user)):
    q=select(Event).order_by(Event.occurred_at.desc())
    if camera_id:q=q.where(Event.camera_id==camera_id)
    if severity:q=q.where(Event.severity==severity)
    if status:q=q.where(Event.status==status)
    if from_date:q=q.where(Event.occurred_at>=from_date)
    if to_date:q=q.where(Event.occurred_at<=to_date)
    if search:q=q.where(Event.title.ilike(f"%{search}%")|Event.explanation.ilike(f"%{search}%"))
    return [event_dict(e) for e in db.scalars(q.offset(offset).limit(limit)).all()]
@router.get("/{event_id}")
def get_event(event_id:str,db:Session=Depends(get_db),_:User=Depends(current_user)):
    e=db.get(Event,event_id)
    if not e:raise HTTPException(404,"Event not found")
    return event_dict(e)
@router.patch("/{event_id}")
def update_event(event_id:str,data:EventUpdate,db:Session=Depends(get_db),user:User=Depends(require_permission("events.update"))):
    if data.status not in {"new","acknowledged","reviewed","resolved","archived"}:raise HTTPException(422,"Invalid event status")
    e=db.get(Event,event_id)
    if not e:raise HTTPException(404,"Event not found")
    e.status=data.status
    if data.status=="acknowledged":e.acknowledged_by=user.id;e.acknowledged_at=datetime.now().astimezone()
    db.commit();db.refresh(e)
    return event_dict(e)
@router.get("/{event_id}/evidence/{kind}")
def evidence(event_id:str,kind:str,db:Session=Depends(get_db),_:User=Depends(current_user)):
    e=db.get(Event,event_id)
    if not e:raise HTTPException(404,"Event not found")
    raw=e.snapshot_path if kind=="snapshot" else e.clip_path if kind=="clip" else None
    if not raw:raise HTTPException(404,"Evidence not available")
    path=Path(raw).resolve()
    root=settings.storage_dir.resolve()
    if root not in path.parents or not path.is_file():raise HTTPException(404,"Evidence file not found")
    return FileResponse(path)
