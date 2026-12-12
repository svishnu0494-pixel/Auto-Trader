"""Options: trades NIFTY weekly options off an opening-range breakout on the NIFTY 50 index.

OPTIONS_MODE=buy     -> buy an at-the-money call (bullish) or put (bearish).
OPTIONS_MODE=spreads -> sell a hedged credit spread instead (bull put / bear call).
Naked option selling is never allowed. Contract selection lives in autotrader/options.py.
"""
from __future__ import annotations

from ..models import Candle, Product
from .intraday import IntradayStrategy


class OptionsStrategy(IntradayStrategy):
    name = "options"
    product = Product.MIS
    uses_index = True
    max_range_pct = 1.0
    volume_mult = 0.0  # the index has no traded volume

    def evaluate(self, symbol, candles, now):
        candles = [Candle(c.ts, c.open, c.high, c.low, c.close, c.volume or 1) for c in candles]
        return super().evaluate(symbol, candles, now)
