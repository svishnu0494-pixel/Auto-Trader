"""Scalping: 1-minute EMA 9/21 crossover in the direction of VWAP. Small, quick trades."""
from __future__ import annotations

from datetime import timedelta

from ..indicators import atr, ema, session_vwap
from ..models import Product, Side, Signal
from .base import Strategy


class ScalpingStrategy(Strategy):
    name = "scalping"
    interval = "minute"
    lookback = timedelta(days=3)
    product = Product.MIS
    max_hold = timedelta(minutes=20)

    reward_risk = 1.5
    min_stop_pct = 0.15

    def evaluate(self, symbol, candles, now):
        today = [c for c in candles if c.ts.date() == candles[-1].ts.date()] if candles else []
        if len(candles) < 40 or len(today) < 10:
            return None
        closes = [c.close for c in candles]
        fast, slow = ema(closes, 9), ema(closes, 21)
        vwap = session_vwap(candles)
        a = atr(candles, 14)
        f0, f1, s0, s1, v, last_atr = fast[-2], fast[-1], slow[-2], slow[-1], vwap[-1], a[-1]
        if None in (f0, f1, s0, s1, v, last_atr):
            return None
        price = closes[-1]
        stop_dist = max(last_atr, price * self.min_stop_pct / 100)
        if f0 <= s0 and f1 > s1 and price > v:
            return Signal(self.name, symbol, Side.BUY, price, price - stop_dist,
                          price + self.reward_risk * stop_dist, self.product,
                          "EMA9 crossed above EMA21, price above VWAP")
        if f0 >= s0 and f1 < s1 and price < v:
            return Signal(self.name, symbol, Side.SELL, price, price + stop_dist,
                          price - self.reward_risk * stop_dist, self.product,
                          "EMA9 crossed below EMA21, price below VWAP")
        return None
