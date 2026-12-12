from __future__ import annotations

import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from autotrader.brokers.base import MarketData  # noqa: E402
from autotrader.config import Settings  # noqa: E402
from autotrader.market_hours import IST  # noqa: E402
from autotrader.models import Candle, Instrument, Quote  # noqa: E402

# A normal trading Wednesday.
DAY = date(2026, 12, 9)


def at(h: int, m: int, s: int = 0, day: date = DAY) -> datetime:
    return datetime(day.year, day.month, day.day, h, m, s, tzinfo=IST)


def eq(symbol: str, token: int = 1) -> Instrument:
    return Instrument(symbol, "NSE", token, 1, 0.05, "NSE", "EQ", symbol)


def opt(strike: float, typ: str, expiry: date, lot: int = 65, token: int = 0) -> Instrument:
    sym = f"NIFTY{expiry:%y%m%d}{int(strike)}{typ}"
    return Instrument(sym, "NFO", token or int(strike) * 10 + (1 if typ == "CE" else 2), lot, 0.05,
                      "NFO-OPT", typ, "NIFTY", expiry, strike)


class FakeMarket(MarketData):
    def __init__(self):
        self.insts: dict[str, list[Instrument]] = {"NSE": [], "NFO": []}
        self.prices: dict[str, float] = {}
        self.candle_data: dict[tuple[str, str], list[Candle]] = {}
        self.now = at(10, 0)
        self.volume = 1_000_000
        self.spread = 0.0002  # 0.02%

    def add(self, inst: Instrument, price: float) -> None:
        self.insts[inst.exchange].append(inst)
        self.prices[inst.key] = price

    def instruments(self, exchange):
        return self.insts.get(exchange, [])

    def quotes(self, instruments):
        out = {}
        for i in instruments:
            p = self.prices.get(i.key)
            if p is None:
                continue
            half = p * self.spread / 2
            out[i.key] = Quote(p, self.now, p - half, p + half, self.volume, p * 0.8, p * 1.2)
        return out

    def candles(self, instrument, interval, start, end):
        return [c for c in self.candle_data.get((instrument.tradingsymbol, interval), [])
                if c.ts <= end]


@pytest.fixture
def settings(tmp_path):
    return Settings(capital=10_000, state_dir=str(tmp_path / "state"), kill_switch_file=str(tmp_path / "STOP"),
                    strategies=("intraday",))


@pytest.fixture
def market():
    return FakeMarket()


def flat_candles(start: datetime, n: int, price: float, step: timedelta, vol: int = 1000,
                 wiggle: float = 0.002) -> list[Candle]:
    out = []
    for k in range(n):
        p = price * (1 + (wiggle if k % 2 else -wiggle))
        out.append(Candle(start + k * step, p, p * 1.001, p * 0.999, p, vol))
    return out
