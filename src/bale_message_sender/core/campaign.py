"""Campaign orchestration: template rendering, resume ledger, batch sending."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from string import Template

from .client import BaleClient, BaleError
from .recipients import Recipient

logger = logging.getLogger(__name__)


@dataclass
class Message:
    """What to send. ``text`` may contain $placeholders filled per recipient."""

    text: str
    attachment: Path | None = None
    #: Filename to present to Bale for ``attachment``, overriding its on-disk
    #: name — attachments are stored under a collision-proof random name, so
    #: without this the recipient would see that random name instead of the
    #: file they were told about. Not needed for attachment_resolver paths
    #: (specialized mode), which already resolve to real filenames.
    attachment_name: str | None = None
    #: Resolves a per-recipient attachment, overriding ``attachment`` when
    #: set. Used for specialized-mode sends where each recipient gets a
    #: different file; run_campaign doesn't care where the mapping comes from.
    attachment_resolver: Callable[[Recipient], Path | None] | None = None
    #: Filled in by run_campaign as attachments are uploaded, keyed by path,
    #: so a file already uploaded (e.g. for an earlier recipient, or the test
    #: batch before the real batch) is never uploaded twice.
    _file_ids: dict[Path, str] = field(default_factory=dict)

    def render(self, recipient: Recipient) -> str:
        if "$" not in self.text:
            return self.text
        return Template(self.text).safe_substitute(recipient.fields)

    def resolve_attachment(self, recipient: Recipient) -> Path | None:
        if self.attachment_resolver is not None:
            return self.attachment_resolver(recipient)
        return self.attachment


@dataclass
class Result:
    sent: int = 0
    failed: int = 0
    skipped: int = 0


class Ledger:
    """Append-only record of delivered numbers, so a rerun resumes rather than
    double-sending. This is the safety net for interrupted 2000-recipient runs.
    """

    def __init__(self, path: Path, resume: bool = True) -> None:
        """``resume=False`` still appends to ``path`` but never skips a
        recipient because of what's already in it — for the test-number
        batch, which should resend every time, not just once ever.
        """
        self._path = path
        self._done: set[str] = set()
        if resume and path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if entry.get("status") == "sent":
                    self._done.add(entry["phone"])
            logger.info("ledger %s: %d already delivered", path.name, len(self._done))

    def __contains__(self, phone: str) -> bool:
        return phone in self._done

    def record(self, phone: str, status: str, detail: str = "") -> None:
        if status == "sent":
            self._done.add(phone)
        entry = {
            "phone": phone,
            "status": status,
            "detail": detail,
            "at": datetime.now(UTC).isoformat(),
        }
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def run_campaign(
    client: BaleClient,
    recipients: list[Recipient],
    message: Message,
    ledger: Ledger,
    dry_run: bool = True,
) -> Result:
    """Send ``message`` to every recipient not already in ``ledger``.

    With ``dry_run`` set (the default) nothing leaves the machine: the run only
    logs what it would have sent.
    """
    result = Result()
    total = len(recipients)

    for index, recipient in enumerate(recipients, start=1):
        if recipient.phone in ledger:
            result.skipped += 1
            continue

        text = message.render(recipient)

        if dry_run:
            logger.info("[dry-run] %d/%d -> %s: %s", index, total, recipient.phone, text[:60])
            result.sent += 1
            continue

        attachment_path = message.resolve_attachment(recipient)
        file_id = None
        if attachment_path is not None:
            file_id = message._file_ids.get(attachment_path)
            if file_id is None:
                file_id = client.upload_file(attachment_path, message.attachment_name)
                message._file_ids[attachment_path] = file_id
                logger.info("uploaded %s -> file_id=%s", attachment_path.name, file_id)

        try:
            message_id = client.send_message(recipient.phone, text, file_id)
            ledger.record(recipient.phone, "sent", message_id)
            result.sent += 1
        except BaleError as exc:
            logger.error("%d/%d -> %s failed: %s", index, total, recipient.phone, exc)
            ledger.record(recipient.phone, "failed", str(exc))
            result.failed += 1

        if index % 50 == 0:
            logger.info(
                "progress %d/%d (sent=%d failed=%d)", index, total, result.sent, result.failed
            )

    return result
