"""Plain data types shared by every module."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"

    @property
    def opposite(self) -> "Side":
        return Side.SELL if self is Side.BUY else Side.BUY


class Product(str, Enum):
    MIS = "MIS"  # intraday, squared off the same day
    CNC = "CNC"  # equity delivery (swing / positional)
    NRML = "NRML"  # F&O carried overnight


@dataclass(frozen=True)
class Instrument:
    tradingsymbol: str
    exchange: str  # NSE or NFO
    instrument_token: int
    lot_size: int = 1
    tick_size: float = 0.05
    segment: str = "NSE"  # NSE, NFO-OPT, NFO-FUT, INDICES
    instrument_type: str = "EQ"  # EQ, CE, PE, FUT
    name: str = ""  # underlying name, e.g. RELIANCE or NIFTY
    expiry: date | None = None
    strike: float = 0.0

    @property
    def key(self) -> str:
        return f"{self.exchange}:{self.tradingsymbol}"

    @property
    def is_option(self) -> bool:
        return self.instrument_type in ("CE", "PE")


@dataclass
class Quote:
    last_price: float
    timestamp: datetime
    bid: float = 0.0
    ask: float = 0.0
    volume: int = 0
    lower_circuit: float = 0.0
    upper_circuit: float = 0.0
    oi: int = 0

    @property
    def spread_pct(self) -> float:
        if self.bid <= 0 or self.ask <= 0:
            return math.inf
        mid = (self.bid + self.ask) / 2
        return (self.ask - self.bid) / mid * 100


@dataclass(frozen=True)
class Candle:
    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int = 0


@dataclass(frozen=True)
class Signal:
    """What a strategy wants to do. Price levels refer to the signal instrument."""

    strategy: str
    symbol: str  # Nifty 50 stock symbol or "NIFTY 50" for the index
    side: Side
    entry: float
    stop: float
    target: float
    product: Product
    reason: str = ""

    @property
    def risk_per_unit(self) -> float:
        return abs(self.entry - self.stop)

    @property
    def reward_risk(self) -> float:
        r = self.risk_per_unit
        return abs(self.target - self.entry) / r if r > 0 else 0.0


@dataclass
class Leg:
    instrument: Instrument
    side: Side
    quantity: int
    price: float  # expected entry price


@dataclass
class TradePlan:
    """A fully sized, ready-to-send trade: one leg (stock or option) or two (spread)."""

    signal: Signal
    legs: list[Leg]
    stop: float  # stop on the traded instrument (for spreads: on the net debit/credit)
    target: float
    max_loss: float  # rupees lost if the stop is hit (or worst case for a spread)
    margin_needed: float = 0.0
    is_spread: bool = False


@dataclass
class Position:
    id: str
    plan: TradePlan
    opened_at: datetime
    entry_prices: list[float]
    stop: float
    target: float
    stop_order_ids: list[str] = field(default_factory=list)
    closed: bool = False
    exit_prices: list[float] = field(default_factory=list)
    closed_at: datetime | None = None
    exit_reason: str = ""

    @property
    def strategy(self) -> str:
        return self.plan.signal.strategy

    @property
    def product(self) -> Product:
        return self.plan.signal.product

    def pnl(self, current_prices: list[float]) -> float:
        """Rupee P&L given a current (or exit) price for each leg."""
        total = 0.0
        for leg, entry, now in zip(self.plan.legs, self.entry_prices, current_prices):
            sign = 1 if leg.side is Side.BUY else -1
            total += sign * (now - entry) * leg.quantity
        return total
