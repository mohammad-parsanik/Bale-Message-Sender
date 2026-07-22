"""Auto-purge of uploaded PII (spreadsheets, attachments, bundles).

Lists, runs, results, events and reports are *derived* data (phone numbers
and template field values already copied into list_rows, results already
copied into run_results) and are kept indefinitely — see PLAN.md. Only the
raw uploaded files, which hold the same PII plus whatever else was in the
original spreadsheet, get a retention window. Purging is purely
time-based (asset age), not tied to whether a run using it has finished;
the default 30-day window is long enough that this doesn't collide with
normal campaign timelines.
"""

from __future__ import annotations

import logging
import shutil
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from .config import WebConfig
from .models import Asset

logger = logging.getLogger(__name__)

_DEFAULT_INTERVAL_SECONDS = 3600


def purge_expired_assets(db: Session, config: WebConfig) -> int:
    """Delete assets (and their files) older than the retention window.

    Returns the number purged. A disabled window (<= 0 days) is a no-op.
    """
    if config.asset_retention_days <= 0:
        return 0

    cutoff = datetime.now(UTC) - timedelta(days=config.asset_retention_days)
    expired = db.execute(select(Asset).where(Asset.created_at < cutoff)).scalars().all()

    for asset in expired:
        path = Path(asset.stored_path)
        try:
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            elif path.exists():
                path.unlink()
        except OSError:
            logger.warning("retention: could not remove %s for asset %d", path, asset.id)
        db.delete(asset)

    if expired:
        db.commit()
    return len(expired)


def start_retention_thread(
    session_factory: sessionmaker[Session],
    config: WebConfig,
    interval_seconds: int = _DEFAULT_INTERVAL_SECONDS,
) -> threading.Event:
    """Run purge_expired_assets once immediately, then every interval.

    Returns a stop Event; set it to end the loop (used by tests so the
    thread doesn't outlive the app instance it belongs to).
    """
    stop_event = threading.Event()

    def loop() -> None:
        while not stop_event.is_set():
            db = session_factory()
            try:
                count = purge_expired_assets(db, config)
                if count:
                    logger.info("retention: purged %d expired asset(s)", count)
            except Exception:
                logger.exception("retention: purge failed")
            finally:
                db.close()
            stop_event.wait(interval_seconds)

    threading.Thread(target=loop, daemon=True).start()
    return stop_event
