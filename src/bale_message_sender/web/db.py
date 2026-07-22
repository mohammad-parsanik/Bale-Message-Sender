"""SQLAlchemy engine/session setup.

Schema is created with ``Base.metadata.create_all`` rather than a migration
tool: the project is greenfield and the schema is still moving across build
phases (see PLAN.md). Introduce Alembic once there is real deployed data to
migrate rather than a table to recreate.
"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import WebConfig


class Base(DeclarativeBase):
    pass


def make_engine(config: WebConfig):
    config.database_path.parent.mkdir(parents=True, exist_ok=True)
    return create_engine(
        f"sqlite:///{config.database_path}",
        connect_args={"check_same_thread": False},
    )


def init_db(config: WebConfig) -> sessionmaker[Session]:
    from . import models  # noqa: F401  (registers tables on Base.metadata)

    engine = make_engine(config)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def session_scope(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
