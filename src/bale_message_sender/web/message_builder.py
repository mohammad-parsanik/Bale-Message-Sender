"""Turns a Run row into a core.campaign.Message + recipient list.

Shared by the synchronous dry-run/test endpoints (routes/runs.py) and the
background execute worker (worker.py), so the two never diverge on what
"send this run" actually means.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.campaign import Message
from ..core.recipients import Recipient
from .models import Asset, ListRow, Run, RunResult
from .storage import load_bundle_file_map


def load_run_recipients(db: Session, run: Run) -> list[Recipient]:
    rows = db.execute(select(ListRow).where(ListRow.list_id == run.list_id)).scalars().all()

    if run.parent_run_id is not None and run.retry_error_codes:
        allowed = _phones_failed_with_codes(db, run.parent_run_id, run.retry_error_codes)
        rows = [row for row in rows if row.phone in allowed]

    return [Recipient(phone=row.phone, fields=row.fields) for row in rows]


def _phones_failed_with_codes(db: Session, parent_run_id: int, codes: list[int]) -> set[str]:
    rows = db.execute(
        select(RunResult.phone).where(
            RunResult.run_id == parent_run_id,
            RunResult.batch == "real",
            RunResult.status == "failed",
            RunResult.error_code.in_(codes),
        )
    ).scalars()
    return set(rows)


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
