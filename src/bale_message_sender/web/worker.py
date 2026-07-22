"""Background execution of the real send, with a one-active-run lock.

Dry runs and test sends are small/fast enough to run synchronously in the
request handler (see routes/runs.py). The real batch can be thousands of
recipients, so it runs in a background thread instead; the request that
starts it returns immediately and the client polls/streams progress.
"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime

from sqlalchemy.orm import Session, sessionmaker

from ..core.campaign import run_campaign
from ..core.client import BaleClient
from .bale_settings import load_core_settings
from .config import WebConfig
from .ledger import DbLedger, capture_logs
from .message_builder import build_message, load_run_recipients
from .models import Run

logger = logging.getLogger(__name__)


class RunAlreadyActive(RuntimeError):
    pass


class RunManager:
    """One real send at a time, in-process — the bot's own contact-rate limit
    (Bale error code 21) makes two concurrent real batches actively harmful.
    """

    def __init__(self, session_factory: sessionmaker[Session], web_config: WebConfig) -> None:
        self._session_factory = session_factory
        self._web_config = web_config
        self._lock = threading.Lock()
        self._active_run_id: int | None = None

    @property
    def active_run_id(self) -> int | None:
        return self._active_run_id

    def start_execute(self, run_id: int) -> None:
        with self._lock:
            if self._active_run_id is not None:
                raise RunAlreadyActive(f"run {self._active_run_id} is already in progress")
            self._active_run_id = run_id
        thread = threading.Thread(target=self._execute, args=(run_id,), daemon=True)
        thread.start()

    def _execute(self, run_id: int) -> None:
        db = self._session_factory()
        detach_logging = capture_logs(self._session_factory, run_id)
        try:
            run = db.get(Run, run_id)
            if run is None:
                return
            run.status = "running"
            run.started_at = datetime.now(UTC)
            db.commit()

            settings = load_core_settings(db, self._web_config)
            client = BaleClient(settings)
            recipients = load_run_recipients(db, run)
            message = build_message(db, run)
            ledger = DbLedger(db, run_id, batch="real", resume=True)

            result = run_campaign(client, recipients, message, ledger, dry_run=False)

            run.status = "done"
            run.finished_at = datetime.now(UTC)
            run.sent_count = result.sent
            run.failed_count = result.failed
            run.skipped_count = result.skipped
            db.commit()
        except Exception:
            logger.exception("run %d failed", run_id)
            db.rollback()
            run = db.get(Run, run_id)
            if run is not None:
                run.status = "failed"
                run.finished_at = datetime.now(UTC)
                db.commit()
        finally:
            detach_logging()
            db.close()
            with self._lock:
                if self._active_run_id == run_id:
                    self._active_run_id = None
