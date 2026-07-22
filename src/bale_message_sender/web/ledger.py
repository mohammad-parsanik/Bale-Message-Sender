"""DB-backed adapters so core.campaign.run_campaign works unchanged against SQLite.

core.campaign.Ledger is file-backed (a JSONL resume log). The web panel needs
the same resume/dedup behaviour but scoped to a run's DB rows instead, and its
own persisted log stream for "nothing gets lost" — hence these two adapters
rather than changes to core/.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from .models import RunEvent, RunResult


class DbLedger:
    """Same interface as core.campaign.Ledger (``__contains__``, ``record``),
    backed by the run_results table instead of a JSONL file.
    """

    def __init__(self, db: Session, run_id: int, batch: str, resume: bool = True) -> None:
        self._db = db
        self._run_id = run_id
        self._batch = batch
        self._done: set[str] = set()
        if resume:
            rows = db.execute(
                select(RunResult.phone).where(
                    RunResult.run_id == run_id,
                    RunResult.batch == batch,
                    RunResult.status == "sent",
                )
            ).scalars()
            self._done = set(rows)

    def __contains__(self, phone: str) -> bool:
        return phone in self._done

    def record(self, phone: str, status: str, detail: str = "") -> None:
        if status == "sent":
            self._done.add(phone)
        self._db.add(
            RunResult(
                run_id=self._run_id,
                batch=self._batch,
                phone=phone,
                status=status,
                detail=detail,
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
