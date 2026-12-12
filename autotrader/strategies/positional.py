"""Positional: buy 55-day breakouts in long-term uptrends, trail the stop for weeks."""
from __future__ import annotations

from datetime import timedelta

from ..indicators import atr, ema, highest
from ..market_hours import to_ist
from ..models import Product, Side, Signal
from .base import Strategy


class PositionalStrategy(Strategy):
    name = "positional"
    interval = "day"
    lookback = timedelta(days=450)
    product = Product.CNC
    max_hold = timedelta(days=90)

    breakout_days = 55
    stop_atr = 2.5
    target_atr = 7.5
    trail_atr = 3.0

    def evaluate(self, symbol, candles, now):
        if len(candles) < 210:
            return None
        closes = [c.close for c in candles]
        e50, e200 = ema(closes, 50)[-1], ema(closes, 200)[-1]
        prior_high = highest([c.high for c in candles], self.breakout_days)[-1]
        a = atr(candles, 14)[-1]
        if None in (e50, e200, prior_high, a):
            return None
        price = closes[-1]
        if e50 > e200 and price > prior_high:
            return Signal(self.name, symbol, Side.BUY, price, price - self.stop_atr * a,
                          price + self.target_atr * a, self.product,
                          f"{self.breakout_days}-day breakout with EMA50 above EMA200")
        return None

    def trail_stop(self, position, candles):
        """Chandelier stop: highest close since entry minus 3 ATR, only ever moving up."""
        a = atr(candles, 14)[-1] if candles else None
        if a is None:
            return None
        opened = to_ist(position.opened_at).date()
        since = [c.close for c in candles if to_ist(c.ts).date() >= opened]
        if not since:
            return None
        new_stop = max(since) - self.trail_atr * a
        return new_stop if new_stop > position.stop else None
