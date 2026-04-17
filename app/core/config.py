"""Configuration loading from environment variables and YAML."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from datetime import time
from typing import Any

import yaml
from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.constants import ALLOWED_STRATEGIES, DEFAULT_SYMBOLS


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _resolve_repo_path(path_value: str) -> Path:
    candidate = Path(path_value)
    if candidate.is_absolute():
        return candidate
    return _repo_root() / candidate


class EnvironmentSettings(BaseSettings):
    """Environment-backed settings for secrets and deploy-time values."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: str = "development"
    database_url: str = "sqlite+pysqlite:///./bybit_trading.db"
    redis_url: str = "redis://localhost:6379/0"
    config_path: str = "config/config.yaml"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    openai_api_key: str | None = None
    openrouter_api_key: str | None = None
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None


class AppRuntimeConfig(BaseModel):
    """Static application settings."""

    name: str = "Bybit LLM Paper Trader"
    timezone: str = "UTC"


class TradingTimeframes(BaseModel):
    """Configured trading timeframes."""

    regime: str = "1h"
    decision: str = "15m"
    entry: str = "5m"

    def ordered_unique(self) -> list[str]:
        """Return the configured timeframes without duplicates, preserving order."""

        return list(dict.fromkeys((self.regime, self.decision, self.entry)))


class TradingConfig(BaseModel):
    """Trading universe and strategy configuration."""

    symbols: list[str] = Field(default_factory=lambda: list(DEFAULT_SYMBOLS))
    allowed_strategies: list[str] = Field(default_factory=lambda: list(ALLOWED_STRATEGIES))
    timeframes: TradingTimeframes = Field(default_factory=TradingTimeframes)


class MarketCollectorConfig(BaseModel):
    """Configuration for Bybit public market data ingestion."""

    enabled: bool = True
    testnet: bool = False
    websocket_url: str | None = None
    rest_url: str | None = None
    bootstrap_history: bool = True
    candle_history_limit: int = 200
    stale_after_seconds: int = 90
    ping_interval_seconds: int = 20
    ping_timeout_seconds: int = 10
    reconnect_base_seconds: float = 1.0
    reconnect_max_seconds: float = 30.0
    connect_timeout_seconds: float = 10.0
    read_timeout_seconds: float = 5.0
    request_timeout_seconds: float = 10.0

    @model_validator(mode="after")
    def validate_intervals(self) -> "MarketCollectorConfig":
        """Validate reconnect and heartbeat thresholds."""

        if self.ping_timeout_seconds >= self.stale_after_seconds:
            raise ValueError("ping_timeout_seconds must be lower than stale_after_seconds")
        if self.reconnect_base_seconds > self.reconnect_max_seconds:
            raise ValueError("reconnect_base_seconds must be <= reconnect_max_seconds")
        return self

    def resolved_websocket_url(self) -> str:
        """Return the effective Bybit public websocket URL."""

        if self.websocket_url:
            return self.websocket_url
        if self.testnet:
            return "wss://stream-testnet.bybit.com/v5/public/linear"
        return "wss://stream.bybit.com/v5/public/linear"

    def resolved_rest_url(self) -> str:
        """Return the effective Bybit REST market data URL."""

        if self.rest_url:
            return self.rest_url.rstrip("/")
        if self.testnet:
            return "https://api-testnet.bybit.com"
        return "https://api.bybit.com"


class RiskConfig(BaseModel):
    """Deterministic risk limits."""

    max_open_positions: int = 3
    max_positions_per_symbol: int = 1
    max_leverage: int = 3
    max_risk_per_trade_pct: float = 0.25
    max_daily_loss_pct: float = 1.5
    min_risk_reward: float = 1.8
    min_confidence: float = 0.55
    min_stop_distance_pct: float = 0.001
    max_stop_distance_pct: float = 0.03
    cooldown_after_loss_minutes: int = 60


class ProviderBudgetConfig(BaseModel):
    """Provider-specific budget controls."""

    daily_budget_usd: float = 10.0
    monthly_budget_usd: float = 200.0


class ModelPricingConfig(BaseModel):
    """Optional per-model pricing used when providers do not return cost."""

    prompt_cost_per_million_usd: float = Field(ge=0.0)
    completion_cost_per_million_usd: float = Field(ge=0.0)


class CostConfig(BaseModel):
    """LLM cost and token controls."""

    max_cost_per_decision_usd: float = 0.50
    max_input_tokens_per_request: int = 3500
    max_output_tokens_per_request: int = 500
    daily_warning_ratio: float = 0.8
    monthly_warning_ratio: float = 0.8
    openrouter_credits_polling_enabled: bool = True
    openrouter_low_credits_threshold_usd: float = Field(default=5.0, ge=0.0)
    fallback_provider: str = "openrouter"
    fallback_model: str = "openai/gpt-4.1-mini"
    model_pricing: dict[str, dict[str, ModelPricingConfig]] = Field(default_factory=dict)
    provider_budgets: dict[str, ProviderBudgetConfig] = Field(
        default_factory=lambda: {
            "openai": ProviderBudgetConfig(daily_budget_usd=15.0, monthly_budget_usd=250.0),
            "openrouter": ProviderBudgetConfig(daily_budget_usd=10.0, monthly_budget_usd=150.0),
        }
    )


class HTTPProviderConfig(BaseModel):
    """Shared transport settings for HTTP-backed LLM providers."""

    api_base_url: str
    timeout_seconds: float = Field(default=30.0, gt=0.0)
    max_retries: int = Field(default=2, ge=0, le=5)
    retry_backoff_seconds: float = Field(default=0.5, gt=0.0)


