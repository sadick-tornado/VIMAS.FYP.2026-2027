"""Camera management endpoints. Connection tests actually open a source and read a frame."""
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit
from fastapi import APIRouter, Depends, HTTPException
from pydantic import AliasChoices, BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.api.dependencies import current_user
from app.core.permissions import require_admin
from app.core.security import encrypt_secret
from app.core.tenancy import assert_site_access, site_scope_sql_condition
from app.database.models import Camera, User
from app.database.session import get_db
from app.services.cameras.source_policy import (
    SourcePolicyError,
    confine_video_path,
    runtime_address,
    validate_network_source,
)
from app.services.connectivity.security import (
    CredentialVaultUnconfiguredError,
    redact_secrets,
    resolve_camera_credentials,
)
from app.services.observations.service import validate_f01_context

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
    site_id: str | None = None
    area_id: str | None = None
    site_zone_id: str | None = None
    camera_inventory_id: str | None = None


class CameraPatchInput(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    source_type: str | None = Field(default=None, pattern="^(webcam|rtsp|ip|video)$")
    source_uri: str | None = Field(default=None, validation_alias=AliasChoices("source_uri", "source", "url"), min_length=1, max_length=2048)
    username: str | None = None
    password: str | None = None
    location: str | None = None
    description: str | None = None
    enabled: bool | None = None
    site_id: str | None = None
    area_id: str | None = None
    site_zone_id: str | None = None
    camera_inventory_id: str | None = None


def _format_host_port(hostname: str | None, port: int | None) -> str:
    host = hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"{host}:{port}" if port is not None else host


def _source_parts(data: CameraInput):
    """Infer source kind and remove inline RTSP credentials before persistence."""
    uri=data.source_uri.strip(); username=data.username; password=data.password
    if not data.source_type:
        if uri.isdigit(): kind="webcam"
        elif uri.lower().startswith("rtsp://"): kind="rtsp"
        elif uri.lower().startswith(("http://","https://")): kind="ip"
        elif Path(uri).expanduser().is_file(): kind="video"  # confined below by confine_video_path
        else: raise HTTPException(422,"Use a webcam index, local video path, or RTSP/HTTP camera URL")
    else: kind=data.source_type
    if kind in {"rtsp","ip"}:
        try:
            p=urlsplit(uri)
            scheme = p.scheme.lower()
            if p.username is not None or p.password is not None:
                username=username or p.username
                password=password or p.password
            host_port = _format_host_port(p.hostname, p.port)
            uri=urlunsplit((scheme,host_port,p.path,p.query,p.fragment))
        except ValueError as exc:
            raise HTTPException(422, f"Invalid camera URL: {redact_secrets(str(exc), (username, password))}")
        if not uri.lower().startswith(("rtsp://","http://","https://")):
            raise HTTPException(422,"RTSP/IP sources must use rtsp://, http://, or https://")
    elif kind=="webcam":
        try:
            if int(uri)<0:raise ValueError
        except ValueError:raise HTTPException(422,"Webcam source must be a non-negative device index")
    elif kind=="video":
        try: uri=str(confine_video_path(uri))
        except SourcePolicyError as exc: raise HTTPException(422,str(exc)) from exc
    if kind in {"rtsp","ip"}:
        try: validate_network_source(uri, allow_unresolved=True)
        except SourcePolicyError as exc:
            raise HTTPException(422, redact_secrets(str(exc), (username, password))) from exc
    return kind,uri,username,password


def as_dict(c: Camera, *, redact_for_viewer: bool = False):
    display_uri = c.source_uri if c.source_type in ("webcam", "video") else _redact_uri(c.source_uri)
    payload = {
        "id": c.id,
        "name": c.name,
        "source_type": c.source_type,
        "location": c.location,
        "description": c.description,
        "enabled": c.enabled,
        "status": c.status,
        "site_id": c.site_id,
        "area_id": c.area_id,
        "site_zone_id": c.site_zone_id,
        "camera_inventory_id": c.camera_inventory_id,
        "last_connected_at": c.last_connected_at.isoformat() if c.last_connected_at else None,
    }
    if not redact_for_viewer:
        payload["source_uri"] = display_uri
        payload["source"] = display_uri
        payload["url"] = display_uri
        payload["username"] = c.username
        payload["last_error"] = c.last_error
    return payload


def _redact_uri(uri: str) -> str:
    try:
        p = urlsplit(uri)
        if p.password is not None or p.username is not None:
            host_port = _format_host_port(p.hostname, p.port)
            return urlunsplit((p.scheme.lower(), host_port, p.path, p.query, p.fragment))
    except ValueError: pass
    return uri


def _cv_uri(camera: Camera, db: Session | None = None) -> tuple[str | int, tuple[str | None, str | None]]:
    if camera.source_type == "webcam":
        try: return int(camera.source_uri), (None, None)
        except ValueError: raise HTTPException(422, "Webcam source_uri must be a device index, such as 0")
    if camera.source_type == "video":
        try: return runtime_address("video", camera.source_uri), (None, None)
        except SourcePolicyError as exc: raise HTTPException(422, str(exc)) from exc
    p = urlsplit(camera.source_uri)
    authed = camera.source_uri
    resolved_user, resolved_pwd = resolve_camera_credentials(db, camera)
    if resolved_user or resolved_pwd:
        user = quote(resolved_user or "", safe="")
        password = quote(resolved_pwd or "", safe="")
        host_port = _format_host_port(p.hostname, p.port)
        netloc = f"{user}:{password}@{host_port}" if user else host_port
        authed = urlunsplit((p.scheme.lower(), netloc, p.path, p.query, p.fragment))
    try:
        return runtime_address(camera.source_type, camera.source_uri, authed), (resolved_user, resolved_pwd)
    except SourcePolicyError as exc:
        raise HTTPException(422, redact_secrets(str(exc), (resolved_user, resolved_pwd))) from exc


def test_source(camera: Camera, db: Session | None = None):
    try: import cv2
    except ImportError: return False, "OpenCV is not installed"
    secrets_pair: tuple[str | None, str | None] = (camera.username, None)
    try:
        addr, secrets_pair = _cv_uri(camera, db=db)
        cap = cv2.VideoCapture(addr)
        try:
            if not cap.isOpened(): return False, "OpenCV could not open this source"
            ok, frame = cap.read()
            if not ok or frame is None: return False, "Source opened but no frame could be read"
            height, width = frame.shape[:2]
            return True, f"Connected; received {width}×{height} frame"
        finally: cap.release()
    except Exception as exc:
        return False, f"Connection failed: {redact_secrets(str(exc), secrets_pair)}"


@router.get("")
def list_cameras(db: Session = Depends(get_db), user: User = Depends(current_user)):
    stmt = select(Camera).order_by(Camera.created_at.desc())
    site_cond = site_scope_sql_condition(Camera.site_id, user, allow_null=True)
    if site_cond is not None:
        stmt = stmt.where(site_cond)
    redact = str(user.role or "").lower() == "viewer"
    return [as_dict(c, redact_for_viewer=redact) for c in db.scalars(stmt).all()]

@router.post("", status_code=201)
def add_camera(data: CameraInput, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    kind,uri,username,password=_source_parts(data)
    try:
        ctx = validate_f01_context(
            db,
            site_id=data.site_id,
            area_id=data.area_id,
            site_zone_id=data.site_zone_id,
            camera_inventory_id=data.camera_inventory_id,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        encrypted_pw = encrypt_secret(password)
    except CredentialVaultUnconfiguredError as exc:
        raise HTTPException(503, exc.message) from exc
    cam = Camera(
        name=data.name.strip(),
        source_type=kind,
        source_uri=uri,
        username=username,
        password_encrypted=encrypted_pw,
        location=data.location,
        description=data.description,
        enabled=data.enabled,
        site_id=ctx["site_id"],
        area_id=ctx["area_id"],
        site_zone_id=ctx["site_zone_id"],
        camera_inventory_id=ctx["camera_inventory_id"],
    )
    db.add(cam); db.commit(); db.refresh(cam)
    return as_dict(cam)

@router.post("/{camera_id}/test")
def test_camera(camera_id: str, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    cam = db.get(Camera, camera_id)
    if not cam: raise HTTPException(404, "Camera not found")
    success, message = test_source(cam, db=db)
    resolved_user, resolved_pwd = resolve_camera_credentials(db, cam)
    safe_message = redact_secrets(message, (resolved_user, resolved_pwd))
    cam.status = "online" if success else "offline"
    cam.last_error = None if success else safe_message
    cam.last_connected_at = datetime.now(timezone.utc) if success else cam.last_connected_at
    db.commit()
    return {"success": success, "status": cam.status, "message": safe_message}

@router.put("/{camera_id}")
def update_camera(camera_id: str, data: CameraInput, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    cam = db.get(Camera, camera_id)
    if not cam: raise HTTPException(404, "Camera not found")
    kind,uri,username,password=_source_parts(data)
    if any(v is not None for v in (data.site_id, data.area_id, data.site_zone_id, data.camera_inventory_id)):
        try:
            ctx = validate_f01_context(
                db,
                site_id=data.site_id,
                area_id=data.area_id,
                site_zone_id=data.site_zone_id,
                camera_inventory_id=data.camera_inventory_id,
            )
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        cam.site_id = ctx["site_id"]
        cam.area_id = ctx["area_id"]
        cam.site_zone_id = ctx["site_zone_id"]
        cam.camera_inventory_id = ctx["camera_inventory_id"]
    cam.name=data.name.strip(); cam.source_type=kind; cam.source_uri=uri
    if username is not None: cam.username=username
    if password is not None:
        try:
            cam.password_encrypted = encrypt_secret(password)
        except CredentialVaultUnconfiguredError as exc:
            raise HTTPException(503, exc.message) from exc
    cam.location=data.location;cam.description=data.description;cam.enabled=data.enabled
    db.commit(); db.refresh(cam)
    return as_dict(cam)


@router.patch("/{camera_id}")
def patch_camera(camera_id: str, data: CameraPatchInput, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    """Partial update preserving omitted camera fields (VIMAS-AUD-FNC-004)."""
    cam = db.get(Camera, camera_id)
    if not cam: raise HTTPException(404, "Camera not found")
    patch = data.model_dump(exclude_unset=True)
    if any(k in patch for k in ("source_uri", "source_type", "username", "password")):
        merged_input = CameraInput(
            name=patch.get("name") or cam.name,
            source_type=patch.get("source_type") if "source_type" in patch else (None if "source_uri" in patch else cam.source_type),
            source_uri=patch.get("source_uri") if "source_uri" in patch else cam.source_uri,
            username=patch.get("username") if "username" in patch else cam.username,
            password=patch.get("password"),
        )
        kind, uri, username, password = _source_parts(merged_input)
        cam.source_type = kind
        cam.source_uri = uri
        if "username" in patch or username != cam.username:
            cam.username = username
        if password is not None:
            try:
                cam.password_encrypted = encrypt_secret(password)
            except CredentialVaultUnconfiguredError as exc:
                raise HTTPException(503, exc.message) from exc
    if any(k in patch for k in ("site_id", "area_id", "site_zone_id", "camera_inventory_id")):
        try:
            ctx = validate_f01_context(
                db,
                site_id=patch.get("site_id", cam.site_id),
                area_id=patch.get("area_id", cam.area_id),
                site_zone_id=patch.get("site_zone_id", cam.site_zone_id),
                camera_inventory_id=patch.get("camera_inventory_id", cam.camera_inventory_id),
            )
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        cam.site_id = ctx["site_id"]
        cam.area_id = ctx["area_id"]
        cam.site_zone_id = ctx["site_zone_id"]
        cam.camera_inventory_id = ctx["camera_inventory_id"]
    if "name" in patch and patch["name"] is not None:
        cam.name = patch["name"].strip()
    if "location" in patch and patch["location"] is not None:
        cam.location = patch["location"]
    if "description" in patch:
        cam.description = patch["description"]
    if "enabled" in patch and patch["enabled"] is not None:
        cam.enabled = bool(patch["enabled"])
    db.commit(); db.refresh(cam)
    return as_dict(cam)

@router.delete("/{camera_id}", status_code=204)
def delete_camera(camera_id: str, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    cam = db.get(Camera, camera_id)
    if not cam: raise HTTPException(404, "Camera not found")
    db.delete(cam); db.commit()

@router.get("/{camera_id}/status")
def camera_status(camera_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    cam = db.get(Camera, camera_id)
    if not cam: raise HTTPException(404, "Camera not found")
    assert_site_access(db, user, cam.site_id)
    return as_dict(cam, redact_for_viewer=(str(user.role or "").lower() == "viewer"))
