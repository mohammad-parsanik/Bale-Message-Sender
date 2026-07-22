"""Database models.

Phase 0 ships the tables auth and settings need (``users``, ``app_settings``,
``test_numbers``). Lists, runs, run_results, run_events and assets are added
in Phase 1-3 as those features are built; see PLAN.md for the full schema.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import DateTime, String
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
