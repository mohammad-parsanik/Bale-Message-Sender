"""Database models.

Phase 0 shipped ``users``, ``app_settings``, ``test_numbers``. Phase 1 added
the standard-mode campaign flow: uploaded spreadsheets/attachments
(``assets``), merged recipient lists (``lists``/``list_rows``), and sends
(``runs``/``run_results``/``run_events``). Phase 2 adds specialized mode:
``assets`` gains a ``"bundle"`` kind (an extracted zip/rar of per-recipient
files), ``lists`` records which of its columns hold per-recipient filenames,
and ``runs`` records which column + bundle a specialized send uses. See
PLAN.md for the full schema.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


class User(Base):
    """The single shared panel login. One row, in practice."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(100), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class AppSetting(Base):
    """Key/value store for Bale API settings (bot id, key, rate limits...).

    A single-row-per-key table rather than one fixed-column row so new
    settings don't need a migration to add.
    """

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(String)
    #: True for values encrypted at rest (the API key). See web.security.
    encrypted: Mapped[bool] = mapped_column(default=False)


class TestNumber(Base):
    """Panel-managed replacement for the .env BALE_TEST_NUMBERS list."""

    __tablename__ = "test_numbers"

    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Asset(Base):
    """An uploaded file: a recipient spreadsheet or a shared attachment."""

    __tablename__ = "assets"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))  # "excel" | "attachment" | "bundle"
    original_name: Mapped[str] = mapped_column(String(255))
    stored_path: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class RecipientList(Base):
    """A merged, deduplicated set of recipients built from one or more uploads."""

    __tablename__ = "lists"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    mode: Mapped[str] = mapped_column(String(20), default="standard")  # "standard" | "specialized"
    row_count: Mapped[int] = mapped_column(default=0)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    #: Column names holding a per-recipient filename (specialized mode only).
    #: A run picks one of these and matches it to an uploaded bundle.
    attachment_columns: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ListRow(Base):
    """One recipient within a RecipientList."""

    __tablename__ = "list_rows"

    id: Mapped[int] = mapped_column(primary_key=True)
    list_id: Mapped[int] = mapped_column(ForeignKey("lists.id"))
    phone: Mapped[str] = mapped_column(String(20))
    #: Template field values, e.g. {"link": "https://..."} for $link substitution.
    fields: Mapped[dict] = mapped_column(JSON, default=dict)


class Run(Base):
    """One composed message, and its dry-run/test/execute lifecycle."""

    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    list_id: Mapped[int] = mapped_column(ForeignKey("lists.id"))
    text: Mapped[str] = mapped_column(String)
    #: Standard mode: one shared file for every recipient.
    attachment_asset_id: Mapped[int | None] = mapped_column(ForeignKey("assets.id"), nullable=True)
    #: Specialized mode (mutually exclusive with attachment_asset_id): the
    #: list column holding each recipient's filename, resolved against
    #: bundle_asset_id (an Asset of kind "bundle").
    attachment_column: Mapped[str | None] = mapped_column(String(200), nullable=True)
    bundle_asset_id: Mapped[int | None] = mapped_column(ForeignKey("assets.id"), nullable=True)
    #: Set when this run is a retry: only recipients whose delivery in
    #: parent_run_id failed with one of retry_error_codes are sent to.
    parent_run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id"), nullable=True)
    retry_error_codes: Mapped[list | None] = mapped_column(JSON, nullable=True)
    #: draft -> dry_run_done -> test_done -> running -> done | failed
    status: Mapped[str] = mapped_column(String(20), default="draft")
    sent_count: Mapped[int] = mapped_column(default=0)
    failed_count: Mapped[int] = mapped_column(default=0)
    skipped_count: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RunResult(Base):
    """The resume ledger: one row per (run, batch, phone) delivery attempt."""

    __tablename__ = "run_results"
    __table_args__ = (UniqueConstraint("run_id", "batch", "phone", "at", name="uq_run_result"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"))
    #: "dry" | "test" | "real" — keeps dry-run/test-number/real-batch attempts apart.
    batch: Mapped[str] = mapped_column(String(10))
    phone: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(10))  # "sent" | "failed" | "skipped"
    detail: Mapped[str] = mapped_column(String, default="")
    #: Parsed from `detail` for failed sends — see web.ledger.parse_bale_error.
    #: Powers the retry-by-error-type report; None for non-Bale-API failures.
    error_code: Mapped[int | None] = mapped_column(nullable=True)
    error_description: Mapped[str | None] = mapped_column(String, nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class RunEvent(Base):
    """Persisted log line for a run, so nothing shown live is ever lost."""

    __tablename__ = "run_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"))
    level: Mapped[str] = mapped_column(String(10))
    message: Mapped[str] = mapped_column(String)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
