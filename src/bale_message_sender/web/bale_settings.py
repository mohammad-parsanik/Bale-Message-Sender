"""Builds core.config.Settings from the database instead of the environment."""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.config import Settings
from .config import WebConfig
from .models import AppSetting, TestNumber
from .security import decrypt_secret, encrypt_secret

logger = logging.getLogger(__name__)

_DEFAULTS = {
    "base_url": "https://safir.bale.ai/api/v3",
    "send_rate_per_sec": "5",
    "max_retries": "3",
    "retry_delay": "5",
    "request_timeout": "30",
    "upload_timeout": "300",
}


class SettingsNotConfigured(RuntimeError):
    """Raised when a real send is requested but the Bale API isn't set up yet."""


def bootstrap_bale_settings(db: Session, config: WebConfig) -> None:
    """Seed the bot id/API key from the container environment on first boot.

    Only fills in a value that isn't already in the database — the Settings
    page is the source of truth from then on, so a restart never overwrites
    what was entered there, only what was never set at all.
    """
    if config.bale_bot_id and db.get(AppSetting, "bot_id") is None:
        db.add(AppSetting(key="bot_id", value=config.bale_bot_id, encrypted=False))
        logger.info("seeded bot id from BALE_BOT_ID")
    if config.bale_api_key and db.get(AppSetting, "api_key") is None:
        encrypted = encrypt_secret(config.bale_api_key, config.encryption_key)
        db.add(AppSetting(key="api_key", value=encrypted, encrypted=True))
        logger.info("seeded API key from BALE_API_KEY")
    db.commit()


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
        upload_timeout=float(values["upload_timeout"]),
        test_numbers=test_numbers,
    )
