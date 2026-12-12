from datetime import datetime, timedelta

from autotrader.market_hours import IST
from autotrader.models import Candle, Side
from autotrader.strategies import REGISTRY

from .conftest import DAY, at, flat_candles


def orb_candles(breakout_close=1006.0, vol=5000, day=DAY):
    prev = flat_candles(datetime(day.year, day.month, day.day - 1, 13, 0, tzinfo=IST), 20, 1000,
                        timedelta(minutes=5))
    today = flat_candles(at(9, 15, day=day), 8, 1000, timedelta(minutes=5))  # 09:15 - 09:50
    today.append(Candle(at(9, 55, day=day), 1001, 1007, 1000, breakout_close, vol))
    return prev + today


def test_intraday_breakout_long():
    s = REGISTRY["intraday"]().evaluate("RELIANCE", orb_candles(), at(10, 0))
    assert s and s.side is Side.BUY and s.stop < s.entry < s.target
    assert abs(s.reward_risk - 2.0) < 1e-9


def test_intraday_needs_volume():
    assert REGISTRY["intraday"]().evaluate("RELIANCE", orb_candles(vol=1000), at(10, 0)) is None


def test_intraday_breakdown_short():
    s = REGISTRY["intraday"]().evaluate("RELIANCE", orb_candles(breakout_close=994), at(10, 0))
    assert s and s.side is Side.SELL and s.target < s.entry < s.stop


def _daily(closes, start=datetime(2025, 1, 1, tzinfo=IST)):
    return [Candle(start + timedelta(days=i), c, c * 1.01, c * 0.99, c, 100_000)
            for i, c in enumerate(closes)]


def test_swing_pullback_in_uptrend():
    closes = [100 + i * 0.5 for i in range(80)]  # steady uptrend
    closes += [138, 136.5, 135, 134, 133.5, 133, 132.8, 133.5, 134.5]  # pullback, RSI back over 50
    s = REGISTRY["swing"]().evaluate("INFY", _daily(closes), at(15, 10))
    assert s and s.side is Side.BUY and s.product.value == "CNC"


def test_swing_ignores_downtrend():
    closes = [200 - i * 0.5 for i in range(90)]
    assert REGISTRY["swing"]().evaluate("INFY", _daily(closes), at(15, 10)) is None


def test_positional_breakout():
    closes = [100 + i * 0.2 for i in range(250)] + [160]
    s = REGISTRY["positional"]().evaluate("TCS", _daily(closes), at(15, 10))
    assert s and s.side is Side.BUY and s.reward_risk >= 2.9


def test_scalping_cross():
    base = flat_candles(at(9, 15), 40, 1000, timedelta(minutes=1), wiggle=0.0005)
    # dip then rally so EMA9 crosses above EMA21, finishing above VWAP
    dip = [Candle(at(9, 55) + timedelta(minutes=i), p, p + 0.5, p - 0.5, p, 1000)
           for i, p in enumerate([998, 997, 996, 996, 997])]
    s = None
    candles = base + dip
    for i, p in enumerate([999, 1001, 1003, 1005, 1007, 1009]):
        candles.append(Candle(at(10, 0) + timedelta(minutes=i), p, p + 0.5, p - 0.5, p, 1000))
        s = s or REGISTRY["scalping"]().evaluate("SBIN", candles, at(10, 0) + timedelta(minutes=i + 1))
    assert s and s.side is Side.BUY and s.product.value == "MIS"


def test_options_strategy_works_without_volume():
    c = [Candle(x.ts, x.open, x.high, x.low, x.close, 0) for x in orb_candles()]
    s = REGISTRY["options"]().evaluate("NIFTY 50", c, at(10, 0))
    assert s and s.side is Side.BUY
