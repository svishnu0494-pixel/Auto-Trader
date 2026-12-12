"""Strategy interface. A strategy only looks at candles and proposes a Signal;
sizing, checks and orders are handled elsewhere."""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timedelta

from ..models import Candle, Position, Product, Signal


class Strategy(ABC):
    name: str = ""
    interval: str = "day"  # Kite interval: minute, 5minute, day
    lookback: timedelta = timedelta(days=30)
    product: Product = Product.MIS
    max_hold: timedelta = timedelta(hours=6)
    uses_index: bool = False  # True = trades NIFTY options off the index chart

    @abstractmethod
    def evaluate(self, symbol: str, candles: list[Candle], now: datetime) -> Signal | None:
        """Look at completed candles and return a Signal, or None."""

    def trail_stop(self, position: Position, candles: list[Candle]) -> float | None:
        """Return a tighter stop for an open position, or None to leave it."""
        return None
