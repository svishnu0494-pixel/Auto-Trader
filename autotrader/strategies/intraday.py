"""Intraday: opening-range breakout on 5-minute candles with a volume check."""
from __future__ import annotations

from datetime import time, timedelta

from ..indicators import atr
from ..market_hours import to_ist
from ..models import Product, Side, Signal
from .base import Strategy


class IntradayStrategy(Strategy):
    name = "intraday"
    interval = "5minute"
    lookback = timedelta(days=5)
    product = Product.MIS
    max_hold = timedelta(hours=6)

    range_end = time(9, 30)  # opening range = 09:15 to 09:30
    reward_risk = 2.0
    max_range_pct = 1.5  # skip days where the opening range is already huge
    volume_mult = 1.5

    def evaluate(self, symbol, candles, now):
        if len(candles) < 20:
            return None
        day = to_ist(candles[-1].ts).date()
        today = [c for c in candles if to_ist(c.ts).date() == day]
        opening = [c for c in today if to_ist(c.ts).time() < self.range_end]
        after = [c for c in today if to_ist(c.ts).time() >= self.range_end]
        if len(opening) < 3 or len(after) < 1:
            return None
        hi, lo = max(c.high for c in opening), min(c.low for c in opening)
        if (hi - lo) / lo * 100 > self.max_range_pct:
            return None
        last = candles[-1]
        prev_close = candles[-2].close
        recent_vol = [c.volume for c in candles[-21:-1]]
        avg_vol = sum(recent_vol) / len(recent_vol) if recent_vol else 0
        if avg_vol <= 0 or last.volume < self.volume_mult * avg_vol:
            return None
        a = atr(candles, 14)[-1]
        if a is None:
            return None
        price = last.close
        if prev_close <= hi < price:
            stop = max(lo, price - 1.5 * a)
            r = price - stop
            return Signal(self.name, symbol, Side.BUY, price, stop, price + self.reward_risk * r,
                          self.product, f"Broke opening-range high {hi:.2f} on high volume")
        if prev_close >= lo > price:
            stop = min(hi, price + 1.5 * a)
            r = stop - price
            return Signal(self.name, symbol, Side.SELL, price, stop, price - self.reward_risk * r,
                          self.product, f"Broke opening-range low {lo:.2f} on high volume")
        return None

    def trail_stop(self, position, candles):
        """Once the trade is 1R in profit, move the stop to break-even."""
        if not candles:
            return None
        sig = position.plan.signal
        r = sig.risk_per_unit
        price = candles[-1].close
        if sig.side is Side.BUY and price >= sig.entry + r and position.stop < sig.entry:
            return sig.entry
        if sig.side is Side.SELL and price <= sig.entry - r and position.stop > sig.entry:
            return sig.entry
        return None
