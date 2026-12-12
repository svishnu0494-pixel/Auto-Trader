"""Sends entry orders, puts a stop-loss at the broker straight away, and exits positions.

Rule: a position is never left without protection. If the stop-loss order cannot
be placed, the position is closed immediately.
"""
from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime
from typing import Callable

from .brokers.base import (
    COMPLETE,
    LIMIT,
    MARKET,
    SL,
    SLM,
    TERMINAL,
    Broker,
    BrokerError,
)
from .models import Leg, Position, Product, Side, TradePlan
from .verify import round_to_tick

log = logging.getLogger(__name__)

ENTRY_BUFFER_PCT = {False: 0.10, True: 1.0}  # (is_option) how far past LTP a limit entry may fill
STOP_LIMIT_BUFFER_PCT = 5.0  # options use SL (not SL-M); limit this far past the trigger
GTT_STOP_LIMIT_PCT = 1.0


class Executor:
    def __init__(self, broker: Broker, fill_timeout_s: float = 10.0,
                 sleep: Callable[[float], None] = time.sleep):
        self.broker = broker
        self.fill_timeout_s = fill_timeout_s
        self.sleep = sleep

    # --- low level ---------------------------------------------------------
    def _wait(self, order_id: str):
        waited = 0.0
        info = self.broker.order(order_id)
        while info.status not in TERMINAL and waited < self.fill_timeout_s:
            self.sleep(0.5)
            waited += 0.5
            info = self.broker.order(order_id)
        return info

    def _enter_leg(self, leg: Leg, product: Product, tag: str) -> float | None:
        buf = ENTRY_BUFFER_PCT[leg.instrument.is_option] / 100
        raw = leg.price * (1 + buf) if leg.side is Side.BUY else leg.price * (1 - buf)
        price = round_to_tick(raw, leg.instrument.tick_size, leg.side)
        oid = self.broker.place_order(leg.instrument, leg.side, leg.quantity, product, LIMIT,
                                      price=price, tag=tag)
        info = self._wait(oid)
        if info.status == COMPLETE and info.filled_qty == leg.quantity:
            return info.avg_price
        if info.status not in TERMINAL:
            self.broker.cancel_order(oid)
            info = self.broker.order(oid)
        if info.filled_qty:
            # Partial fill: flatten what we got rather than track odd sizes.
            self._market_exit(leg, product, info.filled_qty, tag)
        log.warning("Entry not filled for %s: %s %s", leg.instrument.tradingsymbol, info.status,
                    info.message)
        return None

    def _market_exit(self, leg: Leg, product: Product, qty: int, tag: str) -> float | None:
        oid = self.broker.place_order(leg.instrument, leg.side.opposite, qty, product, MARKET, tag=tag)
        info = self._wait(oid)
        if info.status != COMPLETE:
            log.error("EXIT FAILED for %s (%s %s). CHECK KITE NOW.", leg.instrument.tradingsymbol,
                      info.status, info.message)
            return None
        return info.avg_price

    def _place_stop(self, pos: Position) -> list[str]:
        plan, product = pos.plan, pos.product
        if plan.is_spread:
            return []  # watched by the engine; worst case already capped by the hedge leg
        leg = plan.legs[0]
        inst, exit_side = leg.instrument, leg.side.opposite
        stop = round_to_tick(pos.stop, inst.tick_size)
        if product is Product.CNC:
            target = round_to_tick(pos.target, inst.tick_size)
            stop_limit = round_to_tick(stop * (1 - GTT_STOP_LIMIT_PCT / 100), inst.tick_size)
            gid = self.broker.place_gtt_oco(inst, exit_side, leg.quantity, product, stop,
                                            stop_limit, target, pos.entry_prices[0])
            return [f"gtt:{gid}"]
        if inst.is_option:
            buf = STOP_LIMIT_BUFFER_PCT / 100
            limit = stop * (1 - buf) if exit_side is Side.SELL else stop * (1 + buf)
            limit = round_to_tick(limit, inst.tick_size)
            return [self.broker.place_order(inst, exit_side, leg.quantity, product, SL,
                                            price=limit, trigger_price=stop, tag="stop")]
        return [self.broker.place_order(inst, exit_side, leg.quantity, product, SLM,
                                        trigger_price=stop, tag="stop")]

    # --- public ------------------------------------------------------------
    def open(self, plan: TradePlan, now: datetime) -> Position | None:
        product = plan.signal.product
        tag = plan.signal.strategy[:12]
        # Buy legs first so a spread is never naked short, even for a moment.
        legs = sorted(plan.legs, key=lambda l: 0 if l.side is Side.BUY else 1)
        filled: list[tuple[Leg, float]] = []
        for leg in legs:
            price = self._enter_leg(leg, product, tag)
            if price is None:
                for done_leg, _ in reversed(filled):
                    self._market_exit(done_leg, product, done_leg.quantity, tag)
                return None
            filled.append((leg, price))
        plan.legs = [l for l, _ in filled]
        pos = Position(
            id=uuid.uuid4().hex[:10],
            plan=plan,
            opened_at=now,
            entry_prices=[p for _, p in filled],
            stop=plan.stop,
            target=plan.target,
        )
        if not plan.is_spread:
            # Keep the planned risk distance from the actual fill price.
            fill, planned = pos.entry_prices[0], plan.legs[0].price
            pos.stop = plan.stop + (fill - planned)
            pos.target = plan.target + (fill - planned)
        try:
            pos.stop_order_ids = self._place_stop(pos)
        except BrokerError as e:
            log.error("Could not place stop-loss (%s). Closing position immediately.", e)
            self.close(pos, "stop-loss could not be placed", now)
            return None
        return pos

    def _cancel_protection(self, pos: Position) -> None:
        for ref in pos.stop_order_ids:
            try:
                if ref.startswith("gtt:"):
                    self.broker.cancel_gtt(ref[4:])
                else:
                    self.broker.cancel_order(ref)
            except BrokerError as e:
                log.warning("Could not cancel %s: %s", ref, e)

    def close(self, pos: Position, reason: str, now: datetime) -> bool:
        """Exit every leg at market. Shorts are bought back before longs are sold."""
        self._cancel_protection(pos)
        order = sorted(range(len(pos.plan.legs)),
                       key=lambda i: 0 if pos.plan.legs[i].side is Side.SELL else 1)
        exits = list(pos.entry_prices)
        ok = True
        for i in order:
            leg = pos.plan.legs[i]
            price = self._market_exit(leg, pos.product, leg.quantity, "exit")
            if price is None:
                ok = False
            else:
                exits[i] = price
        if ok:
            pos.closed, pos.exit_prices, pos.closed_at, pos.exit_reason = True, exits, now, reason
        return ok

    def protection_filled(self, pos: Position) -> tuple[bool, list[float]]:
        """Did the broker-side stop (or GTT target) close the position? Returns exit prices."""
        for ref in pos.stop_order_ids:
            if ref.startswith("gtt:"):
                g = self.broker.gtt(ref[4:])
                if g.status == "triggered" and g.exit_order_id:
                    info = self.broker.order(g.exit_order_id)
                    if info.status == COMPLETE:
                        return True, [info.avg_price]
            else:
                info = self.broker.order(ref)
                if info.status == COMPLETE:
                    return True, [info.avg_price]
        return False, []

    def move_stop(self, pos: Position, new_stop: float) -> None:
        leg = pos.plan.legs[0]
        new_stop = round_to_tick(new_stop, leg.instrument.tick_size)
        if pos.plan.is_spread:
            pos.stop = new_stop
            return
        ref = pos.stop_order_ids[0]
        if ref.startswith("gtt:"):
            # Place the new GTT before removing the old one, so there is no unprotected gap.
            old_stop = pos.stop
            pos.stop = new_stop
            try:
                new_ids = self._place_stop(pos)
            except BrokerError:
                pos.stop = old_stop
                raise
            self.broker.cancel_gtt(ref[4:])
            pos.stop_order_ids = new_ids
            return
        if leg.instrument.is_option:
            buf = STOP_LIMIT_BUFFER_PCT / 100
            exit_side = leg.side.opposite
            limit = new_stop * (1 - buf) if exit_side is Side.SELL else new_stop * (1 + buf)
            self.broker.modify_order(ref, trigger_price=new_stop,
                                     price=round_to_tick(limit, leg.instrument.tick_size))
        else:
            self.broker.modify_order(ref, trigger_price=new_stop)
        pos.stop = new_stop
