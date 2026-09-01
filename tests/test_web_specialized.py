"""Specialized mode: per-recipient files matched from an uploaded bundle."""

from __future__ import annotations

import io
import time
import zipfile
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


def test_repeated_number_confirm_count_matches_and_every_occurrence_sends(
    client: TestClient, monkeypatch
) -> None:
    """The count the panel shows, the count execute demands, and the number of
    messages actually delivered all agree on a list with a repeated number.

    They used to disagree: the panel offered the occurrence count while execute
    wanted the distinct-number count, so neither value was accepted and the
    send could not be started at all.
    """
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(BaleClient, "upload_file", lambda self, path, filename=None: "file-1")
    monkeypatch.setattr(
        BaleClient,
        "send_message",
        lambda self, phone, text, file_id=None: (sent.append((phone, text)), "msg-id")[1],
    )

    client.put("/api/settings", json={"bot_id": "1", "api_key": "secret"})
    client.post("/api/test-numbers", json={"phone": "09370000000"})

    uploaded = _upload_excel(
        client,
        [
            {"Phone": "09123456781", "Name": "Ali", "School": "Alpha", "File": "clip.mp4"},
            # Same parent, a second child at a different school: same number,
            # different message.
            {"Phone": "09123456781", "Name": "Sara", "School": "Beta", "File": "clip.mp4"},
            {"Phone": "09123456782", "Name": "Reza", "School": "Gamma", "File": "clip.mp4"},
        ],
    )
    recipient_list = client.post(
        "/api/lists",
        json={
            "name": "repeat",
            "sources": [
                {
                    "asset_id": uploaded["asset_id"],
                    "phone_columns": ["Phone"],
                    "field_columns": ["Name", "School"],
                    "attachment_columns": ["File"],
                }
            ],
        },
    ).json()
    bundle = _upload_bundle(client, {"clip.mp4": b"video"})

    run = client.post(
        "/api/runs",
        json={
            "list_id": recipient_list["id"],
            "text": "Hello $Name from $School",
            "attachment_column": "File",
            "bundle_asset_id": bundle["asset_id"],
        },
    ).json()
    assert run["recipient_count"] == 3
    assert run["pending_count"] == 3

    assert client.post(f"/api/runs/{run['id']}/dry-run").status_code == 200
    assert client.post(f"/api/runs/{run['id']}/test").status_code == 200

    execute = client.post(f"/api/runs/{run['id']}/execute", json={"confirm_count": 3})
    assert execute.status_code == 200, execute.text

    for _ in range(50):
        status = client.get(f"/api/runs/{run['id']}").json()
        if status["status"] in ("done", "failed"):
            break
        time.sleep(0.1)
    assert status["status"] == "done"
    assert status["sent_count"] == 3
    assert status["skipped_count"] == 0
    assert status["pending_count"] == 0

    # Both children's messages went out, each rendered with its own fields.
    assert sent[1:] == [
        ("989123456781", "Hello Ali from Alpha"),
        ("989123456781", "Hello Sara from Beta"),
        ("989123456782", "Hello Reza from Gamma"),
    ]


def test_execute_rejects_the_old_deduped_count(client: TestClient, monkeypatch) -> None:
    """Guard against the fix regressing back to a distinct-number count."""
    monkeypatch.setattr(BaleClient, "upload_file", lambda self, path, filename=None: "file-1")
    monkeypatch.setattr(BaleClient, "send_message", lambda self, phone, text, file_id=None: "m")

    client.put("/api/settings", json={"bot_id": "1", "api_key": "secret"})
    recipient_list = _make_specialized_list(
        client,
        [
            {"Phone": "09123456781", "File": "a.jpg"},
            {"Phone": "09123456781", "File": "b.jpg"},
        ],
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
    client.post(f"/api/runs/{run['id']}/dry-run")

    response = client.post(f"/api/runs/{run['id']}/execute", json={"confirm_count": 1})
    assert response.status_code == 400
    assert "(2)" in response.json()["detail"]


@pytest.mark.parametrize("failing_child", ["Ali", "Sara"])
def test_retry_targets_the_failed_occurrence_not_the_whole_number(
    client: TestClient, monkeypatch, failing_child: str
) -> None:
    """A retry must re-send only the occurrence that failed.

    Both rows below share a phone number — one parent, two children at
    different schools — so a retry keyed on the number alone would send the
    already-delivered sibling's message a second time. Parametrised over which
    occurrence fails because selecting by count alone gets the first case right
    and the second one wrong.
    """
    sent: list[tuple[str, str]] = []
    failing_text = {
        "Ali": "Hello Ali from Alpha",
        "Sara": "Hello Sara from Beta",
    }[failing_child]
    should_fail = {failing_text}

    def fake_send(self, phone, text, file_id=None):
        if text in should_fail:
            raise BaleError(
                '400: {"error_data":[{"phone_number":"x","code":21,'
                '"description":"you reached the maximum number of contacts"}]}'
            )
        sent.append((phone, text))
        return "msg-id"

    monkeypatch.setattr(BaleClient, "upload_file", lambda self, path, filename=None: "file-1")
    monkeypatch.setattr(BaleClient, "send_message", fake_send)

    client.put("/api/settings", json={"bot_id": "1", "api_key": "secret"})
    uploaded = _upload_excel(
        client,
        [
            {"Phone": "09123456781", "Name": "Ali", "School": "Alpha", "File": "clip.mp4"},
            {"Phone": "09123456781", "Name": "Sara", "School": "Beta", "File": "clip.mp4"},
            {"Phone": "09123456782", "Name": "Reza", "School": "Gamma", "File": "clip.mp4"},
        ],
    )
    recipient_list = client.post(
        "/api/lists",
        json={
            "name": "repeat",
            "sources": [
                {
                    "asset_id": uploaded["asset_id"],
                    "phone_columns": ["Phone"],
                    "field_columns": ["Name", "School"],
                    "attachment_columns": ["File"],
                }
            ],
        },
    ).json()
    bundle = _upload_bundle(client, {"clip.mp4": b"video"})
    run = client.post(
        "/api/runs",
        json={
            "list_id": recipient_list["id"],
            "text": "Hello $Name from $School",
            "attachment_column": "File",
            "bundle_asset_id": bundle["asset_id"],
        },
    ).json()

    client.post(f"/api/runs/{run['id']}/dry-run")
    client.post(f"/api/runs/{run['id']}/execute", json={"confirm_count": run["pending_count"]})
    for _ in range(50):
        parent = client.get(f"/api/runs/{run['id']}").json()
        if parent["status"] in ("done", "failed"):
            break
        time.sleep(0.1)
    assert parent["sent_count"] == 2 and parent["failed_count"] == 1

    should_fail.clear()
    child = client.post(f"/api/runs/{run['id']}/retry", json={"codes": [21]}).json()
    # Only the one failed occurrence — not both rows sharing that number.
    assert child["recipient_count"] == 1
    assert child["pending_count"] == 1

    delivered_before = len(sent)
    client.post(f"/api/runs/{child['id']}/dry-run")
    execute = client.post(
        f"/api/runs/{child['id']}/execute", json={"confirm_count": child["pending_count"]}
    )
    assert execute.status_code == 200, execute.text
    for _ in range(50):
        status = client.get(f"/api/runs/{child['id']}").json()
        if status["status"] in ("done", "failed"):
            break
        time.sleep(0.1)
    assert status["status"] == "done"

    # Exactly the failed message, rendered with its own occupant's fields.
    assert sent[delivered_before:] == [("989123456781", failing_text)]
