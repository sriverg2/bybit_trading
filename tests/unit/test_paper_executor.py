from __future__ import annotations

from app.schemas.paper import PositionSide
from app.services.paper_executor import PaperExecutorService


def test_calculate_realized_pnl_for_long_and_short() -> None:
    long_pnl = PaperExecutorService.calculate_realized_pnl(
        side=PositionSide.LONG,
        entry_price=100.0,
        exit_price=110.0,
        quantity=2.0,
    )
    short_pnl = PaperExecutorService.calculate_realized_pnl(
        side=PositionSide.SHORT,
        entry_price=100.0,
        exit_price=90.0,
        quantity=2.0,
    )
    assert long_pnl == 20.0
    assert short_pnl == 20.0

