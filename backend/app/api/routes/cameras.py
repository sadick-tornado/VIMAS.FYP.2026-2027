"""Camera management endpoints. Connection tests actually open a source and read a frame."""
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit
from fastapi import APIRouter, Depends, HTTPException
from pydantic import AliasChoices, BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.api.dependencies import current_user
from app.core.permissions import require_permission
from app.core.security import decrypt_secret, encrypt_secret
from app.database.models import Camera, User
from app.database.session import get_db

router = APIRouter(prefix="/api/cameras", tags=["cameras"])
class CameraInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    source_type: str | None = Field(default=None, pattern="^(webcam|rtsp|ip|video)$")
    source_uri: str = Field(validation_alias=AliasChoices("source_uri", "source", "url"), min_length=1, max_length=2048)
    username: str | None = None
    password: str | None = None
    location: str = "Unassigned"
    description: str | None = None
    enabled: bool = True


def _source_parts(data: CameraInput):
    """Infer source kind and remove inline RTSP credentials before persistence."""
    uri=data.source_uri.strip(); username=data.username; password=data.password
    if not data.source_type:
        if uri.isdigit(): kind="webcam"
        elif uri.lower().startswith("rtsp://"): kind="rtsp"
        elif uri.lower().startswith(("http://","https://")): kind="ip"
        elif Path(uri).expanduser().is_file(): kind="video"
        else: raise HTTPException(422,"Use a webcam index, local video path, or RTSP/HTTP camera URL")
    else: kind=data.source_type
    if kind in {"rtsp","ip"}:
        try:
            p=urlsplit(uri)
            if p.username is not None or p.password is not None:
                username=username or p.username
                password=password or p.password
                host=p.hostname or ""
                if p.port:host+=f":{p.port}"
                uri=urlunsplit((p.scheme,host,p.path,p.query,p.fragment))
        except ValueError as exc:raise HTTPException(422,f"Invalid camera URL: {exc}")
        if not uri.startswith(("rtsp://","http://","https://")):
            raise HTTPException(422,"RTSP/IP sources must use rtsp://, http://, or https://")
    elif kind=="webcam":
        try:
            if int(uri)<0:raise ValueError
        except ValueError:raise HTTPException(422,"Webcam source must be a non-negative device index")
    elif kind=="video" and not Path(uri).expanduser().is_file():
        raise HTTPException(422,"Local video file does not exist")
    return kind,uri,username,password


def as_dict(c: Camera):
    display_uri = c.source_uri if c.source_type in ("webcam", "video") else _redact_uri(c.source_uri)
    return {"id": c.id, "name": c.name, "source_type": c.source_type, "source_uri": display_uri, "source": display_uri, "url": display_uri, "username": c.username, "location": c.location, "description": c.description, "enabled": c.enabled, "status": c.status, "last_connected_at": c.last_connected_at.isoformat() if c.last_connected_at else None, "last_error": c.last_error}


def _redact_uri(uri: str) -> str:
    try:
        p = urlsplit(uri)
        if p.password is not None or p.username is not None:
            host = p.hostname or ""
            if p.port: host += f":{p.port}"
            return urlunsplit((p.scheme, host, p.path, p.query, p.fragment))
    except ValueError: pass
    return uri


def _cv_uri(camera: Camera) -> str | int:
    if camera.source_type == "webcam":
        try: return int(camera.source_uri)
        except ValueError: raise HTTPException(422, "Webcam source_uri must be a device index, such as 0")
    if camera.source_type == "video": return camera.source_uri
    p = urlsplit(camera.source_uri)
    if camera.username or decrypt_secret(camera.password_encrypted):
        user = quote(camera.username or "", safe="")
        password = quote(decrypt_secret(camera.password_encrypted) or "", safe="")
        host = p.hostname or ""
        if p.port: host += f":{p.port}"
        netloc = f"{user}:{password}@{host}" if user else host
        return urlunsplit((p.scheme, netloc, p.path, p.query, p.fragment))
    return camera.source_uri


def test_source(camera: Camera):
    try: import cv2
    except ImportError: return False, "OpenCV is not installed"
    try:
        cap = cv2.VideoCapture(_cv_uri(camera))
        try:
            if not cap.isOpened(): return False, "OpenCV could not open this source"
            ok, frame = cap.read()
            if not ok or frame is None: return False, "Source opened but no frame could be read"
            height, width = frame.shape[:2]
            return True, f"Connected; received {width}×{height} frame"
        finally: cap.release()
    except Exception as exc: return False, f"Connection failed: {exc}"


@router.get("")
def list_cameras(db: Session = Depends(get_db), _: User = Depends(current_user)):
    return [as_dict(c) for c in db.scalars(select(Camera).order_by(Camera.created_at.desc())).all()]

@router.post("", status_code=201)
def add_camera(data: CameraInput, db: Session = Depends(get_db), user: User = Depends(require_permission("cameras.manage"))):
    kind,uri,username,password=_source_parts(data)
    cam = Camera(name=data.name.strip(), source_type=kind, source_uri=uri, username=username, password_encrypted=encrypt_secret(password), location=data.location, description=data.description, enabled=data.enabled)
    db.add(cam); db.commit(); db.refresh(cam)
    return as_dict(cam)

@router.post("/{camera_id}/test")
def test_camera(camera_id: str, db: Session = Depends(get_db), user: User = Depends(require_permission("cameras.manage"))):
    cam = db.get(Camera, camera_id)
    if not cam: raise HTTPException(404, "Camera not found")
    success, message = test_source(cam)
    cam.status = "online" if success else "offline"
    cam.last_error = None if success else message
    cam.last_connected_at = datetime.now(timezone.utc) if success else cam.last_connected_at
    db.commit()
    return {"success": success, "status": cam.status, "message": message}

@router.put("/{camera_id}")
@router.patch("/{camera_id}")
def update_camera(camera_id: str, data: CameraInput, db: Session = Depends(get_db), user: User = Depends(require_permission("cameras.manage"))):
    cam = db.get(Camera, camera_id)
    if not cam: raise HTTPException(404, "Camera not found")
    kind,uri,username,password=_source_parts(data)
    cam.name=data.name.strip(); cam.source_type=kind; cam.source_uri=uri
    if username is not None: cam.username=username
    if password is not None: cam.password_encrypted=encrypt_secret(password)
    cam.location=data.location;cam.description=data.description;cam.enabled=data.enabled
    db.commit(); db.refresh(cam)
    return as_dict(cam)

@router.delete("/{camera_id}", status_code=204)
def delete_camera(camera_id: str, db: Session = Depends(get_db), user: User = Depends(require_permission("cameras.manage"))):
    cam = db.get(Camera, camera_id)
    if not cam: raise HTTPException(404, "Camera not found")
    db.delete(cam); db.commit()

@router.get("/{camera_id}/status")
def camera_status(camera_id: str, db: Session = Depends(get_db), _: User = Depends(current_user)):
    cam = db.get(Camera, camera_id)
    if not cam: raise HTTPException(404, "Camera not found")
    return as_dict(cam)
