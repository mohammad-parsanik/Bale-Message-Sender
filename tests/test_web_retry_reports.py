"""Phase 3: retry-by-error, downloadable reports, and the run log."""

from __future__ import annotations

import io
import time
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from bale_message_sender.core.client import BaleClient, BaleError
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
    test_client.put("/api/settings", json={"bot_id": "1", "api_key": "secret"})
    return test_client


def _xlsx_bytes(rows: list[dict]) -> bytes:
    buffer = io.BytesIO()
    pd.DataFrame(rows).to_excel(buffer, index=False)
    return buffer.getvalue()


def _make_list(client: TestClient, phones: list[str]) -> int:
    response = client.post(
        "/api/uploads/excel",
        files={
            "file": (
                "r.xlsx",
                _xlsx_bytes([{"Phone": p} for p in phones]),
                "application/vnd.ms-excel",
            )
        },
    )
    asset_id = response.json()["asset_id"]
    created = client.post(
        "/api/lists",
        json={
            "name": "l",
            "sources": [{"asset_id": asset_id, "phone_columns": ["Phone"], "field_columns": []}],
        },
    )
    return created.json()["id"]


def _wait_until_finished(client: TestClient, run_id: int) -> dict:
    status = {}
    for _ in range(50):
        status = client.get(f"/api/runs/{run_id}").json()
        if status["status"] in ("done", "failed"):
            break
        time.sleep(0.1)
    return status


def _run_to_completion(client: TestClient, list_id: int, text: str = "hi") -> dict:
    run = client.post("/api/runs", json={"list_id": list_id, "text": text}).json()
    client.post(f"/api/runs/{run['id']}/dry-run")
    execute = client.post(
        f"/api/runs/{run['id']}/execute", json={"confirm_count": run["recipient_count"]}
    )
    assert execute.status_code == 200, execute.text
    return _wait_until_finished(client, run["id"])


def _mixed_send(self, phone, text, file_id=None):
    if phone == "989123456782":
        raise BaleError(
            '400: {"error_data":[{"phone_number":"989123456782","code":17,'
            '"description":"phone number is not bale user"}]}'
        )
    if phone == "989123456783":
        raise BaleError(
            '400: {"error_data":[{"phone_number":"989123456783","code":21,'
            '"description":"you reached the maximum number of contacts"}]}'
        )
    return "msg-id"


def test_error_summary_groups_by_code(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(BaleClient, "send_message", _mixed_send)
    list_id = _make_list(client, ["09123456781", "09123456782", "09123456783"])
    status = _run_to_completion(client, list_id)
    assert status["status"] == "done"
    assert status["sent_count"] == 1
    assert status["failed_count"] == 2

    summary = client.get(f"/api/runs/{status['id']}/error-summary").json()
    by_code = {g["code"]: g for g in summary}
    assert by_code[17]["count"] == 1
    assert by_code[17]["default_skip"] is True
    assert by_code[21]["count"] == 1
    assert by_code[21]["default_skip"] is False
    assert "not bale user" in by_code[17]["description"]


def test_results_expose_friendly_error_description(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(BaleClient, "send_message", _mixed_send)
    list_id = _make_list(client, ["09123456781", "09123456782"])
    status = _run_to_completion(client, list_id)

    results = {r["phone"]: r for r in client.get(f"/api/runs/{status['id']}/results").json()}
    assert results["989123456781"]["error_description"] is None  # sent OK
    assert results["989123456782"]["error_description"] == "phone number is not bale user"


def test_retry_scopes_to_matching_error_codes(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(BaleClient, "send_message", _mixed_send)
    list_id = _make_list(client, ["09123456781", "09123456782", "09123456783"])
    parent = _run_to_completion(client, list_id)

    retry = client.post(f"/api/runs/{parent['id']}/retry", json={"codes": [21]})
    assert retry.status_code == 200, retry.text
    child = retry.json()
    assert child["parent_run_id"] == parent["id"]
    assert child["recipient_count"] == 1  # only the code-21 phone

    # The child only ever sees the one retryable recipient.
    monkeypatch.setattr(BaleClient, "send_message", lambda self, phone, text, file_id=None: "id")
    client.post(f"/api/runs/{child['id']}/dry-run")
    execute = client.post(f"/api/runs/{child['id']}/execute", json={"confirm_count": 1})
    assert execute.status_code == 200, execute.text
    final = _wait_until_finished(client, child["id"])
    assert final["sent_count"] == 1


def test_retry_rejects_codes_with_no_matches(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(BaleClient, "send_message", _mixed_send)
    list_id = _make_list(client, ["09123456781", "09123456782", "09123456783"])
    parent = _run_to_completion(client, list_id)

    response = client.post(f"/api/runs/{parent['id']}/retry", json={"codes": [999]})
    assert response.status_code == 400


def test_retry_requires_finished_parent(client: TestClient) -> None:
    list_id = _make_list(client, ["09123456781"])
    run = client.post("/api/runs", json={"list_id": list_id, "text": "hi"}).json()
    response = client.post(f"/api/runs/{run['id']}/retry", json={"codes": [21]})
    assert response.status_code == 400


def test_retry_requires_nonempty_codes(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(BaleClient, "send_message", _mixed_send)
    list_id = _make_list(client, ["09123456781", "09123456782"])
    parent = _run_to_completion(client, list_id)
    response = client.post(f"/api/runs/{parent['id']}/retry", json={"codes": []})
    assert response.status_code == 400


def test_report_downloads(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(BaleClient, "send_message", _mixed_send)
    list_id = _make_list(client, ["09123456781", "09123456782"])
    status = _run_to_completion(client, list_id)
    run_id = status["id"]

    xlsx = client.get(f"/api/runs/{run_id}/report.xlsx")
    assert xlsx.status_code == 200
    assert xlsx.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert len(xlsx.content) > 0

    csv = client.get(f"/api/runs/{run_id}/report.csv")
    assert csv.status_code == 200
    assert "phone" in csv.text
    assert "989123456782" in csv.text

    log = client.get(f"/api/runs/{run_id}/log.txt")
    assert log.status_code == 200
    assert log.headers["content-type"].startswith("text/plain")


def test_report_downloads_require_login(client: TestClient) -> None:
    list_id = _make_list(client, ["09123456781"])
    run = client.post("/api/runs", json={"list_id": list_id, "text": "hi"}).json()
    client.post("/api/auth/logout")
    response = client.get(f"/api/runs/{run['id']}/report.csv")
    assert response.status_code == 401
