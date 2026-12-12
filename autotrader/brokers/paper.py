"""Simulated broker. Uses real (or replayed) market data, never sends orders anywhere."""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from datetime import datetime

from ..models import Instrument, Leg, Product, Side
from .base import (
    CANCELLED,
    COMPLETE,
    LIMIT,
    MARKET,
    OPEN,
    REJECTED,
    SL,
    SLM,
    TRIGGER_PENDING,
    Broker,
    BrokerError,
    GttInfo,
    MarketData,
    OrderInfo,
)

# Rough margin needed per rupee of position value, used only in paper mode.
# Live mode asks Zerodha for the exact figure.
PAPER_MARGIN_FACTOR = {Product.MIS: 0.20, Product.CNC: 1.0, Product.NRML: 1.0}


@dataclass
class _Order:
    id: str
    instrument: Instrument
    side: Side
    qty: int
    product: Product
    order_type: str
    price: float | None
    trigger: float | None
    status: str
    filled_qty: int = 0
    avg_price: float = 0.0


@dataclass
class _Gtt:
    id: str
    instrument: Instrument
    exit_side: Side
    qty: int
    product: Product
    stop: float
    target: float
    status: str = "active"
    exit_order_id: str | None = None


class PaperBroker(Broker):
    name = "paper"

    def __init__(self, market: MarketData, capital: float, slippage_pct: float = 0.05):
        self.market = market
        self.capital = capital
        self.slippage_pct = slippage_pct
        self.orders: dict[str, _Order] = {}
        self.gtts: dict[str, _Gtt] = {}
        self.net: dict[str, tuple[int, float, Product, Instrument]] = {}
        self.realized = 0.0
        self._ids = itertools.count(1)

    # --- helpers -----------------------------------------------------------
    def _ltp(self, inst: Instrument) -> float:
        q = self.market.quotes([inst]).get(inst.key)
        if q is None or q.last_price <= 0:
            raise BrokerError(f"No price for {inst.key}")
        return q.last_price

    def _slip(self, price: float, side: Side) -> float:
        f = self.slippage_pct / 100
        return price * (1 + f) if side is Side.BUY else price * (1 - f)

    def _fill(self, o: _Order, price: float) -> None:
        o.status, o.filled_qty, o.avg_price = COMPLETE, o.qty, price
        signed = o.qty if o.side is Side.BUY else -o.qty
        qty, avg, product, inst = self.net.get(o.instrument.key, (0, 0.0, o.product, o.instrument))
        if qty == 0 or (qty > 0) == (signed > 0):
            new_qty = qty + signed
            avg = (avg * abs(qty) + price * abs(signed)) / abs(new_qty)
            qty = new_qty
        else:
            closing = min(abs(qty), abs(signed))
            direction = 1 if qty > 0 else -1
            self.realized += direction * (price - avg) * closing
            qty += signed
            if qty != 0 and (qty > 0) != (direction > 0):
                avg = price  # flipped sides
        if qty == 0:
            self.net.pop(o.instrument.key, None)
        else:
            self.net[o.instrument.key] = (qty, avg, product, inst)

    def _try_fill(self, o: _Order) -> None:
        ltp = self._ltp(o.instrument)
        if o.order_type == MARKET:
            self._fill(o, self._slip(ltp, o.side))
        elif o.order_type == LIMIT:
            assert o.price is not None
            marketable = ltp <= o.price if o.side is Side.BUY else ltp >= o.price
            if marketable:
                fill = min(self._slip(ltp, o.side), o.price) if o.side is Side.BUY else max(
                    self._slip(ltp, o.side), o.price
                )
                self._fill(o, fill)
        elif o.order_type in (SL, SLM):
            assert o.trigger is not None
            hit = ltp >= o.trigger if o.side is Side.BUY else ltp <= o.trigger
            if hit:
                fill = self._slip(ltp, o.side)
                if o.order_type == SL and o.price is not None:
                    ok = fill <= o.price if o.side is Side.BUY else fill >= o.price
                    if not ok:
                        o.status = OPEN  # triggered but limit not reachable yet
                        o.order_type = LIMIT
                        return
                self._fill(o, fill)

    # --- Broker API --------------------------------------------------------
    def place_order(self, instrument, side, quantity, product, order_type, price=None,
                    trigger_price=None, tag=""):
        if quantity <= 0 or quantity % instrument.lot_size:
            raise BrokerError(f"Bad quantity {quantity} for lot size {instrument.lot_size}")
        if order_type == SLM and instrument.is_option:
            raise BrokerError("SL-M orders are not allowed for options")
        oid = f"P{next(self._ids)}"
        status = TRIGGER_PENDING if order_type in (SL, SLM) else OPEN
        o = _Order(oid, instrument, side, quantity, product, order_type, price, trigger_price, status)
        self.orders[oid] = o
        self._try_fill(o)
        return oid

    def order(self, order_id):
        o = self.orders.get(order_id)
        if o is None:
            return OrderInfo(order_id, REJECTED, message="unknown order")
        return OrderInfo(o.id, o.status, o.filled_qty, o.avg_price)

    def cancel_order(self, order_id):
        o = self.orders.get(order_id)
        if o and o.status in (OPEN, TRIGGER_PENDING):
            o.status = CANCELLED

    def modify_order(self, order_id, trigger_price=None, price=None):
        o = self.orders[order_id]
        if o.status not in (OPEN, TRIGGER_PENDING):
            raise BrokerError(f"Order {order_id} is {o.status}, cannot modify")
        if trigger_price is not None:
            o.trigger = trigger_price
        if price is not None:
            o.price = price

    def place_gtt_oco(self, instrument, exit_side, quantity, product, stop, stop_limit, target,
                      last_price):
        gid = f"G{next(self._ids)}"
        self.gtts[gid] = _Gtt(gid, instrument, exit_side, quantity, product, stop, target)
        return gid

    def gtt(self, gtt_id):
        g = self.gtts[gtt_id]
        return GttInfo(g.id, g.status, g.exit_order_id)

    def cancel_gtt(self, gtt_id):
        g = self.gtts.get(gtt_id)
        if g and g.status == "active":
            g.status = "cancelled"

    def available_margin(self):
        used = sum(
            abs(q) * avg * (1.0 if inst.is_option and q > 0 else PAPER_MARGIN_FACTOR[prod])
            for q, avg, prod, inst in self.net.values()
        )
        return self.capital + self.realized - used

    def required_margin(self, legs: list[Leg], product: Product) -> float:
        if len(legs) == 2 and all(l.instrument.is_option for l in legs):
            width = abs(legs[0].instrument.strike - legs[1].instrument.strike)
            return width * legs[0].quantity  # hedged spread: margin ~ max loss
        total = 0.0
        for leg in legs:
            value = leg.price * leg.quantity
            if leg.instrument.is_option:
                if leg.side is Side.SELL:
                    raise BrokerError("Naked option selling is not supported")
                total += value
            else:
                total += value * PAPER_MARGIN_FACTOR[product]
        return total

    def process(self, now: datetime) -> None:
        for o in list(self.orders.values()):
            if o.status in (OPEN, TRIGGER_PENDING):
                self._try_fill(o)
        for g in list(self.gtts.values()):
            if g.status != "active":
                continue
            ltp = self._ltp(g.instrument)
            long_exit = g.exit_side is Side.SELL
            hit_stop = ltp <= g.stop if long_exit else ltp >= g.stop
            hit_target = ltp >= g.target if long_exit else ltp <= g.target
            if hit_stop or hit_target:
                oid = self.place_order(g.instrument, g.exit_side, g.qty, g.product, MARKET)
                g.status, g.exit_order_id = "triggered", oid
