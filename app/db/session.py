"""Database engine and session helpers."""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


def build_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy engine with safe defaults."""

    connect_args: dict[str, object] = {}
    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    return create_engine(database_url, future=True, pool_pre_ping=True, connect_args=connect_args)


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a session factory for the provided engine."""

    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


_engine = build_engine(get_settings().env.database_url)
SessionLocal = build_session_factory(_engine)


def get_engine() -> Engine:
    """Return the application engine."""

    return _engine


def get_db_session() -> Generator[Session, None, None]:
    """Yield a session for FastAPI dependencies."""

    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()

