"""Interfaces every broker implements. The engine only talks to these."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime

from ..models import Candle, Instrument, Leg, Product, Quote, Side

# Order types (same strings Kite uses)
LIMIT = "LIMIT"
MARKET = "MARKET"
SL = "SL"  # stop-loss with a limit price
SLM = "SL-M"  # stop-loss market (equities only; not allowed for options)

# Order statuses
OPEN = "OPEN"
TRIGGER_PENDING = "TRIGGER PENDING"
COMPLETE = "COMPLETE"
CANCELLED = "CANCELLED"
REJECTED = "REJECTED"
TERMINAL = {COMPLETE, CANCELLED, REJECTED}


class BrokerError(RuntimeError):
    pass


@dataclass
class OrderInfo:
    order_id: str
    status: str
    filled_qty: int = 0
    avg_price: float = 0.0
    message: str = ""


@dataclass
class GttInfo:
    gtt_id: str
    status: str  # active, triggered, cancelled, ...
    exit_order_id: str | None = None


class MarketData(ABC):
    @abstractmethod
    def instruments(self, exchange: str) -> list[Instrument]: ...

    @abstractmethod
    def quotes(self, instruments: list[Instrument]) -> dict[str, Quote]: ...

    @abstractmethod
    def candles(
        self, instrument: Instrument, interval: str, start: datetime, end: datetime
    ) -> list[Candle]: ...


class Broker(ABC):
    name = "broker"

    @abstractmethod
    def place_order(
        self,
        instrument: Instrument,
        side: Side,
        quantity: int,
        product: Product,
        order_type: str,
        price: float | None = None,
        trigger_price: float | None = None,
        tag: str = "",
    ) -> str: ...

    @abstractmethod
    def order(self, order_id: str) -> OrderInfo: ...

    @abstractmethod
    def cancel_order(self, order_id: str) -> None: ...

    @abstractmethod
    def modify_order(
        self, order_id: str, trigger_price: float | None = None, price: float | None = None
    ) -> None: ...

    @abstractmethod
    def place_gtt_oco(
        self,
        instrument: Instrument,
        exit_side: Side,
        quantity: int,
        product: Product,
        stop: float,
        stop_limit: float,
        target: float,
        last_price: float,
    ) -> str:
        """Good-till-triggered stop-loss + target pair that survives overnight (for CNC)."""

    @abstractmethod
    def gtt(self, gtt_id: str) -> GttInfo: ...

    @abstractmethod
    def cancel_gtt(self, gtt_id: str) -> None: ...

    @abstractmethod
    def available_margin(self) -> float: ...

    @abstractmethod
    def required_margin(self, legs: list[Leg], product: Product) -> float: ...

    def process(self, now: datetime) -> None:
        """Hook for simulated brokers to trigger pending orders. Real brokers do nothing."""
