"""FastAPI application factory."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes.health import router as health_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.session import build_engine, build_session_factory
from app.providers import OpenRouterProvider, build_llm_provider
from app.services.cost_monitor import CostMonitorService
from app.services.decision_engine import DecisionEngineService
from app.services.decision_lifecycle import DecisionLifecycleService
from app.services.feature_engine import FeatureEngineService
from app.services.market_collector import MarketCollectorService
from app.services.orchestrator import RuntimeOrchestratorService
from app.services.paper_executor import PaperExecutorService
from app.services.risk_guard import RiskGuardService
from app.services.runtime_state import RuntimeStateError, build_runtime_state_store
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
    runtime_state = build_runtime_state_store(app_settings.env.redis_url, app_settings.runtime.runtime_state)
    llm_provider = build_llm_provider(app_settings)
    openrouter_credits_client: OpenRouterProvider | None = None
    if isinstance(llm_provider, OpenRouterProvider):
        openrouter_credits_client = llm_provider
    elif app_settings.env.openrouter_api_key:
        openrouter_credits_client = OpenRouterProvider(
            api_key=app_settings.env.openrouter_api_key,
            config=app_settings.runtime.llm.openrouter,
            pricing_by_model=app_settings.runtime.cost.model_pricing.get("openrouter", {}),
        )
    cost_monitor = CostMonitorService(
        app_settings.runtime.cost,
        openrouter_credits_client=openrouter_credits_client,
    )
    telegram_sink = NullMessageSink()
    if app_settings.env.telegram_bot_token and app_settings.env.telegram_chat_id:
        telegram_sink = TelegramMessageSink(
            bot_token=app_settings.env.telegram_bot_token,
            chat_id=app_settings.env.telegram_chat_id,
            config=app_settings.runtime.telegram,
        )
    else:
        LOGGER.info("Telegram transport not configured; notifications will be skipped", extra={"transport": "telegram"})
    supervisor = SupervisorService(runtime_state=runtime_state, config=app_settings.runtime.supervisor)
    market_collector = MarketCollectorService(
        symbols=app_settings.runtime.trading.symbols,
        timeframes=market_timeframes,
        config=app_settings.runtime.market_collector,
        runtime_state=runtime_state,
    )
    feature_engine = FeatureEngineService()
    risk_guard = RiskGuardService(app_settings.runtime.risk, app_settings.runtime.trading.symbols)
    paper_executor = PaperExecutorService(app_settings.runtime.risk)
    decision_engine = DecisionEngineService(app_settings, llm_provider, cost_monitor=cost_monitor)
    telegram_notifier = TelegramNotifierService(
        sink=telegram_sink,
        trade_updates_enabled=app_settings.runtime.notifications.send_trade_updates,
        budget_alerts_enabled=app_settings.runtime.notifications.send_budget_alerts,
        daily_summaries_enabled=app_settings.runtime.notifications.send_daily_summaries,
        system_alerts_enabled=app_settings.runtime.notifications.send_system_alerts,
    )
    decision_lifecycle = DecisionLifecycleService(
        decision_engine=decision_engine,
        risk_guard=risk_guard,
        paper_executor=paper_executor,
        supervisor=supervisor,
        notifier=telegram_notifier,
    )
    orchestrator = RuntimeOrchestratorService(
        settings=app_settings,
        session_factory=session_factory,
        runtime_state=runtime_state,
        market_collector=market_collector,
        feature_engine=feature_engine,
        decision_lifecycle=decision_lifecycle,
        cost_monitor=cost_monitor,
        supervisor=supervisor,
        notifier=telegram_notifier,
    )
    services = {
        "market_collector": market_collector,
        "feature_engine": feature_engine,
        "cost_monitor": cost_monitor,
        "supervisor": supervisor,
        "risk_guard": risk_guard,
        "paper_executor": paper_executor,
        "decision_engine": decision_engine,
        "decision_lifecycle": decision_lifecycle,
        "telegram_notifier": telegram_notifier,
        "orchestrator": orchestrator,
        "runtime_state": runtime_state,
    }
    managed_runtime_services = (
        "feature_engine",
        "decision_engine",
        "decision_lifecycle",
        "risk_guard",
        "paper_executor",
        "telegram_notifier",
        "supervisor",
        "cost_monitor",
        "orchestrator",
    )

    def publish_service_state(service_name: str, status: str) -> None:
        try:
            runtime_state.set_service_state(service_name, status=status)
        except RuntimeStateError as exc:
            LOGGER.warning("Could not publish runtime state for %s=%s: %s", service_name, status, exc)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        with session_factory() as session:
            try:
                supervisor.initialize(session)
            except RuntimeStateError as exc:
                LOGGER.warning("Supervisor runtime state initialization failed: %s", exc)
        for service_name in managed_runtime_services:
            publish_service_state(service_name, "running")
        await services["market_collector"].start()
        await services["orchestrator"].start()
        try:
            yield
        finally:
            for service_name in managed_runtime_services:
                publish_service_state(service_name, "stopping")
            await services["orchestrator"].stop()
            await services["market_collector"].stop()
            await services["telegram_notifier"].aclose()
            if hasattr(llm_provider, "aclose"):
                await llm_provider.aclose()
            if openrouter_credits_client is not None and openrouter_credits_client is not llm_provider:
                await openrouter_credits_client.aclose()
            for service_name in managed_runtime_services:
                publish_service_state(service_name, "stopped")
            runtime_state.close()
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
