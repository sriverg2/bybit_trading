"""FastAPI application factory."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes.health import router as health_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.session import build_engine, build_session_factory
from app.providers import build_llm_provider
from app.services.cost_monitor import CostMonitorService
from app.services.decision_engine import DecisionEngineService
from app.services.feature_engine import FeatureEngineService
from app.services.market_collector import MarketCollectorService
from app.services.paper_executor import PaperExecutorService
from app.services.risk_guard import RiskGuardService
from app.services.supervisor import SupervisorService
from app.services.telegram_notifier import NullMessageSink, TelegramNotifierService
from app.services.telegram_transport import TelegramMessageSink

LOGGER = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""

    configure_logging()
    app_settings = settings or get_settings()
    engine = build_engine(app_settings.env.database_url)
    session_factory = build_session_factory(engine)
    market_timeframes = app_settings.runtime.trading.timeframes.ordered_unique()
    cost_monitor = CostMonitorService(app_settings.runtime.cost)
    llm_provider = build_llm_provider(app_settings)
    telegram_sink = NullMessageSink()
    if app_settings.env.telegram_bot_token and app_settings.env.telegram_chat_id:
        telegram_sink = TelegramMessageSink(
            bot_token=app_settings.env.telegram_bot_token,
            chat_id=app_settings.env.telegram_chat_id,
            config=app_settings.runtime.telegram,
        )
    else:
        LOGGER.info("Telegram transport not configured; notifications will be skipped", extra={"transport": "telegram"})
    services = {
        "market_collector": MarketCollectorService(
            symbols=app_settings.runtime.trading.symbols,
            timeframes=market_timeframes,
            config=app_settings.runtime.market_collector,
        ),
        "feature_engine": FeatureEngineService(),
        "cost_monitor": cost_monitor,
        "supervisor": SupervisorService(),
        "risk_guard": RiskGuardService(app_settings.runtime.risk, app_settings.runtime.trading.symbols),
        "paper_executor": PaperExecutorService(app_settings.runtime.risk),
        "decision_engine": DecisionEngineService(app_settings, llm_provider, cost_monitor=cost_monitor),
        "telegram_notifier": TelegramNotifierService(
            sink=telegram_sink,
            trade_updates_enabled=app_settings.runtime.notifications.send_trade_updates,
            budget_alerts_enabled=app_settings.runtime.notifications.send_budget_alerts,
            daily_summaries_enabled=app_settings.runtime.notifications.send_daily_summaries,
            system_alerts_enabled=app_settings.runtime.notifications.send_system_alerts,
        ),
    }

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await services["market_collector"].start()
        try:
            yield
        finally:
            await services["market_collector"].stop()
            await services["telegram_notifier"].aclose()
            if hasattr(llm_provider, "aclose"):
                await llm_provider.aclose()
            LOGGER.info("Market collector stopped")
            engine.dispose()

    app = FastAPI(title=app_settings.runtime.app.name, lifespan=lifespan)
    app.state.settings = app_settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.services = services
    app.include_router(health_router)

    @app.get("/", tags=["system"])
    def root() -> dict[str, str]:
        return {"name": app_settings.runtime.app.name, "environment": app_settings.env.environment}

    return app
