"""Specialized mode: per-recipient files matched from an uploaded bundle."""

from __future__ import annotations

import io
import time
import zipfile
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from bale_message_sender.core.client import BaleClient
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
    test_client = TestClient(create_app(config))
    test_client.post("/api/auth/login", json={"username": "admin", "password": "correct horse"})
    return test_client


def _xlsx_bytes(rows: list[dict]) -> bytes:
    buffer = io.BytesIO()
    pd.DataFrame(rows).to_excel(buffer, index=False)
    return buffer.getvalue()


def _zip_bytes(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buffer.getvalue()


def _upload_excel(client: TestClient, rows: list[dict], filename: str = "recipients.xlsx"):
    response = client.post(
        "/api/uploads/excel",
        files={"file": (filename, _xlsx_bytes(rows), "application/vnd.ms-excel")},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _upload_bundle(client: TestClient, files: dict[str, bytes], filename: str = "bundle.zip"):
    response = client.post(
        "/api/uploads/bundle", files={"file": (filename, _zip_bytes(files), "application/zip")}
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_bundle_upload_lists_files(client: TestClient) -> None:
    body = _upload_bundle(client, {"a.jpg": b"aaa", "b.jpg": b"bbb"})
    assert body["file_count"] == 2
    assert set(body["files"]) == {"a.jpg", "b.jpg"}


def test_bundle_upload_rejects_empty_archive(client: TestClient) -> None:
    response = client.post(
        "/api/uploads/bundle", files={"file": ("empty.zip", _zip_bytes({}), "application/zip")}
    )
    assert response.status_code == 400


def test_bundle_upload_flattens_nested_folders(client: TestClient) -> None:
    body = _upload_bundle(client, {"sub/dir/a.jpg": b"aaa"})
    assert body["files"] == ["a.jpg"]


def test_specialized_list_keeps_duplicate_numbers(client: TestClient) -> None:
    uploaded = _upload_excel(
        client,
        [
            {"Phone": "09123456781", "File": "a.jpg"},
            {"Phone": "09123456781", "File": "b.jpg"},
        ],
    )
    response = client.post(
        "/api/lists",
        json={
            "name": "specialized",
            "sources": [
                {
                    "asset_id": uploaded["asset_id"],
                    "phone_columns": ["Phone"],
                    "field_columns": [],
                    "attachment_columns": ["File"],
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["row_count"] == 2
    assert body["mode"] == "specialized"
    assert body["attachment_columns"] == ["File"]
    assert not any("duplicate" in w for w in body["warnings"])

    rows = client.get(f"/api/lists/{body['id']}/rows").json()
    assert {r["fields"]["File"] for r in rows} == {"a.jpg", "b.jpg"}


def _make_specialized_list(client: TestClient, rows: list[dict]) -> dict:
    uploaded = _upload_excel(client, rows)
    response = client.post(
        "/api/lists",
        json={
            "name": "specialized",
            "sources": [
                {
                    "asset_id": uploaded["asset_id"],
                    "phone_columns": ["Phone"],
                    "field_columns": [],
                    "attachment_columns": ["File"],
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_create_run_blocks_on_missing_bundle_files(client: TestClient) -> None:
    recipient_list = _make_specialized_list(
        client,
        [
            {"Phone": "09123456781", "File": "a.jpg"},
            {"Phone": "09123456782", "File": "missing.jpg"},
        ],
    )
    bundle = _upload_bundle(client, {"a.jpg": b"aaa"})

    response = client.post(
        "/api/runs",
        json={
            "list_id": recipient_list["id"],
            "text": "hi",
            "attachment_column": "File",
            "bundle_asset_id": bundle["asset_id"],
        },
    )
    assert response.status_code == 400
    assert "missing.jpg" in response.json()["detail"]


def test_create_run_requires_column_and_bundle_together(client: TestClient) -> None:
    recipient_list = _make_specialized_list(client, [{"Phone": "09123456781", "File": "a.jpg"}])
    response = client.post(
        "/api/runs",
        json={"list_id": recipient_list["id"], "text": "hi", "attachment_column": "File"},
    )
    assert response.status_code == 400


def test_dry_run_preview_shows_resolved_attachment(client: TestClient) -> None:
    recipient_list = _make_specialized_list(
        client,
        [{"Phone": "09123456781", "File": "a.jpg"}, {"Phone": "09123456782", "File": "b.jpg"}],
    )
    bundle = _upload_bundle(client, {"a.jpg": b"aaa", "b.jpg": b"bbb"})

    run = client.post(
        "/api/runs",
        json={
            "list_id": recipient_list["id"],
            "text": "hi",
            "attachment_column": "File",
            "bundle_asset_id": bundle["asset_id"],
        },
    ).json()

    result = client.post(f"/api/runs/{run['id']}/dry-run")
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["preview"] == [
        "hi  [attachment: a.jpg]",
        "hi  [attachment: b.jpg]",
    ]


def test_full_specialized_flow_with_shared_file_dedup(client: TestClient, monkeypatch) -> None:
    uploads: list[str] = []
    sent: list[tuple[str, str | None]] = []

    def fake_upload(self, path, filename=None):
        uploads.append(path.name)
        return f"file-{path.name}"

    def fake_send(self, phone, text, file_id=None):
        sent.append((phone, file_id))
        return "msg-id"

    monkeypatch.setattr(BaleClient, "upload_file", fake_upload)
    monkeypatch.setattr(BaleClient, "send_message", fake_send)

    client.put("/api/settings", json={"bot_id": "1", "api_key": "secret"})
    client.post("/api/test-numbers", json={"phone": "09370000000"})

    # Two recipients share the same file — the upload cache should mean it's
    # only uploaded once.
    recipient_list = _make_specialized_list(
        client,
        [
            {"Phone": "09123456781", "File": "shared.jpg"},
            {"Phone": "09123456782", "File": "shared.jpg"},
            {"Phone": "09123456783", "File": "other.jpg"},
        ],
    )
    bundle = _upload_bundle(client, {"shared.jpg": b"aaa", "other.jpg": b"bbb"})

    run = client.post(
        "/api/runs",
        json={
            "list_id": recipient_list["id"],
            "text": "hello",
            "attachment_column": "File",
            "bundle_asset_id": bundle["asset_id"],
        },
    ).json()

    dry = client.post(f"/api/runs/{run['id']}/dry-run")
    assert dry.status_code == 200

    test_result = client.post(f"/api/runs/{run['id']}/test")
    assert test_result.status_code == 200, test_result.text
    # Test numbers get the first real row's rendered payload — including its file.
    assert uploads == ["shared.jpg"]
    assert sent == [("989370000000", "file-shared.jpg")]

    execute = client.post(f"/api/runs/{run['id']}/execute", json={"confirm_count": 3})
    assert execute.status_code == 200, execute.text

    for _ in range(50):
        status = client.get(f"/api/runs/{run['id']}").json()
        if status["status"] in ("done", "failed"):
            break
        time.sleep(0.1)
    assert status["status"] == "done"
    assert status["sent_count"] == 3

    # Execute builds its own Message (a fresh run of the send), so it
    # re-uploads shared.jpg once — but only once despite two recipients
    # sharing it, which is the cache guarantee that actually matters here.
    assert uploads == ["shared.jpg", "shared.jpg", "other.jpg"]
    real_sent = dict(sent[1:])
    assert real_sent == {
        "989123456781": "file-shared.jpg",
        "989123456782": "file-shared.jpg",
        "989123456783": "file-other.jpg",
    }
