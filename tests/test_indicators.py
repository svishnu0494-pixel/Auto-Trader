from datetime import datetime, timedelta

from autotrader.indicators import atr, ema, highest, rsi, session_vwap, sma
from autotrader.models import Candle


def test_sma_and_ema():
    v = [1, 2, 3, 4, 5]
    assert sma(v, 3) == [None, None, 2, 3, 4]
    e = ema(v, 3)
    assert e[2] == 2 and abs(e[3] - 3) < 1e-9 and abs(e[4] - 4) < 1e-9


def test_rsi_extremes():
    up = list(range(1, 30))
    assert rsi(up, 14)[-1] == 100.0
    down = list(range(30, 1, -1))
    assert rsi(down, 14)[-1] == 0.0


def test_atr_constant_range():
    t = datetime(2026, 1, 1)
    c = [Candle(t + timedelta(days=i), 100, 102, 98, 100, 1) for i in range(20)]
    assert abs(atr(c, 14)[-1] - 4) < 1e-9


def test_vwap_resets_daily():
    d1, d2 = datetime(2026, 1, 1, 10), datetime(2026, 1, 2, 10)
    c = [Candle(d1, 0, 10, 10, 10, 100), Candle(d2, 0, 20, 20, 20, 100)]
    assert session_vwap(c) == [10, 20]


def test_highest_excludes_current():
    assert highest([1, 5, 3, 9], 2) == [None, None, 5, 5]
