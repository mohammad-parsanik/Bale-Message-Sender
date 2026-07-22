"""Web-layer configuration, loaded from the environment.

Distinct from core.config.Settings, which holds the Bale API credentials that
are now stored in the database instead (see web.models.AppSetting) and
managed from the panel's Settings page.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DATA_DIR = Path("data/web")


@dataclass(frozen=True)
class WebConfig:
    #: Signs the session cookie. Must be stable across restarts or every
    #: logged-in user is booted out.
    session_secret: str
    #: Encrypts the Bale API key at rest in the database (Fernet key).
    encryption_key: str
    database_path: Path
    upload_dir: Path
    log_dir: Path
    #: Bootstrap credentials for the single shared login, used only to create
    #: the first user when the `users` table is empty.
    admin_username: str
    admin_password: str
    #: Uploaded spreadsheets/attachments/bundles (they hold recipient PII) are
    #: deleted this many days after upload; lists/runs/results/reports are
    #: derived data and are kept regardless. <= 0 disables purging.
    asset_retention_days: int = 30
    #: Marks the session cookie Secure (HTTPS-only). Off by default so the
    #: panel works out of the box over plain HTTP (e.g. behind a private
    #: network); turn on once it's served over HTTPS.
    cookie_secure: bool = False
    #: Optional bot id/API key to seed the panel's Settings with on first
    #: boot (e.g. via a container's environment), so a fresh deploy doesn't
    #: start with the Bale API unconfigured. Only applied when the database
    #: has no value yet — the Settings page remains the source of truth
    #: afterwards and a restart never overwrites what was entered there.
    bale_bot_id: str | None = None
    bale_api_key: str | None = None


def _require(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(
            f"{name} is not set. Copy .env.example to .env and fill it in, "
            "or set it in the container environment."
        )
    return value


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def load_web_config() -> WebConfig:
    data_dir = Path(os.getenv("BALE_DATA_DIR", str(DEFAULT_DATA_DIR)))
    return WebConfig(
        session_secret=_require("BALE_SESSION_SECRET"),
        encryption_key=_require("BALE_ENCRYPTION_KEY"),
        database_path=data_dir / "app.db",
        upload_dir=data_dir / "uploads",
        log_dir=data_dir / "logs",
        admin_username=os.getenv("BALE_ADMIN_USERNAME", "admin"),
        admin_password=os.getenv("BALE_ADMIN_PASSWORD", ""),
        asset_retention_days=int(os.getenv("BALE_ASSET_RETENTION_DAYS", "30")),
        cookie_secure=_bool("BALE_COOKIE_SECURE", False),
        bale_bot_id=os.getenv("BALE_BOT_ID", "").strip() or None,
        bale_api_key=os.getenv("BALE_API_KEY", "").strip() or None,
    )
