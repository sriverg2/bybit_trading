"""Harden cost accounting with rollups and provider credit snapshots."""

from __future__ import annotations

from collections.abc import Mapping

from alembic import op
import sqlalchemy as sa

revision = "20260417_0002"
down_revision = "20260417_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("llm_request_logs") as batch_op:
        batch_op.add_column(
            sa.Column(
                "prompt_tokens_source",
                sa.String(length=16),
                nullable=False,
                server_default="unavailable",
            )
        )
        batch_op.add_column(
            sa.Column(
                "completion_tokens_source",
                sa.String(length=16),
                nullable=False,
                server_default="unavailable",
            )
        )
        batch_op.add_column(
            sa.Column(
                "total_cost_source",
                sa.String(length=16),
                nullable=False,
                server_default="unavailable",
            )
        )
        batch_op.create_index(
            "ix_llm_request_logs_provider_model_purpose_created",
            ["provider", "model_name", "request_purpose", "created_at"],
        )

    _backfill_request_log_sources()

    with op.batch_alter_table("llm_request_logs") as batch_op:
        batch_op.alter_column("prompt_tokens_source", server_default=None)
        batch_op.alter_column("completion_tokens_source", server_default=None)
        batch_op.alter_column("total_cost_source", server_default=None)

    op.create_table(
        "llm_usage_aggregates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("period_kind", sa.String(length=16), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("model_name", sa.String(length=64), nullable=False),
        sa.Column("request_purpose", sa.String(length=64), nullable=False),
        sa.Column("request_count", sa.Integer(), nullable=False),
        sa.Column("success_count", sa.Integer(), nullable=False),
        sa.Column("failure_count", sa.Integer(), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), nullable=False),
        sa.Column("total_cost_usd", sa.Float(), nullable=False),
        sa.Column("provider_cost_usd", sa.Float(), nullable=False),
        sa.Column("estimated_cost_usd", sa.Float(), nullable=False),
        sa.Column("provider_cost_request_count", sa.Integer(), nullable=False),
        sa.Column("estimated_cost_request_count", sa.Integer(), nullable=False),
        sa.Column("unavailable_cost_request_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "period_kind",
            "window_start",
            "provider",
            "model_name",
            "request_purpose",
        ),
    )
    op.create_index(
        "ix_llm_usage_aggregates_period_window_provider",
        "llm_usage_aggregates",
        ["period_kind", "window_start", "provider"],
    )
    op.create_index(
        "ix_llm_usage_aggregates_period_window_provider_model",
        "llm_usage_aggregates",
        ["period_kind", "window_start", "provider", "model_name"],
    )

    op.create_table(
        "provider_credit_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("total_credits_usd", sa.Float(), nullable=True),
        sa.Column("total_usage_usd", sa.Float(), nullable=True),
        sa.Column("remaining_credits_usd", sa.Float(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("success", sa.Boolean(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("raw_payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_provider_credit_snapshots_provider",
        "provider_credit_snapshots",
        ["provider"],
    )
    op.create_index(
        "ix_provider_credit_snapshots_provider_created",
        "provider_credit_snapshots",
        ["provider", "created_at"],
    )
    op.create_index(
        "ix_provider_credit_snapshots_provider_success_created",
        "provider_credit_snapshots",
        ["provider", "success", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_provider_credit_snapshots_provider_success_created", table_name="provider_credit_snapshots")
    op.drop_index("ix_provider_credit_snapshots_provider_created", table_name="provider_credit_snapshots")
    op.drop_index("ix_provider_credit_snapshots_provider", table_name="provider_credit_snapshots")
    op.drop_table("provider_credit_snapshots")
    op.drop_index("ix_llm_usage_aggregates_period_window_provider_model", table_name="llm_usage_aggregates")
    op.drop_index("ix_llm_usage_aggregates_period_window_provider", table_name="llm_usage_aggregates")
    op.drop_table("llm_usage_aggregates")

    with op.batch_alter_table("llm_request_logs") as batch_op:
        batch_op.drop_index("ix_llm_request_logs_provider_model_purpose_created")
        batch_op.drop_column("total_cost_source")
        batch_op.drop_column("completion_tokens_source")
        batch_op.drop_column("prompt_tokens_source")


def _backfill_request_log_sources() -> None:
    bind = op.get_bind()
    metadata = sa.MetaData()
    request_logs = sa.Table("llm_request_logs", metadata, autoload_with=bind)
    rows = bind.execute(
        sa.select(
            request_logs.c.id,
            request_logs.c.raw_response,
        )
    ).mappings()

    for row in rows:
        raw_response = row.get("raw_response")
        usage: Mapping[str, object] | None = None
        if isinstance(raw_response, Mapping):
            raw_usage = raw_response.get("usage")
            if isinstance(raw_usage, Mapping):
                usage = raw_usage

        bind.execute(
            request_logs.update()
            .where(request_logs.c.id == row["id"])
            .values(
                prompt_tokens_source=str((usage or {}).get("prompt_tokens_source") or "unavailable"),
                completion_tokens_source=str((usage or {}).get("completion_tokens_source") or "unavailable"),
                total_cost_source=str((usage or {}).get("total_cost_source") or "unavailable"),
            )
        )
