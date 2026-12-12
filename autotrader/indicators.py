"""Technical indicators on plain lists. Each returns a list aligned with the input;
values before there is enough data are None."""
from __future__ import annotations

from typing import Sequence

from .models import Candle


def ema(values: Sequence[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    k = 2 / (period + 1)
    prev = sum(values[:period]) / period
    out[period - 1] = prev
    for i in range(period, len(values)):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def sma(values: Sequence[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if period <= 0:
        return out
    running = 0.0
    for i, v in enumerate(values):
        running += v
        if i >= period:
            running -= values[i - period]
        if i >= period - 1:
            out[i] = running / period
    return out


def rsi(closes: Sequence[float], period: int = 14) -> list[float | None]:
    """Wilder's RSI."""
    out: list[float | None] = [None] * len(closes)
    if len(closes) <= period:
        return out
    gains = losses = 0.0
    for i in range(1, period + 1):
        ch = closes[i] - closes[i - 1]
        gains += max(ch, 0)
        losses += max(-ch, 0)
    avg_g, avg_l = gains / period, losses / period

    def _val(g: float, l: float) -> float:
        if l == 0:
            return 100.0 if g > 0 else 50.0
        return 100 - 100 / (1 + g / l)

    out[period] = _val(avg_g, avg_l)
    for i in range(period + 1, len(closes)):
        ch = closes[i] - closes[i - 1]
        avg_g = (avg_g * (period - 1) + max(ch, 0)) / period
        avg_l = (avg_l * (period - 1) + max(-ch, 0)) / period
        out[i] = _val(avg_g, avg_l)
    return out


def atr(candles: Sequence[Candle], period: int = 14) -> list[float | None]:
    """Wilder's Average True Range."""
    out: list[float | None] = [None] * len(candles)
    if len(candles) <= period:
        return out
    trs = [candles[0].high - candles[0].low]
    for i in range(1, len(candles)):
        c, p = candles[i], candles[i - 1].close
        trs.append(max(c.high - c.low, abs(c.high - p), abs(c.low - p)))
    prev = sum(trs[1 : period + 1]) / period
    out[period] = prev
    for i in range(period + 1, len(candles)):
        prev = (prev * (period - 1) + trs[i]) / period
        out[i] = prev
    return out


def session_vwap(candles: Sequence[Candle]) -> list[float | None]:
    """VWAP that resets at the start of each trading day."""
    out: list[float | None] = []
    day = None
    pv = vol = 0.0
    for c in candles:
        if c.ts.date() != day:
            day, pv, vol = c.ts.date(), 0.0, 0.0
        typical = (c.high + c.low + c.close) / 3
        pv += typical * c.volume
        vol += c.volume
        out.append(pv / vol if vol > 0 else None)
    return out


def highest(values: Sequence[float], period: int) -> list[float | None]:
    """Highest value of the previous `period` items, excluding the current one."""
    out: list[float | None] = [None] * len(values)
    for i in range(period, len(values)):
        out[i] = max(values[i - period : i])
    return out


def lowest(values: Sequence[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    for i in range(period, len(values)):
        out[i] = min(values[i - period : i])
    return out
