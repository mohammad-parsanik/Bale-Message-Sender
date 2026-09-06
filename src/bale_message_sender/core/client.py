"""Thin client over the Bale Safir bot API."""

from __future__ import annotations

import logging
import time
from pathlib import Path

import requests

from .config import Settings

logger = logging.getLogger(__name__)


class BaleError(RuntimeError):
    """Raised when the API rejects a request in a non-retryable way."""


def _rewind_files(files: dict | None) -> None:
    """Return every file handle to the start before another attempt.

    ``requests`` reads each handle to EOF while sending, so re-posting the
    same ``files`` mapping would upload an empty body — which Bale answers
    with ``400 "Failed to Parse Request"``, and ``_post`` treats 400 as
    permanent and gives up. A timed-out upload of a large attachment is
    exactly the case the retry exists for, so it must start from byte zero.
    """
    if not files:
        return
    for value in files.values():
        handle = value[1] if isinstance(value, tuple) else value
        if hasattr(handle, "seek"):
            handle.seek(0)


class BaleClient:
    def __init__(self, settings: Settings, session: requests.Session | None = None) -> None:
        self._settings = settings
        self._session = session or requests.Session()
        self._last_send_at = 0.0

    # -- internals ---------------------------------------------------------

    def _throttle(self) -> None:
        """Space outbound calls to stay under the configured rate."""
        rate = self._settings.send_rate_per_sec
        if rate <= 0:
            return
        min_gap = 1.0 / rate
        elapsed = time.monotonic() - self._last_send_at
        if elapsed < min_gap:
            time.sleep(min_gap - elapsed)
        self._last_send_at = time.monotonic()

    def _post(self, url: str, timeout: float | None = None, **kwargs) -> dict:
        last_exc: Exception | None = None
        for attempt in range(1, self._settings.max_retries + 1):
            self._throttle()
            _rewind_files(kwargs.get("files"))
            try:
                response = self._session.post(
                    url, timeout=timeout or self._settings.request_timeout, **kwargs
                )
                # 4xx other than rate limiting will not succeed on retry.
                if 400 <= response.status_code < 500 and response.status_code != 429:
                    raise BaleError(f"{response.status_code}: {response.text[:200]}")
                response.raise_for_status()
                return response.json()
            except (requests.RequestException, ValueError) as exc:
                last_exc = exc
                logger.warning("attempt %d/%d failed: %s", attempt, self._settings.max_retries, exc)
                if attempt < self._settings.max_retries:
                    time.sleep(self._settings.retry_delay * attempt)  # linear backoff
        raise BaleError(f"giving up after {self._settings.max_retries} attempts: {last_exc}")

    # -- public API --------------------------------------------------------

    def upload_file(self, path: Path, filename: str | None = None) -> str:
        """Upload a local file and return its file_id.

        ``filename`` overrides the name reported to Bale (and shown to the
        recipient) when it differs from the file's on-disk name — e.g.
        uploads stored under a collision-proof random name.
        """
        if not path.is_file():
            raise FileNotFoundError(path)

        with path.open("rb") as handle:
            result = self._post(
                self._settings.upload_url,
                # Attachments are whole files (a 15 MB video is normal), not a
                # few hundred bytes of JSON — they need their own, far longer
                # budget than the per-message timeout.
                timeout=self._settings.upload_timeout,
                headers={"api-access-key": self._settings.api_key},
                files={"file": (filename or path.name, handle)},
            )

        file_id = result.get("file_id")
        if not file_id:
            raise BaleError(f"upload returned no file_id: {result}")
        return file_id

    def send_message(self, phone_number: str, text: str, file_id: str | None = None) -> str:
        """Send a message to one phone number. Returns the message id."""
        message: dict[str, str] = {"text": text}
        if file_id:
            message["file_id"] = file_id

        result = self._post(
            self._settings.send_url,
            headers={
                "api-access-key": self._settings.api_key,
                "Content-Type": "application/json",
            },
            json={
                "bot_id": self._settings.bot_id,
                "phone_number": phone_number,
                "message_data": {"message": message},
            },
        )

        message_id = result.get("message_id")
        if message_id is None:
            raise BaleError(f"send rejected: {result}")
        return str(message_id)
