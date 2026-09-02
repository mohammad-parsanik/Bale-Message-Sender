"""Composing and sending: create a run, then walk it through
dry-run -> test -> execute, same as the CLI's three-stage safety flow.

Dry runs and test sends are small/fast and run synchronously in the request
handler. Execute is the long one (up to thousands of recipients) and runs in
the RunManager's background thread; the client polls status/events while it
runs.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func, select

from ...core.campaign import Message, run_campaign
from ...core.client import BaleClient
from ...core.config import Settings
from ...core.recipients import Recipient
from ..auth import get_current_user
from ..bale_settings import SettingsNotConfigured, load_core_settings
from ..ledger import DbLedger, capture_logs
from ..message_builder import (
    BundleNotFound,
    build_message,
    load_run_recipients,
    pending_recipient_count,
    resolve_attachment,
)
from ..models import Asset, ListRow, RecipientList, Run, RunEvent, RunResult
from ..storage import load_bundle_file_map
from ..worker import RunAlreadyActive

router = APIRouter(prefix="/api/runs", tags=["runs"], dependencies=[Depends(get_current_user)])

_MAX_MISSING_SAMPLES = 10


class CreateRunRequest(BaseModel):
    list_id: int
    text: str
    #: Standard mode: one shared file for everyone.
    attachment_asset_id: int | None = None
    #: Specialized mode: a list column holding each recipient's filename,
    #: resolved against bundle_asset_id. Both must be set together, and not
    #: alongside attachment_asset_id.
    attachment_column: str | None = None
    bundle_asset_id: int | None = None


class RunOut(BaseModel):
    id: int
    list_id: int
    text: str
    status: str
    sent_count: int
    failed_count: int
    skipped_count: int
    recipient_count: int
    #: Messages still owed on the real batch, and the value ``execute`` wants
    #: back as ``confirm_count``. Not derivable from the counts above — a
    #: repeated number owes one message per occurrence — so it is served
    #: rather than recomputed in the client.
    pending_count: int
    attachment_column: str | None = None
    parent_run_id: int | None = None


def _live_counts(db, run_id: int) -> tuple[int, int]:
    """Sent/failed so far on the real batch, from the ledger.

    ``Run.sent_count``/``failed_count`` are only written when the worker
    finishes, so while a run is in flight they are both still 0 — the panel's
    progress bar sat at zero for the whole batch and only moved once there was
    nothing left to watch. The ledger is written per recipient as the send
    happens, and (unlike the worker's end-of-run totals) already includes rows
    from an interrupted earlier attempt that resume skipped, so these count
    against the full recipient list.
    """
    rows = db.execute(
        select(RunResult.status, func.count())
        .where(RunResult.run_id == run_id, RunResult.batch == "real")
        .group_by(RunResult.status)
    ).all()
    counts = dict(rows)
    return counts.get("sent", 0), counts.get("failed", 0)


def _run_out(db, run: Run) -> RunOut:
    recipients = load_run_recipients(db, run)
    sent, failed = (
        _live_counts(db, run.id) if run.status == "running" else (run.sent_count, run.failed_count)
    )
    return RunOut(
        id=run.id,
        list_id=run.list_id,
        text=run.text,
        status=run.status,
        sent_count=sent,
        failed_count=failed,
        skipped_count=run.skipped_count,
        recipient_count=len(recipients),
        pending_count=pending_recipient_count(db, run, recipients),
        attachment_column=run.attachment_column,
        parent_run_id=run.parent_run_id,
    )


def _preflight_specialized(db, list_id: int, attachment_column: str, bundle: Asset) -> None:
    """Every list row's filename must exist in the bundle before a run can be
    created — surfacing the problem now beats failing mid-batch later.
    """
    file_map = load_bundle_file_map(Path(bundle.stored_path))
    rows = db.execute(select(ListRow).where(ListRow.list_id == list_id)).scalars().all()

    missing: list[str] = []
    empty_count = 0
    for row in rows:
        name = row.fields.get(attachment_column)
        if not name:
            empty_count += 1
        elif name not in file_map:
            missing.append(name)

    if not missing and not empty_count:
        return

    parts = []
    if missing:
        unique_missing = sorted(set(missing))
        shown = ", ".join(unique_missing[:_MAX_MISSING_SAMPLES])
        more = (
            f" (+{len(unique_missing) - _MAX_MISSING_SAMPLES} more)"
            if len(unique_missing) > _MAX_MISSING_SAMPLES
            else ""
        )
        parts.append(f"{len(missing)} rows reference a file not in the bundle: {shown}{more}")
    if empty_count:
        parts.append(f"{empty_count} rows have no value in column {attachment_column!r}")
    raise HTTPException(status_code=400, detail="; ".join(parts))


@router.post("", response_model=RunOut)
def create_run(payload: CreateRunRequest, request: Request) -> RunOut:
    db = request.state.db
    record_list = db.get(RecipientList, payload.list_id)
    if record_list is None:
        raise HTTPException(status_code=404, detail="list not found")

    if payload.attachment_column or payload.bundle_asset_id:
        if not (payload.attachment_column and payload.bundle_asset_id):
            raise HTTPException(
                status_code=400, detail="attachment_column and bundle_asset_id must be set together"
            )
        if payload.attachment_asset_id is not None:
            raise HTTPException(
                status_code=400,
                detail="choose either a shared attachment or a per-recipient "
                "attachment column, not both",
            )
        if payload.attachment_column not in record_list.attachment_columns:
            raise HTTPException(
                status_code=400,
                detail=f"{payload.attachment_column!r} is not an attachment column on this list",
            )
        bundle = db.get(Asset, payload.bundle_asset_id)
        if bundle is None or bundle.kind != "bundle":
            raise HTTPException(status_code=404, detail="bundle not found")
        _preflight_specialized(db, payload.list_id, payload.attachment_column, bundle)
    elif (
        payload.attachment_asset_id is not None
        and db.get(Asset, payload.attachment_asset_id) is None
    ):
        raise HTTPException(status_code=404, detail="attachment not found")

    run = Run(
        list_id=payload.list_id,
        text=payload.text,
        attachment_asset_id=payload.attachment_asset_id,
        attachment_column=payload.attachment_column,
        bundle_asset_id=payload.bundle_asset_id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return _run_out(db, run)


@router.get("/{run_id}", response_model=RunOut)
def get_run(run_id: int, request: Request) -> RunOut:
    db = request.state.db
    run = db.get(Run, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="not found")
    return _run_out(db, run)


class SendResultOut(BaseModel):
    sent: int
    failed: int
    skipped: int
    preview: list[str] = []


def _dry_run_settings() -> Settings:
    return Settings(api_key="dry-run", bot_id=0)


def _render_preview_line(message, recipient: Recipient, run: Run) -> str:
    line = message.render(recipient)
    if run.attachment_column:
        path = message.resolve_attachment(recipient)
        line += f"  [attachment: {path.name if path else 'MISSING'}]"
    return line


class NoRecipients(RuntimeError):
    pass


def _test_message(db, run: Run) -> Message:
    """What the test numbers actually get sent.

    Standard mode: the raw run text/attachment — test numbers aren't list
    rows, so $placeholders are intentionally left unresolved (same gap the
    CLI has always had; nothing new here).

    Specialized mode: there's no meaningful per-recipient content without a
    recipient, so the test numbers get the first real row's fully rendered
    text and resolved attachment — a true preview of what row 1 will receive.
    """
    if run.attachment_column is None:
        asset = resolve_attachment(db, run)
        return Message(
            text=run.text,
            attachment=Path(asset.stored_path) if asset else None,
            attachment_name=asset.original_name if asset else None,
        )

    first_row = db.execute(
        select(ListRow).where(ListRow.list_id == run.list_id).limit(1)
    ).scalar_one_or_none()
    if first_row is None:
        raise NoRecipients("the list has no recipients")

    base_message = build_message(db, run)
    sample = Recipient(phone=first_row.phone, fields=first_row.fields)
    return Message(
        text=base_message.render(sample), attachment=base_message.resolve_attachment(sample)
    )


@router.post("/{run_id}/dry-run", response_model=SendResultOut)
def dry_run(run_id: int, request: Request) -> SendResultOut:
    db = request.state.db
    run = db.get(Run, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="not found")

    recipients = load_run_recipients(db, run)
    if not recipients:
        raise HTTPException(status_code=400, detail="the list has no recipients")

    try:
        message = build_message(db, run)
    except BundleNotFound as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    preview = [_render_preview_line(message, r, run) for r in recipients[:3]]

    client = BaleClient(_dry_run_settings())
    ledger = DbLedger(db, run_id, batch="dry", resume=False)
    detach_logging = capture_logs(request.state.session_factory, run_id)
    try:
        result = run_campaign(client, recipients, message, ledger, dry_run=True)
    finally:
        detach_logging()

    run.status = "dry_run_done"
    db.commit()
    return SendResultOut(
        sent=result.sent, failed=result.failed, skipped=result.skipped, preview=preview
    )


@router.post("/{run_id}/test", response_model=SendResultOut)
def test_send(run_id: int, request: Request) -> SendResultOut:
    db = request.state.db
    run = db.get(Run, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="not found")
    if run.status == "draft":
        raise HTTPException(status_code=400, detail="run a dry run first")

    try:
        settings = load_core_settings(db, request.state.web_config)
    except SettingsNotConfigured as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not settings.test_numbers:
        raise HTTPException(
            status_code=400, detail="no test numbers configured — add some in Settings"
        )

    test_recipients = [Recipient(phone=p) for p in settings.test_numbers]
    try:
        message = _test_message(db, run)
    except BundleNotFound as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except NoRecipients as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    client = BaleClient(settings)
    ledger = DbLedger(db, run_id, batch="test", resume=False)
    detach_logging = capture_logs(request.state.session_factory, run_id)
    try:
        result = run_campaign(client, test_recipients, message, ledger, dry_run=False)
    finally:
        detach_logging()

    run.status = "test_done" if result.failed == 0 else "test_failed"
    db.commit()
    return SendResultOut(sent=result.sent, failed=result.failed, skipped=result.skipped)


class ExecuteRequest(BaseModel):
    #: Must equal the number of pending recipients — a deliberate typo-guard
    #: before a real batch goes out, mirroring the CLI's confirmation prompt.
    confirm_count: int


class ExecuteOut(BaseModel):
    status: str


@router.post("/{run_id}/execute", response_model=ExecuteOut)
def execute(run_id: int, payload: ExecuteRequest, request: Request) -> ExecuteOut:
    db = request.state.db
    run = db.get(Run, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="not found")

    # Checked first and separately from the status validation below: a run
    # already "running" is a 409 (try again later), not a 400 (fix your
    # request) — those are different problems for the client to react to.
    active_id = request.state.run_manager.active_run_id
    if active_id is not None:
        raise HTTPException(status_code=409, detail=f"run {active_id} is already in progress")

    try:
        settings = load_core_settings(db, request.state.web_config)
    except SettingsNotConfigured as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    if settings.test_numbers and run.status != "test_done":
        raise HTTPException(
            status_code=400,
            detail="send a successful test batch first (test numbers are configured)",
        )
    if not settings.test_numbers and run.status not in ("dry_run_done", "test_done"):
        raise HTTPException(status_code=400, detail="run a dry run first")

    pending_count = pending_recipient_count(db, run)

    if payload.confirm_count != pending_count:
        raise HTTPException(
            status_code=400,
            detail=f"confirm_count must equal the pending recipient count ({pending_count})",
        )

    try:
        request.state.run_manager.start_execute(run_id)
    except RunAlreadyActive as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None

    return ExecuteOut(status="started")


class EventOut(BaseModel):
    id: int
    level: str
    message: str
    at: str


@router.get("/{run_id}/events", response_model=list[EventOut])
def get_events(run_id: int, request: Request, since: int = 0) -> list[EventOut]:
    db = request.state.db
    rows = db.execute(
        select(RunEvent).where(RunEvent.run_id == run_id, RunEvent.id > since).order_by(RunEvent.id)
    ).scalars()
    return [EventOut(id=r.id, level=r.level, message=r.message, at=r.at.isoformat()) for r in rows]


class ResultRowOut(BaseModel):
    phone: str
    status: str
    #: The Bale API's human-readable reason (e.g. "phone number is not bale
    #: user"), or None for successes and non-API failures. Prefer this over
    #: ``detail`` for display; ``detail`` is the raw error text for debugging.
    error_description: str | None
    detail: str
    at: str


@router.get("/{run_id}/results", response_model=list[ResultRowOut])
def get_results(
    run_id: int, request: Request, batch: str = "real", status: str | None = None
) -> list[ResultRowOut]:
    db = request.state.db
    query = select(RunResult).where(RunResult.run_id == run_id, RunResult.batch == batch)
    if status:
        query = query.where(RunResult.status == status)
    rows = db.execute(query.order_by(RunResult.id)).scalars()
    return [
        ResultRowOut(
            phone=r.phone,
            status=r.status,
            error_description=r.error_description,
            detail=r.detail,
            at=r.at.isoformat(),
        )
        for r in rows
    ]


class ErrorGroupOut(BaseModel):
    code: int | None
    description: str | None
    count: int
    #: True for codes it's usually pointless to retry (e.g. 17 = not a Bale
    #: user). The client pre-checks everything else, matching PLAN.md's
    #: confirmed default (17 off, 21 on).
    default_skip: bool


#: Bale error codes not worth retrying without a manual fix first.
_NON_RETRYABLE_CODES = {17}  # "phone number is not bale user"


@router.get("/{run_id}/error-summary", response_model=list[ErrorGroupOut])
def error_summary(run_id: int, request: Request) -> list[ErrorGroupOut]:
    db = request.state.db
    if db.get(Run, run_id) is None:
        raise HTTPException(status_code=404, detail="not found")

    rows = db.execute(
        select(RunResult.error_code, RunResult.error_description)
        .where(RunResult.run_id == run_id, RunResult.batch == "real", RunResult.status == "failed")
        .order_by(RunResult.id)
    ).all()

    groups: dict[int | None, dict] = {}
    for code, description in rows:
        entry = groups.setdefault(code, {"description": description, "count": 0})
        entry["count"] += 1
        if description:
            entry["description"] = description

    return [
        ErrorGroupOut(
            code=code,
            description=data["description"],
            count=data["count"],
            default_skip=code in _NON_RETRYABLE_CODES,
        )
        for code, data in sorted(groups.items(), key=lambda kv: (kv[0] is None, kv[0]))
    ]


class RetryRequest(BaseModel):
    codes: list[int]


@router.post("/{run_id}/retry", response_model=RunOut)
def retry(run_id: int, payload: RetryRequest, request: Request) -> RunOut:
    db = request.state.db
    parent = db.get(Run, run_id)
    if parent is None:
        raise HTTPException(status_code=404, detail="not found")
    if parent.status not in ("done", "failed"):
        raise HTTPException(status_code=400, detail="the run being retried must have finished")
    if not payload.codes:
        raise HTTPException(status_code=400, detail="choose at least one error code to retry")

    matching = db.execute(
        select(RunResult.id).where(
            RunResult.run_id == run_id,
            RunResult.batch == "real",
            RunResult.status == "failed",
            RunResult.error_code.in_(payload.codes),
        )
    ).first()
    if matching is None:
        raise HTTPException(status_code=400, detail="no failed recipients match those error codes")

    child = Run(
        list_id=parent.list_id,
        text=parent.text,
        attachment_asset_id=parent.attachment_asset_id,
        attachment_column=parent.attachment_column,
        bundle_asset_id=parent.bundle_asset_id,
        parent_run_id=parent.id,
        retry_error_codes=payload.codes,
    )
    db.add(child)
    db.commit()
    db.refresh(child)
    return _run_out(db, child)
