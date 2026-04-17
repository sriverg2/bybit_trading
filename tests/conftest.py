from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import EnvironmentSettings, RuntimeConfig, Settings
from app.db.base import Base
from app.db import models as _models  # noqa: F401
from app.db.session import build_engine, build_session_factory


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    db_path = tmp_path / "test.db"
    env = EnvironmentSettings(
        environment="test",
        database_url=f"sqlite+pysqlite:///{db_path}",
        redis_url="memory://runtime-state",
        config_path="config/config.example.yaml",
        api_host="127.0.0.1",
        api_port=8000,
        openai_api_key="test-openai-key",
        openrouter_api_key="test-openrouter-key",
    )
    runtime = RuntimeConfig()
    runtime.market_collector.enabled = False
    return Settings(env=env, runtime=runtime)


@pytest.fixture
def db_session(test_settings: Settings):
    engine = build_engine(test_settings.env.database_url)
    Base.metadata.create_all(engine)
    session_factory = build_session_factory(engine)
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()
