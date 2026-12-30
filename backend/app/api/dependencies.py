"""Shared FastAPI dependencies for authenticated requests (VIMAS-AUD-SEC-010)."""

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.database.models import User, UserSession
from app.database.session import get_db
from app.services.auth_sessions import extract_request_auth

_bearer = HTTPBearer(auto_error=False)


def current_user_and_session(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> tuple[User, UserSession]:
    return extract_request_auth(
        request,
        db,
        bearer_token=credentials.credentials if credentials else None,
        enforce_csrf=True,
    )


def current_user(
    auth: tuple[User, UserSession] = Depends(current_user_and_session),
) -> User:
    return auth[0]