class OpenRouterProviderConfig(HTTPProviderConfig):
    """OpenRouter-specific transport settings."""

    app_name: str = "Bybit LLM Paper Trader"
    site_url: str | None = None


class LLMConfig(BaseModel):
    """Prompt paths and provider selection."""

    primary_provider: str = "openai"
    primary_model: str = "gpt-4.1-mini"
    regime_system_prompt_path: str = "llm/regime_system_prompt.txt"
    regime_user_prompt_path: str = "llm/regime_user_prompt_template.txt"
    decision_system_prompt_path: str = "llm/decision_system_prompt.txt"
    decision_user_prompt_path: str = "llm/decision_user_prompt_template.txt"
    openai: HTTPProviderConfig = Field(
        default_factory=lambda: HTTPProviderConfig(api_base_url="https://api.openai.com/v1")
    )
    openrouter: OpenRouterProviderConfig = Field(
        default_factory=lambda: OpenRouterProviderConfig(api_base_url="https://openrouter.ai/api/v1")
    )


class NotificationConfig(BaseModel):
    """Notification switches."""

    send_budget_alerts: bool = True
    send_trade_updates: bool = True
    send_daily_summaries: bool = True
    send_system_alerts: bool = True


class TelegramTransportConfig(BaseModel):
    """Telegram Bot API transport configuration."""

    api_base_url: str = "https://api.telegram.org"
    timeout_seconds: float = Field(default=10.0, gt=0.0)
    max_retries: int = Field(default=2, ge=0, le=5)
    retry_backoff_seconds: float = Field(default=0.5, gt=0.0)
    max_message_length: int = Field(default=4000, ge=256, le=4096)


class SupervisorConfig(BaseModel):
    """Runtime supervisor behavior."""

    reject_signals_when_paused: bool = True


class SchedulingConfig(BaseModel):
    """Centralized cadence configuration for recurring runtime flows."""

    enabled: bool = True
    loop_interval_seconds: float = Field(default=5.0, gt=0.0)
    market_snapshot_interval_seconds: int = Field(default=30, gt=0)
    decision_boundary_grace_seconds: int = Field(default=90, ge=0)
    cost_monitor_interval_seconds: int = Field(default=300, gt=0)
    daily_summary_enabled: bool = True
    daily_summary_time_utc: str = "00:05"
    paper_starting_equity_usd: float = Field(default=10_000.0, gt=0.0)

    @property
    def daily_summary_time(self) -> time:
        """Return the configured daily-summary wall clock in UTC."""

        hour, minute = self.daily_summary_time_utc.split(":")
        return time(hour=int(hour), minute=int(minute))

    @model_validator(mode="after")
    def validate_daily_summary_time(self) -> "SchedulingConfig":
        """Ensure the daily summary time uses HH:MM 24-hour formatting."""

        try:
            self.daily_summary_time
        except ValueError as exc:  # pragma: no cover - exercised by pydantic validation
            raise ValueError("daily_summary_time_utc must use HH:MM 24-hour format") from exc
        return self


class RuntimeStateConfig(BaseModel):
    """Redis-backed runtime state configuration."""

    key_prefix: str = "bybit:runtime"
    freshness_marker_ttl_seconds: int = Field(default=180, gt=0)
    symbol_marker_ttl_seconds: int = Field(default=300, gt=0)
    decision_lock_ttl_seconds: int = Field(default=30, gt=0)
    task_marker_ttl_seconds: int = Field(default=172800, gt=0)


class RuntimeConfig(BaseModel):
    """YAML-backed runtime configuration."""

    app: AppRuntimeConfig = Field(default_factory=AppRuntimeConfig)
    trading: TradingConfig = Field(default_factory=TradingConfig)
    market_collector: MarketCollectorConfig = Field(default_factory=MarketCollectorConfig)
    risk: RiskConfig = Field(default_factory=RiskConfig)
    cost: CostConfig = Field(default_factory=CostConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    notifications: NotificationConfig = Field(default_factory=NotificationConfig)
    telegram: TelegramTransportConfig = Field(default_factory=TelegramTransportConfig)
    supervisor: SupervisorConfig = Field(default_factory=SupervisorConfig)
    scheduling: SchedulingConfig = Field(default_factory=SchedulingConfig)
    runtime_state: RuntimeStateConfig = Field(default_factory=RuntimeStateConfig)

    @model_validator(mode="after")
    def validate_runtime_state(self) -> "RuntimeConfig":
        """Keep Redis freshness markers alive long enough to detect staleness."""

        if self.runtime_state.freshness_marker_ttl_seconds <= self.market_collector.stale_after_seconds:
            raise ValueError("runtime_state.freshness_marker_ttl_seconds must exceed market_collector.stale_after_seconds")
        return self

    @classmethod
    def from_yaml(cls, config_path: str) -> "RuntimeConfig":
        resolved_path = _resolve_repo_path(config_path)
        if not resolved_path.exists():
            return cls()
        raw_data = yaml.safe_load(resolved_path.read_text(encoding="utf-8")) or {}
        return cls.model_validate(raw_data)


class Settings(BaseModel):
    """Combined environment and runtime settings."""

    env: EnvironmentSettings
    runtime: RuntimeConfig

    def prompt_path(self, path_value: str) -> Path:
        """Return an absolute path for a prompt file."""

        return _resolve_repo_path(path_value)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""

    env = EnvironmentSettings()
    runtime = RuntimeConfig.from_yaml(env.config_path)
    return Settings(env=env, runtime=runtime)
