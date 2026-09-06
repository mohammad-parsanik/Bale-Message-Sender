import pytest

from bale_message_sender.core.campaign import Ledger, Message, run_campaign
from bale_message_sender.core.client import BaleError
from bale_message_sender.core.recipients import Recipient


class FakeClient:
    def __init__(self, fail_on: set[str] | None = None):
        self.sent: list[tuple[str, str]] = []
        self.uploads = 0
        self.uploaded_filenames: list[str] = []
        self._fail_on = fail_on or set()

    def upload_file(self, path, filename=None):
        self.uploads += 1
        self.uploaded_filenames.append(filename or path.name)
        return "file-1"

    def send_message(self, phone, text, file_id=None):
        if phone in self._fail_on:
            raise BaleError("rejected")
        self.sent.append((phone, text))
        return "msg-1"


@pytest.fixture
def people():
    return [Recipient("989120000001", {"link": "one"}), Recipient("989120000002", {"link": "two"})]


def test_dry_run_sends_nothing(tmp_path, people):
    client = FakeClient()
    result = run_campaign(client, people, Message("hi"), Ledger(tmp_path / "l.jsonl"), dry_run=True)
    assert client.sent == []
    assert result.sent == 2


def test_execute_renders_per_recipient_fields(tmp_path, people):
    client = FakeClient()
    run_campaign(
        client, people, Message("get it at $link"), Ledger(tmp_path / "l.jsonl"), dry_run=False
    )
    assert client.sent == [
        ("989120000001", "get it at one"),
        ("989120000002", "get it at two"),
    ]


def test_ledger_prevents_double_send(tmp_path, people):
    path = tmp_path / "l.jsonl"
    first = FakeClient()
    run_campaign(first, people, Message("hi"), Ledger(path), dry_run=False)

    second = FakeClient()
    result = run_campaign(second, people, Message("hi"), Ledger(path), dry_run=False)

    assert second.sent == []
    assert result.skipped == 2


def test_failures_are_recorded_and_do_not_stop_the_run(tmp_path, people):
    path = tmp_path / "l.jsonl"
    client = FakeClient(fail_on={"989120000001"})
    result = run_campaign(client, people, Message("hi"), Ledger(path), dry_run=False)

    assert result.sent == 1
    assert result.failed == 1
    # The failed number is not marked done, so a rerun retries only that one.
    assert "989120000001" not in Ledger(path)
    assert "989120000002" in Ledger(path)


def test_resume_false_resends_despite_prior_ledger_entries(tmp_path):
    path = tmp_path / "test.jsonl"
    tester = [Recipient("989370000000")]

    first = FakeClient()
    run_campaign(first, tester, Message("v1"), Ledger(path, resume=False), dry_run=False)

    # Re-testing after editing the message must send again, not skip silently
    # because the number is already recorded from the previous test send.
    second = FakeClient()
    result = run_campaign(second, tester, Message("v2"), Ledger(path, resume=False), dry_run=False)

    assert second.sent == [("989370000000", "v2")]
    assert result.sent == 1
    assert result.skipped == 0


def test_attachment_is_uploaded_once_across_a_test_batch_and_the_real_batch(tmp_path, people):
    client = FakeClient()
    message = Message("caption", attachment=tmp_path / "pic.jpg")

    test_recipient = [Recipient("989370000000")]
    run_campaign(client, test_recipient, message, Ledger(tmp_path / "test.jsonl"), dry_run=False)
    run_campaign(client, people, message, Ledger(tmp_path / "main.jsonl"), dry_run=False)

    assert client.uploads == 1


def test_attachment_name_overrides_the_on_disk_stored_filename(tmp_path, people):
    """Uploads are stored under a random collision-proof name; the recipient
    should still see the file's original name, not that random one."""
    client = FakeClient()
    stored_path = tmp_path / "9f2c8b7a1e0d.jpg"
    stored_path.write_bytes(b"data")
    message = Message("caption", attachment=stored_path, attachment_name="vacation-photo.jpg")

    run_campaign(client, people[:1], message, Ledger(tmp_path / "main.jsonl"), dry_run=False)

    assert client.uploaded_filenames == ["vacation-photo.jpg"]


