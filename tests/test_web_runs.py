"""End-to-end tests for the Phase 1 campaign flow: upload -> list -> run."""

from __future__ import annotations

import io
import time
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


def _upload_excel(client: TestClient, rows: list[dict], filename: str = "recipients.xlsx"):
    response = client.post(
        "/api/uploads/excel",
        files={"file": (filename, _xlsx_bytes(rows), "application/vnd.ms-excel")},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_upload_excel_returns_columns_and_samples(client: TestClient) -> None:
    body = _upload_excel(client, [{"Phone": "09123456789", "Link": "https://a"}])
    assert body["row_count"] == 1
    names = {c["name"] for c in body["columns"]}
    assert {"Phone", "Link"} <= names


def test_create_list_merges_and_dedupes_across_sources(client: TestClient) -> None:
    file_a = _upload_excel(client, [{"Phone": "09123456781"}, {"Phone": "09123456782"}], "a.xlsx")
    file_b = _upload_excel(client, [{"Phone": "09123456782"}, {"Phone": "09123456783"}], "b.xlsx")

    response = client.post(
        "/api/lists",
        json={
            "name": "merged",
            "sources": [
                {"asset_id": file_a["asset_id"], "phone_columns": ["Phone"], "field_columns": []},
                {"asset_id": file_b["asset_id"], "phone_columns": ["Phone"], "field_columns": []},
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["row_count"] == 3  # the shared number counted once
    assert any("duplicates" in w for w in body["warnings"])

    rows = client.get(f"/api/lists/{body['id']}/rows").json()
    assert {r["phone"] for r in rows} == {"989123456781", "989123456782", "989123456783"}


def _make_list(client: TestClient, rows: list[dict], field_columns: list[str] | None = None) -> int:
    uploaded = _upload_excel(client, rows)
    response = client.post(
        "/api/lists",
        json={
            "name": "list",
            "sources": [
                {
                    "asset_id": uploaded["asset_id"],
                    "phone_columns": ["Phone"],
                    "field_columns": field_columns or [],
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def test_dry_run_needs_no_credentials_and_renders_placeholders(client: TestClient) -> None:
    list_id = _make_list(
        client, [{"Phone": "09123456781", "Link": "https://a"}], field_columns=["Link"]
    )
    run = client.post(
        "/api/runs", json={"list_id": list_id, "text": "visit $Link"}
    ).json()

    result = client.post(f"/api/runs/{run['id']}/dry-run")
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["sent"] == 1
    assert body["preview"] == ["visit https://a"]

    status = client.get(f"/api/runs/{run['id']}").json()
    assert status["status"] == "dry_run_done"


def test_test_send_requires_settings_then_api_key_then_test_numbers(client: TestClient) -> None:
    list_id = _make_list(client, [{"Phone": "09123456781"}])
    run = client.post("/api/runs", json={"list_id": list_id, "text": "hi"}).json()
    client.post(f"/api/runs/{run['id']}/dry-run")

    no_settings = client.post(f"/api/runs/{run['id']}/test")
    assert no_settings.status_code == 400

    client.put("/api/settings", json={"bot_id": "1", "api_key": "secret"})
    no_test_numbers = client.post(f"/api/runs/{run['id']}/test")
    assert no_test_numbers.status_code == 400
    assert "test numbers" in no_test_numbers.json()["detail"]


def test_full_flow_dry_run_test_execute(client: TestClient, monkeypatch) -> None:
    sent: list[tuple[str, str]] = []

    def fake_send_message(self, phone, text, file_id=None):
        sent.append((phone, text))
        return "msg-id"

    monkeypatch.setattr(BaleClient, "send_message", fake_send_message)

    client.put("/api/settings", json={"bot_id": "1", "api_key": "secret"})
    client.post("/api/test-numbers", json={"phone": "09370000000"})

    list_id = _make_list(client, [{"Phone": "09123456781"}, {"Phone": "09123456782"}])
    run = client.post("/api/runs", json={"list_id": list_id, "text": "hello"}).json()

    dry = client.post(f"/api/runs/{run['id']}/dry-run")
    assert dry.status_code == 200
    # The dry-run branch logs one line per recipient — proof the DbLogHandler
    # capture actually reaches run_events, not just the counters.
    dry_run_events = client.get(f"/api/runs/{run['id']}/events").json()
    assert len(dry_run_events) == 2

    test_result = client.post(f"/api/runs/{run['id']}/test")
    assert test_result.status_code == 200, test_result.text
    assert test_result.json()["sent"] == 1
    assert sent == [("989370000000", "hello")]

    status = client.get(f"/api/runs/{run['id']}").json()
    assert status["status"] == "test_done"
    assert status["recipient_count"] == 2

    execute = client.post(f"/api/runs/{run['id']}/execute", json={"confirm_count": 2})
    assert execute.status_code == 200, execute.text
    assert execute.json()["status"] == "started"

    for _ in range(50):
        status = client.get(f"/api/runs/{run['id']}").json()
        if status["status"] in ("done", "failed"):
            break
        time.sleep(0.1)
    assert status["status"] == "done"
    assert status["sent_count"] == 2

    results = client.get(f"/api/runs/{run['id']}/results").json()
    assert {r["phone"] for r in results} == {"989123456781", "989123456782"}


def test_execute_rejects_wrong_confirm_count(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(BaleClient, "send_message", lambda self, phone, text, file_id=None: "id")
    client.put("/api/settings", json={"bot_id": "1", "api_key": "secret"})

    list_id = _make_list(client, [{"Phone": "09123456781"}])
    run = client.post("/api/runs", json={"list_id": list_id, "text": "hi"}).json()
    client.post(f"/api/runs/{run['id']}/dry-run")

    response = client.post(f"/api/runs/{run['id']}/execute", json={"confirm_count": 999})
    assert response.status_code == 400


def test_second_execute_while_one_is_running_is_rejected(client: TestClient, monkeypatch) -> None:
    import threading

    release = threading.Event()

    def blocking_send(self, phone, text, file_id=None):
        release.wait(timeout=5)
        return "id"

    monkeypatch.setattr(BaleClient, "send_message", blocking_send)
    client.put("/api/settings", json={"bot_id": "1", "api_key": "secret"})

    list_id = _make_list(
        client, [{"Phone": "09123456781"}, {"Phone": "09123456782"}, {"Phone": "09123456783"}]
    )
    run = client.post("/api/runs", json={"list_id": list_id, "text": "hi"}).json()
    client.post(f"/api/runs/{run['id']}/dry-run")

    try:
        first = client.post(f"/api/runs/{run['id']}/execute", json={"confirm_count": 3})
        assert first.status_code == 200

        # The first send blocks on `release`, so no result rows are recorded
        # yet — the pending count for the second request is still 3.
        second = client.post(f"/api/runs/{run['id']}/execute", json={"confirm_count": 3})
        assert second.status_code == 409
    finally:
        release.set()

    for _ in range(50):
        if client.get(f"/api/runs/{run['id']}").json()["status"] in ("done", "failed"):
            break
        time.sleep(0.1)


def test_progress_counts_move_while_the_run_is_still_running(
    client: TestClient, monkeypatch
) -> None:
    """The panel's progress bar reads sent_count/failed_count off GET /runs/{id}.

    Those are worker fields written only when the batch finishes, so a run in
    flight used to report 0/0 the whole way and the bar sat empty until there
    was nothing left to watch. While running they come from the ledger instead.
    """
    import threading

    second_started = threading.Event()
    release = threading.Event()
    calls: list[str] = []

    def gated_send(self, phone, text, file_id=None):
        calls.append(phone)
        if len(calls) == 2:  # the first recipient's ledger row is committed by now
            second_started.set()
            release.wait(timeout=5)
        return "id"

    monkeypatch.setattr(BaleClient, "send_message", gated_send)
    client.put("/api/settings", json={"bot_id": "1", "api_key": "secret"})

    list_id = _make_list(
        client, [{"Phone": "09123456781"}, {"Phone": "09123456782"}, {"Phone": "09123456783"}]
    )
    run = client.post("/api/runs", json={"list_id": list_id, "text": "hi"}).json()
    client.post(f"/api/runs/{run['id']}/dry-run")

    try:
        started = client.post(f"/api/runs/{run['id']}/execute", json={"confirm_count": 3})
        assert started.status_code == 200, started.text
        assert second_started.wait(timeout=5)

        status = client.get(f"/api/runs/{run['id']}").json()
        assert status["status"] == "running"
        assert status["sent_count"] == 1
        assert status["failed_count"] == 0
    finally:
        release.set()

    for _ in range(50):
        status = client.get(f"/api/runs/{run['id']}").json()
        if status["status"] in ("done", "failed"):
            break
        time.sleep(0.1)
    assert status["status"] == "done"
    assert status["sent_count"] == 3
