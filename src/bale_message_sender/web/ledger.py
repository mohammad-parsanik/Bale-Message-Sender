"""DB-backed adapters so core.campaign.run_campaign works unchanged against SQLite.

core.campaign.Ledger is file-backed (a JSONL resume log). The web panel needs
the same resume/dedup behaviour but scoped to a run's DB rows instead, and its
own persisted log stream for "nothing gets lost" — hence these two adapters
rather than changes to core/.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from .models import RunEvent, RunResult


def parse_bale_error(detail: str) -> tuple[int | None, str | None]:
    """Pull the Bale API error code/description out of a BaleError message.

    core.client.BaleClient raises with messages like
    ``'400: {"error_data":[{"phone_number":"...","code":17,"description":"..."}]}'``
    for a rejected send — the only case retry-by-error cares about. Network
    errors and other BaleError variants don't carry a code; (None, None) is
    the correct answer for those, not a bug to work around.
    """
    try:
        _, _, json_part = detail.partition(": ")
        errors = json.loads(json_part).get("error_data") or []
        first = errors[0]
        return first.get("code"), first.get("description")
    except (ValueError, AttributeError, KeyError, IndexError, TypeError):
        return None, None


class DbLedger:
    """Same interface as core.campaign.Ledger (``__contains__``, ``record``),
    backed by the run_results table instead of a JSONL file.
    """

    def __init__(self, db: Session, run_id: int, batch: str, resume: bool = True) -> None:
        self._db = db
        self._run_id = run_id
        self._batch = batch
        self._done: Counter[str] = Counter()
        if resume:
            rows = db.execute(
                select(RunResult.phone).where(
                    RunResult.run_id == run_id,
                    RunResult.batch == batch,
                    RunResult.status == "sent",
                )
            ).scalars()
            self._done = Counter(rows)

    def sent_count(self, phone: str) -> int:
        return self._done[phone]

    def __contains__(self, phone: str) -> bool:
        return self._done[phone] > 0

    def record(self, phone: str, status: str, detail: str = "") -> None:
        if status == "sent":
            self._done[phone] += 1
        error_code, error_description = (
            parse_bale_error(detail) if status == "failed" else (None, None)
        )
        self._db.add(
            RunResult(
                run_id=self._run_id,
                batch=self._batch,
                phone=phone,
                status=status,
                detail=detail,
                error_code=error_code,
                error_description=error_description,
                at=datetime.now(UTC),
            )
        )
        self._db.commit()


class DbLogHandler(logging.Handler):
    """Mirrors core log records into run_events, so the live log view and the
    persisted record are the same data — a dropped SSE connection loses nothing.
    """

    def __init__(self, session_factory: sessionmaker[Session], run_id: int) -> None:
        super().__init__(level=logging.INFO)
        self._session_factory = session_factory
        self._run_id = run_id

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = self.format(record)
        except Exception:
            return
        db = self._session_factory()
        try:
            db.add(
                RunEvent(
                    run_id=self._run_id,
                    level=record.levelname,
                    message=message,
                    at=datetime.now(UTC),
                )
            )
            db.commit()
        except Exception:  # logging must never raise into the caller
            db.rollback()
        finally:
            db.close()


def capture_logs(session_factory: sessionmaker[Session], run_id: int) -> Callable[[], None]:
    """Attach a DbLogHandler to the core loggers for the duration of a run.

    Returns a detach callback; call it (e.g. in a ``finally``) when the run ends.
    """
    handler = DbLogHandler(session_factory, run_id)
    logger = logging.getLogger("bale_message_sender.core")
    logger.addHandler(handler)
    return lambda: logger.removeHandler(handler)
