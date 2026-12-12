"""Swing: buy pullbacks in an uptrend on daily candles, hold days to a couple of weeks."""
from __future__ import annotations

from datetime import timedelta

from ..indicators import atr, ema, rsi
from ..models import Product, Side, Signal
from .base import Strategy


class SwingStrategy(Strategy):
    name = "swing"
    interval = "day"
    lookback = timedelta(days=200)
    product = Product.CNC
    max_hold = timedelta(days=15)

    stop_atr = 1.5
    target_atr = 3.0

    def evaluate(self, symbol, candles, now):
        if len(candles) < 60:
            return None
        closes = [c.close for c in candles]
        e20, e50 = ema(closes, 20)[-1], ema(closes, 50)[-1]
        r = rsi(closes, 14)
        a = atr(candles, 14)[-1]
        if None in (e20, e50, r[-1], r[-2], a):
            return None
        price = closes[-1]
        uptrend = price > e20 > e50
        momentum_back = r[-2] < 50 <= r[-1]
        if uptrend and momentum_back:
            return Signal(self.name, symbol, Side.BUY, price, price - self.stop_atr * a,
                          price + self.target_atr * a, self.product,
                          "Uptrend (price > EMA20 > EMA50) and RSI back above 50")
        return None

    def trail_stop(self, position, candles):
        if not candles:
            return None
        sig = position.plan.signal
        if candles[-1].close >= sig.entry + sig.risk_per_unit and position.stop < sig.entry:
            return sig.entry
        return None
