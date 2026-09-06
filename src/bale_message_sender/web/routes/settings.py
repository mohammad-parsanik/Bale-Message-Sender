"""Bale API settings and the panel-managed test-number list.

Replaces the .env-based core.config.Settings for the web panel: values live
in the app_settings/test_numbers tables instead, editable from the UI.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core.recipients import normalise_phone
from ..auth import get_current_user
from ..models import AppSetting, TestNumber
from ..security import decrypt_secret, encrypt_secret

router = APIRouter(
    prefix="/api/settings", tags=["settings"], dependencies=[Depends(get_current_user)]
)

_PLAIN_KEYS = (
    "bot_id",
    "base_url",
    "send_rate_per_sec",
    "max_retries",
    "retry_delay",
    "request_timeout",
    "upload_timeout",
)
_SECRET_KEYS = ("api_key",)

_DEFAULTS = {
    "base_url": "https://safir.bale.ai/api/v3",
    "send_rate_per_sec": "5",
    "max_retries": "3",
    "retry_delay": "5",
    "request_timeout": "30",
    "upload_timeout": "300",
}


class SettingsOut(BaseModel):
    bot_id: str | None = None
    base_url: str
    send_rate_per_sec: str
    max_retries: str
    retry_delay: str
    request_timeout: str
    upload_timeout: str
    has_api_key: bool


class SettingsIn(BaseModel):
    bot_id: str | None = None
    api_key: str | None = None
    base_url: str | None = None
    send_rate_per_sec: str | None = None
    max_retries: str | None = None
    retry_delay: str | None = None
    request_timeout: str | None = None
    upload_timeout: str | None = None


@router.get("", response_model=SettingsOut)
def get_settings(request: Request) -> SettingsOut:
    db: Session = request.state.db
    rows = {row.key: row for row in db.execute(select(AppSetting)).scalars()}
    values = {**_DEFAULTS, **{k: v.value for k, v in rows.items() if k in _PLAIN_KEYS}}
    return SettingsOut(**values, has_api_key="api_key" in rows)


@router.put("", response_model=SettingsOut)
def update_settings(payload: SettingsIn, request: Request) -> SettingsOut:
    db: Session = request.state.db
    data = payload.model_dump(exclude_unset=True, exclude_none=True)

    api_key = data.pop("api_key", None)
    if api_key:
        encrypted = encrypt_secret(api_key, request.state.web_config.encryption_key)
        db.merge(AppSetting(key="api_key", value=encrypted, encrypted=True))

    for key, value in data.items():
        db.merge(AppSetting(key=key, value=str(value), encrypted=False))

    db.commit()
    return get_settings(request)


def resolve_api_key(db: Session, encryption_key: str) -> str:
    """Used by the (future) send worker to get the plaintext key back."""
    row = db.get(AppSetting, "api_key")
    if row is None:
        raise HTTPException(status_code=400, detail="Bale API key is not set — add it in Settings")
    return decrypt_secret(row.value, encryption_key)


test_numbers_router = APIRouter(
    prefix="/api/test-numbers", tags=["settings"], dependencies=[Depends(get_current_user)]
)


class TestNumberOut(BaseModel):
    id: int
    phone: str


class TestNumberIn(BaseModel):
    phone: str


@test_numbers_router.get("", response_model=list[TestNumberOut])
def list_test_numbers(request: Request) -> list[TestNumberOut]:
    db: Session = request.state.db
    rows = db.execute(select(TestNumber)).scalars().all()
    return [TestNumberOut(id=r.id, phone=r.phone) for r in rows]


@test_numbers_router.post("", response_model=TestNumberOut)
def add_test_number(payload: TestNumberIn, request: Request) -> TestNumberOut:
    phone = normalise_phone(payload.phone)
    if phone is None:
        raise HTTPException(
            status_code=400, detail=f"{payload.phone!r} is not a valid phone number"
        )
    db: Session = request.state.db
    existing = db.execute(select(TestNumber).where(TestNumber.phone == phone)).scalar_one_or_none()
    if existing:
        return TestNumberOut(id=existing.id, phone=existing.phone)
    row = TestNumber(phone=phone)
    db.add(row)
    db.commit()
    db.refresh(row)
    return TestNumberOut(id=row.id, phone=row.phone)


@test_numbers_router.delete("/{number_id}")
def delete_test_number(number_id: int, request: Request) -> dict[str, bool]:
    db: Session = request.state.db
    row = db.get(TestNumber, number_id)
    if row is None:
        raise HTTPException(status_code=404, detail="not found")
    db.delete(row)
    db.commit()
    return {"ok": True}
