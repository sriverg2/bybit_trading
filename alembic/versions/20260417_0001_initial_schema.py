"""Initial schema for the paper trading MVP."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20260417_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "decision_records",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("decision_id", sa.String(length=36), nullable=False),
        sa.Column("request_id", sa.String(length=36), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("regime", sa.String(length=32), nullable=False),
        sa.Column("strategy", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("entry_price_low", sa.Float(), nullable=False),
        sa.Column("entry_price_high", sa.Float(), nullable=False),
        sa.Column("stop_loss", sa.Float(), nullable=False),
        sa.Column("take_profit", sa.Float(), nullable=False),
        sa.Column("requested_leverage", sa.Integer(), nullable=False),
        sa.Column("approved_leverage", sa.Integer(), nullable=True),
        sa.Column("risk_status", sa.String(length=16), nullable=False),
        sa.Column("rejection_reasons", sa.JSON(), nullable=False),
        sa.Column("reason_summary", sa.Text(), nullable=False),
        sa.Column("prompt_version", sa.String(length=128), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("model_name", sa.String(length=64), nullable=False),
        sa.Column("raw_response", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("decision_id"),
        sa.UniqueConstraint("request_id"),
    )
    op.create_index("ix_decision_records_decision_id", "decision_records", ["decision_id"])
    op.create_index("ix_decision_records_request_id", "decision_records", ["request_id"])
    op.create_index("ix_decision_records_symbol", "decision_records", ["symbol"])
    op.create_index("ix_decision_records_risk_status", "decision_records", ["risk_status"])
    op.create_index("ix_decision_records_symbol_created", "decision_records", ["symbol", "created_at"])
    op.create_index("ix_decision_records_risk_status_created", "decision_records", ["risk_status", "created_at"])

    op.create_table(
        "llm_request_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("request_id", sa.String(length=36), nullable=False),
        sa.Column("decision_id", sa.String(length=36), nullable=True),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("model_name", sa.String(length=64), nullable=False),
        sa.Column("request_purpose", sa.String(length=64), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), nullable=False),
        sa.Column("total_cost_usd", sa.Float(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("max_input_tokens", sa.Integer(), nullable=False),
        sa.Column("max_output_tokens", sa.Integer(), nullable=False),
        sa.Column("success", sa.Boolean(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("raw_response", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("request_id"),
    )
    op.create_index("ix_llm_request_logs_request_id", "llm_request_logs", ["request_id"])
    op.create_index("ix_llm_request_logs_decision_id", "llm_request_logs", ["decision_id"])
    op.create_index("ix_llm_request_logs_provider", "llm_request_logs", ["provider"])
    op.create_index(
        "ix_llm_request_logs_provider_model_created",
        "llm_request_logs",
        ["provider", "model_name", "created_at"],
    )
    op.create_index("ix_llm_request_logs_decision_created", "llm_request_logs", ["decision_id", "created_at"])

    op.create_table(
        "paper_positions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("position_id", sa.String(length=36), nullable=False),
        sa.Column("decision_id", sa.String(length=36), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("entry_price", sa.Float(), nullable=False),
        sa.Column("stop_loss", sa.Float(), nullable=False),
        sa.Column("take_profit", sa.Float(), nullable=False),
        sa.Column("leverage", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Float(), nullable=False),
        sa.Column("notional", sa.Float(), nullable=False),
        sa.Column("realized_pnl", sa.Float(), nullable=False),
        sa.Column("exit_price", sa.Float(), nullable=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("position_id"),
    )
    op.create_index("ix_paper_positions_position_id", "paper_positions", ["position_id"])
    op.create_index("ix_paper_positions_decision_id", "paper_positions", ["decision_id"])
    op.create_index("ix_paper_positions_symbol", "paper_positions", ["symbol"])
    op.create_index("ix_paper_positions_status", "paper_positions", ["status"])
    op.create_index("ix_paper_positions_symbol_status", "paper_positions", ["symbol", "status"])
    op.create_index("ix_paper_positions_status_created", "paper_positions", ["status", "created_at"])

    op.create_table(
        "paper_trade_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("position_id", sa.String(length=36), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("event_payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_paper_trade_events_position_id", "paper_trade_events", ["position_id"])
    op.create_index("ix_paper_trade_events_position_created", "paper_trade_events", ["position_id", "created_at"])

    op.create_table(
        "runtime_controls",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("control_key", sa.String(length=32), nullable=False),
        sa.Column("decisioning_paused", sa.Boolean(), nullable=False),
        sa.Column("emergency_stop", sa.Boolean(), nullable=False),
        sa.Column("notifications_paused", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("control_key"),
    )


def downgrade() -> None:
    op.drop_table("runtime_controls")
    op.drop_index("ix_paper_trade_events_position_created", table_name="paper_trade_events")
    op.drop_index("ix_paper_trade_events_position_id", table_name="paper_trade_events")
    op.drop_table("paper_trade_events")
    op.drop_index("ix_paper_positions_status_created", table_name="paper_positions")
    op.drop_index("ix_paper_positions_symbol_status", table_name="paper_positions")
    op.drop_index("ix_paper_positions_status", table_name="paper_positions")
    op.drop_index("ix_paper_positions_symbol", table_name="paper_positions")
    op.drop_index("ix_paper_positions_decision_id", table_name="paper_positions")
    op.drop_index("ix_paper_positions_position_id", table_name="paper_positions")
    op.drop_table("paper_positions")
    op.drop_index("ix_llm_request_logs_decision_created", table_name="llm_request_logs")
    op.drop_index("ix_llm_request_logs_provider_model_created", table_name="llm_request_logs")
    op.drop_index("ix_llm_request_logs_provider", table_name="llm_request_logs")
    op.drop_index("ix_llm_request_logs_decision_id", table_name="llm_request_logs")
    op.drop_index("ix_llm_request_logs_request_id", table_name="llm_request_logs")
    op.drop_table("llm_request_logs")
    op.drop_index("ix_decision_records_risk_status_created", table_name="decision_records")
    op.drop_index("ix_decision_records_symbol_created", table_name="decision_records")
    op.drop_index("ix_decision_records_risk_status", table_name="decision_records")
    op.drop_index("ix_decision_records_symbol", table_name="decision_records")
    op.drop_index("ix_decision_records_request_id", table_name="decision_records")
    op.drop_index("ix_decision_records_decision_id", table_name="decision_records")
    op.drop_table("decision_records")
