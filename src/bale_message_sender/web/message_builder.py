"""Turns a Run row into a core.campaign.Message + recipient list.

Shared by the synchronous dry-run/test endpoints (routes/runs.py) and the
background execute worker (worker.py), so the two never diverge on what
"send this run" actually means.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.campaign import Message, pending_recipients
from ..core.recipients import Recipient
from .ledger import DbLedger
from .models import Asset, ListRow, Run, RunResult
from .storage import load_bundle_file_map


def load_run_recipients(db: Session, run: Run) -> list[Recipient]:
    """The recipients of ``run``, in list order.

    For a retry this is the subset of its parent's recipients that failed with
    one of the chosen error codes — selected by position, not by phone number.
    A number may appear more than once in a specialized-mode list, each
    occurrence carrying its own fields and file, and only the occurrences that
    actually failed should be sent again.
    """
    rows = db.execute(select(ListRow).where(ListRow.list_id == run.list_id)).scalars().all()
    recipients = [Recipient(phone=row.phone, fields=row.fields) for row in rows]

    if run.parent_run_id is not None and run.retry_error_codes:
        parent = db.get(Run, run.parent_run_id)
        if parent is None:
            return []
        # Recurse: a retry of a retry must be positioned against the list its
        # own parent sent, not against the full recipient list.
        parent_recipients = load_run_recipients(db, parent)
        failed = _failed_positions(db, parent.id, run.retry_error_codes)
        return [r for index, r in enumerate(parent_recipients) if index in failed]

    return recipients


def pending_recipient_count(
    db: Session, run: Run, recipients: list[Recipient] | None = None
) -> int:
    """How many messages a real batch still owes — the number the execute
    endpoint demands as confirmation, and the number the panel tells the user
    to type.

    Deliberately answered by the same ``pending_recipients`` the worker uses to
    decide what to send, against the same ledger. When the two were derived
    separately they disagreed on any list holding a repeated number: the panel
    offered the occurrence count, execute wanted the distinct-number count, and
    no value the user could type satisfied both.
    """
    if recipients is None:
        recipients = load_run_recipients(db, run)
    ledger = DbLedger(db, run.id, batch="real", resume=True)
    return len(pending_recipients(recipients, ledger))


def _failed_positions(db: Session, parent_run_id: int, codes: list[int]) -> set[int]:
    """Positions in the parent's recipient list that failed with one of ``codes``.

    Relies on the parent's real-batch results being one row per recipient, in
    send order — which holds because ``execute`` refuses to run a run twice
    (it demands a status of dry_run_done/test_done, and a finished run is
    "done"), so nothing ever appends a second row for the same recipient.
    Matching on position rather than on the phone number is what keeps a retry
    from re-sending a message that a repeated number already received.
    """
    rows = db.execute(
        select(RunResult.status, RunResult.error_code)
        .where(RunResult.run_id == parent_run_id, RunResult.batch == "real")
        .order_by(RunResult.id)
    ).all()
    return {
        index
        for index, (status, error_code) in enumerate(rows)
        if status == "failed" and error_code in codes
    }


def resolve_attachment(db: Session, run: Run) -> Asset | None:
    """The standard-mode shared attachment asset, if this run has one."""
    if run.attachment_asset_id is None:
        return None
    return db.get(Asset, run.attachment_asset_id)


class BundleNotFound(RuntimeError):
    pass


def build_message(db: Session, run: Run) -> Message:
    """Standard mode: one shared attachment (or none) for every recipient.

    Specialized mode (``run.attachment_column`` set): each recipient's
    attachment is looked up by filename in the matched bundle at send time,
    via ``Message.attachment_resolver`` — core.campaign uploads and caches
    each unique file once, same as the shared-attachment case.
    """
    if run.attachment_column is None:
        asset = resolve_attachment(db, run)
        return Message(
            text=run.text,
            attachment=Path(asset.stored_path) if asset else None,
            attachment_name=asset.original_name if asset else None,
        )

    bundle = db.get(Asset, run.bundle_asset_id) if run.bundle_asset_id else None
    if bundle is None:
        raise BundleNotFound("this run's bundle is missing")
    file_map = load_bundle_file_map(Path(bundle.stored_path))
    column = run.attachment_column

    def resolver(recipient: Recipient) -> Path | None:
        name = recipient.fields.get(column)
        return file_map.get(name) if name else None

    return Message(text=run.text, attachment_resolver=resolver)
