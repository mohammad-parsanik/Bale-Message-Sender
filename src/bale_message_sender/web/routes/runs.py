"""Composing and sending: create a run, then walk it through
dry-run -> test -> execute, same as the CLI's three-stage safety flow.

Dry runs and test sends are small/fast and run synchronously in the request
handler. Execute is the long one (up to thousands of recipients) and runs in
the RunManager's background thread; the client polls status/events while it
runs.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select

from ...core.campaign import Message, run_campaign
from ...core.client import BaleClient
from ...core.config import Settings
from ...core.recipients import Recipient
from ..auth import get_current_user
from ..bale_settings import SettingsNotConfigured, load_core_settings
from ..ledger import DbLedger, capture_logs
from ..models import Asset, ListRow, RecipientList, Run, RunEvent, RunResult
from ..worker import RunAlreadyActive, load_run_recipients, resolve_attachment

router = APIRouter(prefix="/api/runs", tags=["runs"], dependencies=[Depends(get_current_user)])


class CreateRunRequest(BaseModel):
    list_id: int
    text: str
    attachment_asset_id: int | None = None


class RunOut(BaseModel):
    id: int
    list_id: int
    text: str
    status: str
    sent_count: int
    failed_count: int
    skipped_count: int
    recipient_count: int


def _run_out(db, run: Run) -> RunOut:
    recipient_count = (
        db.execute(select(ListRow.id).where(ListRow.list_id == run.list_id)).scalars().all()
    )
    return RunOut(
        id=run.id,
        list_id=run.list_id,
        text=run.text,
        status=run.status,
        sent_count=run.sent_count,
        failed_count=run.failed_count,
        skipped_count=run.skipped_count,
        recipient_count=len(recipient_count),
    )


@router.post("", response_model=RunOut)
def create_run(payload: CreateRunRequest, request: Request) -> RunOut:
    db = request.state.db
    if db.get(RecipientList, payload.list_id) is None:
        raise HTTPException(status_code=404, detail="list not found")
    if (
        payload.attachment_asset_id is not None
        and db.get(Asset, payload.attachment_asset_id) is None
    ):
        raise HTTPException(status_code=404, detail="attachment not found")

    run = Run(
        list_id=payload.list_id, text=payload.text, attachment_asset_id=payload.attachment_asset_id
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


@router.post("/{run_id}/dry-run", response_model=SendResultOut)
def dry_run(run_id: int, request: Request) -> SendResultOut:
    db = request.state.db
    run = db.get(Run, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="not found")

    recipients = load_run_recipients(db, run)
    if not recipients:
        raise HTTPException(status_code=400, detail="the list has no recipients")

    message = Message(text=run.text, attachment=resolve_attachment(db, run))
    preview = [message.render(r) for r in recipients[:3]]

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
    message = Message(text=run.text, attachment=resolve_attachment(db, run))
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

    already_sent = set(
        db.execute(
            select(RunResult.phone).where(
                RunResult.run_id == run_id, RunResult.batch == "real", RunResult.status == "sent"
            )
        ).scalars()
    )
    all_phones = (
        db.execute(select(ListRow.phone).where(ListRow.list_id == run.list_id)).scalars().all()
    )
    pending_count = len([p for p in all_phones if p not in already_sent])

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
        ResultRowOut(phone=r.phone, status=r.status, detail=r.detail, at=r.at.isoformat())
        for r in rows
    ]
