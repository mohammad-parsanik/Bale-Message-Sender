"""Single shared login: session-cookie auth for the whole panel."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import WebConfig
from .db import Base as _Base  # noqa: F401  (ensures models are importable)
from .models import User
from .security import hash_password, verify_password

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def bootstrap_admin(session: Session, config: WebConfig) -> None:
    """Create the single panel user on first boot, if none exists yet."""
    if session.execute(select(User).limit(1)).scalar_one_or_none() is not None:
        return
    if not config.admin_password:
        logger.warning(
            "no users exist and BALE_ADMIN_PASSWORD is not set — "
            "the panel has no way to log in until it is"
        )
        return
    session.add(
        User(username=config.admin_username, password_hash=hash_password(config.admin_password))
    )
    session.commit()
    logger.info("created initial panel user %r", config.admin_username)


def get_current_user(request: Request) -> User:
    user_id = request.session.get("user_id")
    if user_id is None:
        raise HTTPException(status_code=401, detail="not authenticated")
    db: Session = request.state.db
    user = db.get(User, user_id)
    if user is None:
        request.session.clear()
        raise HTTPException(status_code=401, detail="not authenticated")
    return user


class LoginRequest(BaseModel):
    username: str
    password: str


class UserOut(BaseModel):
    username: str


@router.post("/login", response_model=UserOut)
def login(payload: LoginRequest, request: Request) -> UserOut:
    db: Session = request.state.db
    user = db.execute(select(User).where(User.username == payload.username)).scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="invalid username or password")
    request.session["user_id"] = user.id
    return UserOut(username=user.username)


@router.post("/logout")
def logout(request: Request) -> dict[str, bool]:
    request.session.clear()
    return {"ok": True}


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> UserOut:
    return UserOut(username=user.username)
