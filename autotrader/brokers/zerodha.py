"""Zerodha Kite Connect: market data and (in live mode) real orders.

Needs a Kite Connect app with market-data access (the paid "Connect" plan; the
free "Personal" plan has no quotes or candles). Since April 2026, SEBI rules
require API orders to come from a static IP registered with Zerodha.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import date, datetime

from ..models import Candle, Instrument, Leg, Product, Quote, Side
from .base import (
    MARKET,
    SLM,
    Broker,
    BrokerError,
    GttInfo,
    MarketData,
    OrderInfo,
)

TOKEN_FILE = ".kite_token"


def _kite_class():
    try:
        from kiteconnect import KiteConnect
    except ImportError as e:  # pragma: no cover
        raise BrokerError("Install the kiteconnect package: pip install -r requirements.txt") from e
    return KiteConnect


def login_url(api_key: str) -> str:
    return _kite_class()(api_key=api_key).login_url()


def create_session(api_key: str, api_secret: str, request_token: str, path: str = TOKEN_FILE) -> None:
    kite = _kite_class()(api_key=api_key)
    data = kite.generate_session(request_token, api_secret=api_secret)
    with open(path, "w") as fh:
        json.dump({"access_token": data["access_token"], "date": date.today().isoformat()}, fh)
    os.chmod(path, 0o600)


def load_access_token(path: str = TOKEN_FILE) -> str:
    if not os.path.exists(path):
        raise BrokerError("Not logged in. Run: python -m autotrader login")
    with open(path) as fh:
        data = json.load(fh)
    if data.get("date") != date.today().isoformat():
        raise BrokerError("Kite login has expired (tokens last one day). Run: python -m autotrader login")
    return data["access_token"]


class _Throttle:
    """Keeps us well under SEBI's 10 orders/second retail threshold and Kite's limits."""

    def __init__(self, per_second: float):
        self.min_gap = 1.0 / per_second
        self.last = 0.0
        self.lock = threading.Lock()

    def wait(self) -> None:
        with self.lock:
            gap = time.monotonic() - self.last
            if gap < self.min_gap:
                time.sleep(self.min_gap - gap)
            self.last = time.monotonic()


def _to_instrument(row: dict) -> Instrument:
    expiry = row.get("expiry")
    if isinstance(expiry, datetime):
        expiry = expiry.date()
    return Instrument(
        tradingsymbol=row["tradingsymbol"],
        exchange=row["exchange"],
        instrument_token=int(row["instrument_token"]),
        lot_size=int(row.get("lot_size") or 1),
        tick_size=float(row.get("tick_size") or 0.05),
        segment=row.get("segment", ""),
        instrument_type=row.get("instrument_type", ""),
        name=(row.get("name") or "").upper(),
        expiry=expiry or None,
        strike=float(row.get("strike") or 0.0),
    )


class ZerodhaMarketData(MarketData):
    def __init__(self, kite):
        self.kite = kite
        self._data_throttle = _Throttle(3)  # historical API allows ~3 requests/second
        self._instrument_cache: dict[str, list[Instrument]] = {}

    def instruments(self, exchange):
        if exchange not in self._instrument_cache:
            self._instrument_cache[exchange] = [_to_instrument(r) for r in self.kite.instruments(exchange)]
        return self._instrument_cache[exchange]

    def quotes(self, instruments):
        out: dict[str, Quote] = {}
        keys = [i.key for i in instruments]
        for start in range(0, len(keys), 400):
            raw = self.kite.quote(keys[start : start + 400])
            for key, q in raw.items():
                depth = q.get("depth") or {}
                bids = [d["price"] for d in depth.get("buy", []) if d.get("price")]
                asks = [d["price"] for d in depth.get("sell", []) if d.get("price")]
                ts = q.get("last_trade_time") or q.get("timestamp") or datetime.now()
                out[key] = Quote(
                    last_price=float(q.get("last_price") or 0),
                    timestamp=ts,
                    bid=bids[0] if bids else 0.0,
                    ask=asks[0] if asks else 0.0,
                    volume=int(q.get("volume") or 0),
                    lower_circuit=float(q.get("lower_circuit_limit") or 0),
                    upper_circuit=float(q.get("upper_circuit_limit") or 0),
                    oi=int(q.get("oi") or 0),
                )
        return out

    def candles(self, instrument, interval, start, end):
        self._data_throttle.wait()
        rows = self.kite.historical_data(instrument.instrument_token, start, end, interval)
        return [
            Candle(r["date"], r["open"], r["high"], r["low"], r["close"], int(r.get("volume") or 0))
            for r in rows
        ]


class ZerodhaBroker(Broker):
    """Sends REAL orders. Only constructed when the settings say live mode."""

    name = "zerodha"

    def __init__(self, kite):
        self.kite = kite
        self._throttle = _Throttle(3)

    def place_order(self, instrument, side, quantity, product, order_type, price=None,
                    trigger_price=None, tag=""):
        if order_type == SLM and instrument.is_option:
            raise BrokerError("SL-M orders are not allowed for options; use SL")
        kwargs = dict(
            variety=self.kite.VARIETY_REGULAR,
            exchange=instrument.exchange,
            tradingsymbol=instrument.tradingsymbol,
            transaction_type=side.value,
            quantity=quantity,
            product=product.value,
            order_type=order_type,
            validity=self.kite.VALIDITY_DAY,
            tag=tag[:20] or None,
        )
        if price is not None:
            kwargs["price"] = price
        if trigger_price is not None:
            kwargs["trigger_price"] = trigger_price
        if order_type in (MARKET, SLM):
            kwargs["market_protection"] = self.kite.MARKET_PROTECTION_AUTO
        self._throttle.wait()
        try:
            return str(self.kite.place_order(**kwargs))
        except Exception as e:
            raise BrokerError(f"Order rejected for {instrument.key}: {e}") from e

    def order(self, order_id):
        history = self.kite.order_history(order_id)
        last = history[-1]
        return OrderInfo(
            order_id=order_id,
            status=last.get("status", ""),
            filled_qty=int(last.get("filled_quantity") or 0),
            avg_price=float(last.get("average_price") or 0),
            message=last.get("status_message") or "",
        )

    def cancel_order(self, order_id):
        self._throttle.wait()
        self.kite.cancel_order(self.kite.VARIETY_REGULAR, order_id)

    def modify_order(self, order_id, trigger_price=None, price=None):
        self._throttle.wait()
        kwargs = {}
        if trigger_price is not None:
            kwargs["trigger_price"] = trigger_price
        if price is not None:
            kwargs["price"] = price
        self.kite.modify_order(self.kite.VARIETY_REGULAR, order_id, **kwargs)

    def place_gtt_oco(self, instrument, exit_side, quantity, product, stop, stop_limit, target,
                      last_price):
        lo, hi = (stop, target) if exit_side is Side.SELL else (target, stop)
        lo_price = stop_limit if exit_side is Side.SELL else target
        hi_price = target if exit_side is Side.SELL else stop_limit
        self._throttle.wait()
        resp = self.kite.place_gtt(
            trigger_type=self.kite.GTT_TYPE_OCO,
            tradingsymbol=instrument.tradingsymbol,
            exchange=instrument.exchange,
            trigger_values=[lo, hi],
            last_price=last_price,
            orders=[
                {"transaction_type": exit_side.value, "quantity": quantity, "order_type": "LIMIT",
                 "product": product.value, "price": lo_price},
                {"transaction_type": exit_side.value, "quantity": quantity, "order_type": "LIMIT",
                 "product": product.value, "price": hi_price},
            ],
        )
        return str(resp["trigger_id"])

    def gtt(self, gtt_id):
        g = self.kite.get_gtt(gtt_id)
        exit_id = None
        for o in g.get("orders", []):
            result = o.get("result") or {}
            oid = (result.get("order_result") or {}).get("order_id")
            if oid:
                exit_id = str(oid)
        return GttInfo(str(gtt_id), g.get("status", ""), exit_id)

    def cancel_gtt(self, gtt_id):
        self._throttle.wait()
        self.kite.delete_gtt(gtt_id)

    def available_margin(self):
        return float(self.kite.margins("equity")["net"])

    def required_margin(self, legs: list[Leg], product: Product) -> float:
        params = [
            {
                "exchange": l.instrument.exchange,
                "tradingsymbol": l.instrument.tradingsymbol,
                "transaction_type": l.side.value,
                "variety": "regular",
                "product": product.value,
                "order_type": "LIMIT",
                "quantity": l.quantity,
                "price": l.price,
            }
            for l in legs
        ]
        resp = self.kite.basket_order_margins(params, consider_positions=True)
        return float(resp["final"]["total"])


def connect(api_key: str):
    kite = _kite_class()(api_key=api_key)
    kite.set_access_token(load_access_token())
    return kite
