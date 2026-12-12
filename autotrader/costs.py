"""Rough Zerodha charges, so stop-loss sizing and paper P&L include costs.

These are ESTIMATES based on Zerodha's published charges; check
https://zerodha.com/charges before relying on them. They are used to make the
bot more conservative, never to place orders.
"""
from __future__ import annotations

from .models import Product

GST = 0.18
SEBI_FEE = 10 / 1e7  # Rs 10 per crore


def round_trip_cost(buy_value: float, sell_value: float, product: Product, is_option: bool) -> float:
    turnover = buy_value + sell_value
    if is_option:
        brokerage = 40.0  # Rs 20 per executed order, two orders
        stt = 0.001 * sell_value
        exchange = 0.0003503 * turnover
        stamp = 0.00003 * buy_value
    elif product is Product.MIS:
        brokerage = min(20.0, 0.0003 * buy_value) + min(20.0, 0.0003 * sell_value)
        stt = 0.00025 * sell_value
        exchange = 0.0000297 * turnover
        stamp = 0.00003 * buy_value
    else:  # delivery
        brokerage = 0.0
        stt = 0.001 * turnover
        exchange = 0.0000297 * turnover
        stamp = 0.00015 * buy_value
    sebi = SEBI_FEE * turnover
    gst = GST * (brokerage + exchange + sebi)
    return brokerage + stt + exchange + stamp + sebi + gst
