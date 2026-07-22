"""Smoke tests for the FastAPI panel: bootstrap login, session auth, settings."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bale_message_sender.web.app import create_app
from bale_message_sender.web.config import WebConfig


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    config = WebConfig(
        session_secret="test-secret",
        encryption_key="test-encryption-key",
        database_path=tmp_path / "app.db",
        upload_dir=tmp_path / "uploads",
        log_dir=tmp_path / "logs",
        admin_username="admin",
        admin_password="correct horse",
    )
    return TestClient(create_app(config))


def test_health_needs_no_auth(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_settings_requires_login(client: TestClient) -> None:
    response = client.get("/api/settings")
    assert response.status_code == 401


def test_wrong_password_rejected(client: TestClient) -> None:
    response = client.post("/api/auth/login", json={"username": "admin", "password": "nope"})
    assert response.status_code == 401


def test_login_then_settings_roundtrip(client: TestClient) -> None:
    login = client.post("/api/auth/login", json={"username": "admin", "password": "correct horse"})
    assert login.status_code == 200
    assert login.json() == {"username": "admin"}

    me = client.get("/api/auth/me")
    assert me.status_code == 200

    before = client.get("/api/settings")
    assert before.status_code == 200
    assert before.json()["has_api_key"] is False

    updated = client.put("/api/settings", json={"bot_id": "42", "api_key": "secret-key"})
    assert updated.status_code == 200
    body = updated.json()
    assert body["bot_id"] == "42"
    assert body["has_api_key"] is True

    client.post("/api/auth/logout")
    assert client.get("/api/settings").status_code == 401


def test_test_numbers_crud(client: TestClient) -> None:
    client.post("/api/auth/login", json={"username": "admin", "password": "correct horse"})

    added = client.post("/api/test-numbers", json={"phone": "09123456789"})
    assert added.status_code == 200
    row = added.json()
    assert row["phone"] == "989123456789"

    listed = client.get("/api/test-numbers")
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    deleted = client.delete(f"/api/test-numbers/{row['id']}")
    assert deleted.status_code == 200
    assert client.get("/api/test-numbers").json() == []


def test_invalid_test_number_rejected(client: TestClient) -> None:
    client.post("/api/auth/login", json={"username": "admin", "password": "correct horse"})
    response = client.post("/api/test-numbers", json={"phone": "not-a-phone"})
    assert response.status_code == 400
