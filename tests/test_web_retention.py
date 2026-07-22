"""Phase 4: uploaded-asset retention/purge and cookie hardening."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bale_message_sender.web.app import create_app
from bale_message_sender.web.config import WebConfig
from bale_message_sender.web.db import init_db
from bale_message_sender.web.models import Asset
from bale_message_sender.web.retention import purge_expired_assets, start_retention_thread


def _config(tmp_path: Path, **overrides) -> WebConfig:
    defaults = dict(
        session_secret="test-secret",
        encryption_key="test-encryption-key",
        database_path=tmp_path / "app.db",
        upload_dir=tmp_path / "uploads",
        log_dir=tmp_path / "logs",
        admin_username="admin",
        admin_password="correct horse",
    )
    defaults.update(overrides)
    return WebConfig(**defaults)


def _make_asset(db, tmp_path: Path, kind: str, age_days: int, name: str) -> Asset:
    if kind == "bundle":
        path = tmp_path / f"{name}_dir"
        path.mkdir()
        (path / "file.txt").write_bytes(b"hi")
    else:
        path = tmp_path / name
        path.write_bytes(b"hi")

    asset = Asset(kind=kind, original_name=name, stored_path=str(path))
    db.add(asset)
    db.commit()
    db.refresh(asset)
    # created_at defaults to now; backdate it directly to simulate an old upload.
    asset.created_at = datetime.now(UTC) - timedelta(days=age_days)
    db.commit()
    return asset


def test_purge_removes_only_expired_assets(tmp_path: Path) -> None:
    config = _config(tmp_path, asset_retention_days=30)
    session_factory = init_db(config)
    db = session_factory()

    old_excel = _make_asset(db, tmp_path, "excel", age_days=31, name="old.xlsx")
    old_bundle = _make_asset(db, tmp_path, "bundle", age_days=45, name="old_bundle")
    recent = _make_asset(db, tmp_path, "attachment", age_days=5, name="recent.jpg")

    purged = purge_expired_assets(db, config)

    assert purged == 2
    assert not Path(old_excel.stored_path).exists()
    assert not Path(old_bundle.stored_path).exists()
    assert Path(recent.stored_path).exists()
    assert db.get(Asset, old_excel.id) is None
    assert db.get(Asset, old_bundle.id) is None
    assert db.get(Asset, recent.id) is not None


def test_purge_disabled_when_retention_days_not_positive(tmp_path: Path) -> None:
    config = _config(tmp_path, asset_retention_days=0)
    session_factory = init_db(config)
    db = session_factory()

    old_excel = _make_asset(db, tmp_path, "excel", age_days=999, name="ancient.xlsx")

    purged = purge_expired_assets(db, config)

    assert purged == 0
    assert Path(old_excel.stored_path).exists()
    assert db.get(Asset, old_excel.id) is not None


def test_retention_thread_purges_on_a_short_interval(tmp_path: Path) -> None:
    config = _config(tmp_path, asset_retention_days=30)
    session_factory = init_db(config)
    db = session_factory()
    old_excel = _make_asset(db, tmp_path, "excel", age_days=60, name="old.xlsx")
    db.close()

    stop_event = start_retention_thread(session_factory, config, interval_seconds=1)
    try:
        for _ in range(50):
            if not Path(old_excel.stored_path).exists():
                break
            time.sleep(0.1)
        assert not Path(old_excel.stored_path).exists()
    finally:
        stop_event.set()


@pytest.mark.parametrize("cookie_secure,expect_secure", [(False, False), (True, True)])
def test_cookie_secure_flag_controls_session_cookie(
    tmp_path: Path, cookie_secure: bool, expect_secure: bool
) -> None:
    config = _config(tmp_path, cookie_secure=cookie_secure)
    client = TestClient(create_app(config))
    response = client.post(
        "/api/auth/login", json={"username": "admin", "password": "correct horse"}
    )
    set_cookie = response.headers.get("set-cookie", "")
    assert ("secure" in set_cookie.lower()) is expect_secure
