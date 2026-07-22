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


def _require(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(
            f"{name} is not set. Copy .env.example to .env and fill it in, "
            "or set it in the container environment."
        )
    return value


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
    )
