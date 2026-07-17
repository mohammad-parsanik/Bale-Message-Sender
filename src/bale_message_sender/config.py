"""Runtime configuration, loaded from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


class ConfigError(RuntimeError):
    """Raised when required configuration is missing or malformed."""


@dataclass(frozen=True)
class Settings:
    api_key: str
    bot_id: int
    base_url: str = "https://safir.bale.ai/api/v3"
    send_rate_per_sec: float = 5.0
    max_retries: int = 3
    retry_delay: float = 5.0
    request_timeout: float = 30.0

    @property
    def send_url(self) -> str:
        return f"{self.base_url}/send_message"

    @property
    def upload_url(self) -> str:
        return f"{self.base_url}/upload_file"


def _require(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is not set. Copy .env.example to .env and fill it in.")
    return value


def _number(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be numeric, got {raw!r}") from exc


def load_settings() -> Settings:
    load_dotenv()

    bot_id_raw = _require("BALE_BOT_ID")
    try:
        bot_id = int(bot_id_raw)
    except ValueError as exc:
        raise ConfigError(f"BALE_BOT_ID must be an integer, got {bot_id_raw!r}") from exc

    return Settings(
        api_key=_require("BALE_API_KEY"),
        bot_id=bot_id,
        base_url=os.getenv("BALE_BASE_URL", "https://safir.bale.ai/api/v3").rstrip("/"),
        send_rate_per_sec=_number("BALE_SEND_RATE_PER_SEC", 5.0),
        max_retries=int(_number("BALE_MAX_RETRIES", 3)),
        retry_delay=_number("BALE_RETRY_DELAY", 5.0),
        request_timeout=_number("BALE_REQUEST_TIMEOUT", 30.0),
    )
