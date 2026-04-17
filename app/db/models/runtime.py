"""Runtime control state."""

from __future__ import annotations

from sqlalchemy import Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import RUNTIME_CONTROL_KEY
from app.db.base import Base, TimestampMixin


class RuntimeControl(Base, TimestampMixin):
    """Single-row runtime control state used by the supervisor."""

    __tablename__ = "runtime_controls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    control_key: Mapped[str] = mapped_column(String(32), unique=True, default=RUNTIME_CONTROL_KEY)
    decisioning_paused: Mapped[bool] = mapped_column(Boolean, default=False)
    emergency_stop: Mapped[bool] = mapped_column(Boolean, default=False)
    notifications_paused: Mapped[bool] = mapped_column(Boolean, default=False)

