import io

import pytest
import requests

from bale_message_sender.core.client import BaleClient, BaleError
from bale_message_sender.core.config import Settings


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = text

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


class RecordingSession:
    """Replays a scripted list of outcomes, recording what each POST sent."""

    def __init__(self, outcomes):
        self._outcomes = list(outcomes)
        self.bodies_sent: list[bytes] = []
        self.timeouts: list[float] = []

    def post(self, url, timeout=None, **kwargs):
        self.timeouts.append(timeout)
        files = kwargs.get("files")
        if files:
            # requests reads the handle to EOF while sending; mimic that so a
            # handle left at EOF shows up as an empty body on the next attempt.
            handle = next(iter(files.values()))[1]
            self.bodies_sent.append(handle.read())

        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _settings(**overrides):
    defaults = dict(api_key="k", bot_id=1, max_retries=3, retry_delay=0, send_rate_per_sec=0)
    return Settings(**{**defaults, **overrides})


def test_upload_retry_resends_the_whole_file_after_a_timeout(tmp_path):
    """The bug: a timed-out upload retried with a handle already at EOF, so
    Bale got an empty body and answered 400 "Failed to Parse Request" — which
    _post treats as permanent, turning a recoverable timeout into a failure.
    """
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"x" * 1024)

    session = RecordingSession(
        [
            requests.Timeout("read timed out"),
            FakeResponse(payload={"file_id": "f-1"}),
        ]
    )
    client = BaleClient(_settings(), session=session)

    assert client.upload_file(path) == "f-1"
    assert session.bodies_sent == [b"x" * 1024, b"x" * 1024]


def test_upload_uses_the_upload_timeout_not_the_message_one(tmp_path):
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"video")

    session = RecordingSession([FakeResponse(payload={"file_id": "f-1"})])
    client = BaleClient(_settings(request_timeout=30, upload_timeout=600), session=session)
    client.upload_file(path)

    assert session.timeouts == [600]


def test_send_message_still_uses_the_request_timeout():
    session = RecordingSession([FakeResponse(payload={"message_id": 7})])
    client = BaleClient(_settings(request_timeout=30, upload_timeout=600), session=session)

    assert client.send_message("989120000001", "hi") == "7"
    assert session.timeouts == [30]


def test_a_400_is_not_retried():
    session = RecordingSession([FakeResponse(status_code=400, text='"Failed to Parse Request"')])
    client = BaleClient(_settings(), session=session)

    with pytest.raises(BaleError, match="400"):
        client.send_message("989120000001", "hi")
    assert len(session.timeouts) == 1


def test_rewind_skips_handles_that_cannot_seek(tmp_path):
    """files= may hold a plain stream; rewinding must not crash on one."""
    session = RecordingSession([FakeResponse(payload={"file_id": "f-1"})])
    client = BaleClient(_settings(), session=session)
    stream = io.BytesIO(b"data")

    result = client._post("http://x", files={"file": ("a.bin", stream)})
    assert result == {"file_id": "f-1"}
