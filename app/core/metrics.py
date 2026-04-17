"""Prometheus metrics for core system flows."""

from __future__ import annotations

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

DECISION_LATENCY_SECONDS = Histogram(
    "decision_latency_seconds",
    "Time spent generating and validating a trade decision.",
)
DECISION_PARSE_FAILURES_TOTAL = Counter(
    "decision_parse_failures_total",
    "Number of LLM responses that failed strict schema validation.",
)
SIGNALS_TOTAL = Counter(
    "signals_total",
    "Accepted and rejected trading signals.",
    labelnames=("outcome", "symbol", "action"),
)
OPEN_POSITIONS_GAUGE = Gauge(
    "open_positions",
    "Current number of open paper positions.",
)
LLM_INPUT_TOKENS_TOTAL = Counter(
    "llm_input_tokens_total",
    "Input tokens consumed by provider and model.",
    labelnames=("provider", "model"),
)
LLM_OUTPUT_TOKENS_TOTAL = Counter(
    "llm_output_tokens_total",
    "Output tokens consumed by provider and model.",
    labelnames=("provider", "model"),
)
LLM_COST_USD_TOTAL = Counter(
    "llm_cost_usd_total",
    "Tracked LLM cost in USD.",
    labelnames=("provider", "model"),
)
NOTIFICATION_DELIVERIES_TOTAL = Counter(
    "notification_deliveries_total",
    "Final notification delivery outcomes.",
    labelnames=("transport", "event_type", "outcome"),
)
NOTIFICATION_DELIVERY_RETRIES_TOTAL = Counter(
    "notification_delivery_retries_total",
    "Retry attempts for notification delivery.",
    labelnames=("transport", "event_type"),
)
NOTIFICATION_DELIVERY_LATENCY_SECONDS = Histogram(
    "notification_delivery_latency_seconds",
    "Time spent delivering notifications.",
    labelnames=("transport", "event_type"),
)


def render_metrics() -> tuple[bytes, str]:
    """Return metrics payload and content type."""

    return generate_latest(), CONTENT_TYPE_LATEST
