"""Authentication API."""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import _bearer, current_user
from app.core.security import (
    create_access_token,
    hash_password,
    read_access_token,
    verify_password,
)
from app.database.models import AuditLog, User
from app.database.session import get_db

router = APIRouter(prefix="/api/auth", tags=["authentication"])


class RegisterInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    password: str = Field(min_length=10, max_length=256)


class LoginInput(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


def public_user(user: User) -> dict:
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role,
        "is_active": user.is_active,
    }


@router.post("/register", status_code=201)
def register(
    data: RegisterInput,
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
):
    email = str(data.email).lower()
    if db.scalar(select(User).where(func.lower(User.email) == email)):
        raise HTTPException(409, "An account with this email already exists")

    users_exist = db.scalar(select(func.count()).select_from(User)) > 0
    if users_exist:
        token = credentials.credentials if credentials else ""
        subject = read_access_token(token)
        actor = db.get(User, subject) if subject else None
        if actor is None or not actor.is_active or actor.role != "admin":
            raise HTTPException(
                status_code=403,
                detail="Only an administrator can create accounts.",
            )
        role = "operator"
        actor_id = actor.id
    else:
        role = "admin"
        actor_id = None

    user = User(
        name=data.name.strip(),
        email=email,
        password_hash=hash_password(data.password),
        role=role,
        is_active=True,
    )
    db.add(user)
    db.flush()
    db.add(
        AuditLog(
            user_id=actor_id or user.id,
            action="account.created",
            entity_type="user",
            entity_id=user.id,
            details={"role": role, "created_by_admin": actor_id is not None},
        )
    )
    db.commit()
    db.refresh(user)
    return {
        "access_token": create_access_token(user.id),
        "token_type": "bearer",
        "user": public_user(user),
    }


@router.post("/login")
def login(data: LoginInput, db: Session = Depends(get_db)):
    user = db.scalar(
        select(User).where(func.lower(User.email) == str(data.email).lower())
    )
    if (
        user is None
        or not user.is_active
        or not verify_password(data.password, user.password_hash)
    ):
        db.add(
            AuditLog(
                user_id=user.id if user is not None else None,
                action="auth.login_failed",
                entity_type="authentication",
                details={"reason": "invalid_credentials"},
            )
        )
        db.commit()
        raise HTTPException(401, "Invalid email or password")
    db.add(
        AuditLog(
            user_id=user.id,
            action="auth.login_succeeded",
            entity_type="authentication",
            entity_id=user.id,
        )
    )
    db.commit()
    return {
        "access_token": create_access_token(user.id),
        "token_type": "bearer",
        "user": public_user(user),
    }


@router.post("/logout")
def logout(_: User = Depends(current_user)):
    return {"ok": True, "message": "Discard the access token on this device."}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return public_user(user)