def test_repeated_number_gets_one_message_per_occurrence(tmp_path):
    """A number listed twice with different fields owes two different messages.

    Specialized-mode lists keep every occurrence on purpose (one file and one
    set of template fields each), so the resume ledger must not collapse them.
    """
    client = FakeClient()
    people = [
        Recipient("989120000001", {"name": "Ali"}),
        Recipient("989120000001", {"name": "Sara"}),
        Recipient("989120000002", {"name": "Reza"}),
    ]
    result = run_campaign(
        client, people, Message("hi $name"), Ledger(tmp_path / "l.jsonl"), dry_run=False
    )

    assert client.sent == [
        ("989120000001", "hi Ali"),
        ("989120000001", "hi Sara"),
        ("989120000002", "hi Reza"),
    ]
    assert (result.sent, result.skipped) == (3, 0)


def test_resume_skips_only_the_occurrences_already_delivered(tmp_path):
    """The resume guarantee, on a list with a repeated number.

    An interrupted run that delivered the first of two messages owed to a
    number must, on resume, send the second one and only the second one.
    """
    path = tmp_path / "l.jsonl"
    people = [
        Recipient("989120000001", {"name": "Ali"}),
        Recipient("989120000001", {"name": "Sara"}),
        Recipient("989120000002", {"name": "Reza"}),
    ]

    # First attempt dies after Ali's message: only that occurrence is on record.
    interrupted = Ledger(path)
    interrupted.record("989120000001", "sent", "msg-1")

    client = FakeClient()
    result = run_campaign(client, people, Message("hi $name"), Ledger(path), dry_run=False)

    assert client.sent == [
        ("989120000001", "hi Sara"),
        ("989120000002", "hi Reza"),
    ]
    assert (result.sent, result.skipped) == (2, 1)

    # And a fully delivered list still resumes to a no-op.
    again = FakeClient()
    done = run_campaign(again, people, Message("hi $name"), Ledger(path), dry_run=False)
    assert again.sent == []
    assert done.skipped == 3


class FailingUploadClient(FakeClient):
    """Uploads always fail, the way a rejected or unreachable file does."""

    def upload_file(self, path, filename=None):
        self.uploads += 1
        raise BaleError('400: "Failed to Parse Request"')


def test_failed_upload_is_recorded_not_raised(tmp_path, people):
    """A broken attachment must fail its recipients, not the whole run.

    The upload used to sit outside run_campaign's except, so one bad upload
    escaped as an unhandled exception — a 500 from the panel's test send, and
    a real run marked "failed" mid-batch with nothing in the ledger.
    """
    attachment = tmp_path / "clip.mp4"
    attachment.write_bytes(b"video")
    client = FailingUploadClient()

    result = run_campaign(
        client,
        people,
        Message("hi", attachment=attachment),
        Ledger(tmp_path / "l.jsonl"),
        dry_run=False,
    )

    assert client.sent == []
    assert (result.sent, result.failed) == (0, 2)
    # Attempted once for the shared file, not once per recipient.
    assert client.uploads == 1

    ledger_lines = (tmp_path / "l.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(ledger_lines) == 2
    assert all("Failed to Parse Request" in line for line in ledger_lines)


def test_one_bad_attachment_does_not_block_the_other_recipients(tmp_path, people):
    """Specialized mode: each recipient has its own file, so only the one with
    the broken file fails."""
    good = tmp_path / "good.pdf"
    good.write_bytes(b"pdf")
    missing = tmp_path / "gone.pdf"  # never created

    class PickyClient(FakeClient):
        def upload_file(self, path, filename=None):
            self.uploads += 1
            if not path.is_file():
                raise BaleError(f"no such file: {path}")
            return "file-1"

    client = PickyClient()
    files = {people[0].phone: missing, people[1].phone: good}
    message = Message("hi", attachment_resolver=lambda r: files[r.phone])

    result = run_campaign(client, people, message, Ledger(tmp_path / "l.jsonl"), dry_run=False)

    assert [phone for phone, _ in client.sent] == [people[1].phone]
    assert (result.sent, result.failed) == (1, 1)
