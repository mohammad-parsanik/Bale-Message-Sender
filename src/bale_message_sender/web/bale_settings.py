"""Builds core.config.Settings from the database instead of the environment."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.config import Settings
from .config import WebConfig
from .models import AppSetting, TestNumber
from .security import decrypt_secret

_DEFAULTS = {
    "base_url": "https://safir.bale.ai/api/v3",
    "send_rate_per_sec": "5",
    "max_retries": "3",
    "retry_delay": "5",
    "request_timeout": "30",
}


class SettingsNotConfigured(RuntimeError):
    """Raised when a real send is requested but the Bale API isn't set up yet."""


def load_core_settings(db: Session, web_config: WebConfig) -> Settings:
    rows = {row.key: row for row in db.execute(select(AppSetting)).scalars()}

    bot_id_row = rows.get("bot_id")
    api_key_row = rows.get("api_key")
    if bot_id_row is None or not bot_id_row.value or api_key_row is None:
        raise SettingsNotConfigured("Bale bot id and API key must be set in Settings first")

    values = {**_DEFAULTS, **{k: v.value for k, v in rows.items()}}
    test_numbers = tuple(row.phone for row in db.execute(select(TestNumber)).scalars())

    return Settings(
        api_key=decrypt_secret(api_key_row.value, web_config.encryption_key),
        bot_id=int(bot_id_row.value),
        base_url=values["base_url"],
        send_rate_per_sec=float(values["send_rate_per_sec"]),
        max_retries=int(float(values["max_retries"])),
        retry_delay=float(values["retry_delay"]),
        request_timeout=float(values["request_timeout"]),
        test_numbers=test_numbers,
    )
