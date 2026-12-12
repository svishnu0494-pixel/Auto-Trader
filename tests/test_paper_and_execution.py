from autotrader.brokers.base import CANCELLED, COMPLETE, LIMIT, MARKET, SLM, TRIGGER_PENDING, BrokerError
from autotrader.brokers.paper import PaperBroker
from autotrader.execution import Executor
from autotrader.models import Leg, Product, Side, Signal, TradePlan

from .conftest import at, eq

import pytest


def make(market, price=1000.0):
    inst = eq("RELIANCE")
    market.add(inst, price)
    return inst, PaperBroker(market, 10_000, slippage_pct=0)


def test_limit_and_stop_orders(market):
    inst, b = make(market)
    oid = b.place_order(inst, Side.BUY, 10, Product.MIS, LIMIT, price=1001)
    assert b.order(oid).status == COMPLETE and b.order(oid).avg_price == 1000
    away = b.place_order(inst, Side.BUY, 10, Product.MIS, LIMIT, price=990)
    assert b.order(away).status == "OPEN"
    b.cancel_order(away)
    assert b.order(away).status == CANCELLED
    stop = b.place_order(inst, Side.SELL, 10, Product.MIS, SLM, trigger_price=995)
    assert b.order(stop).status == TRIGGER_PENDING
    market.prices[inst.key] = 994
    b.process(at(10, 5))
    assert b.order(stop).status == COMPLETE
    assert b.realized == pytest.approx(-60)
    assert b.net == {}


def test_gtt_triggers(market):
    inst, b = make(market)
    b.place_order(inst, Side.BUY, 5, Product.CNC, MARKET)
    gid = b.place_gtt_oco(inst, Side.SELL, 5, Product.CNC, 950, 945, 1100, 1000)
    b.process(at(10, 0))
    assert b.gtt(gid).status == "active"
    market.prices[inst.key] = 1101
    b.process(at(10, 1))
    g = b.gtt(gid)
    assert g.status == "triggered" and b.order(g.exit_order_id).status == COMPLETE
    assert b.realized == pytest.approx(505)


def test_paper_refuses_naked_option_margin(market):
    from datetime import timedelta
    from .conftest import DAY, opt
    o = opt(26000, "CE", DAY + timedelta(days=3))
    _, b = make(market)
    with pytest.raises(BrokerError):
        b.required_margin([Leg(o, Side.SELL, 65, 100)], Product.MIS)


def _plan(inst, qty=10):
    s = Signal("intraday", "RELIANCE", Side.BUY, 1000, 990, 1020, Product.MIS)
    return TradePlan(s, [Leg(inst, Side.BUY, qty, 1000)], 990, 1020, 100)


def test_open_places_broker_stop(market):
    inst, b = make(market)
    pos = Executor(b, sleep=lambda s: None).open(_plan(inst), at(10, 0))
    assert pos is not None and len(pos.stop_order_ids) == 1
    assert b.order(pos.stop_order_ids[0]).status == TRIGGER_PENDING


def test_failed_stop_closes_position(market):
    inst, b = make(market)

    class NoStops(PaperBroker):
        def place_order(self, instrument, side, quantity, product, order_type, **kw):
            if order_type == SLM:
                raise BrokerError("rejected")
            return super().place_order(instrument, side, quantity, product, order_type, **kw)

    nb = NoStops(market, 10_000, slippage_pct=0)
    pos = Executor(nb, sleep=lambda s: None).open(_plan(inst), at(10, 0))
    assert pos is None
    assert nb.net == {}  # flat: never left unprotected


def test_unfilled_entry_is_cancelled(market):
    inst, b = make(market)
    plan = _plan(inst)
    market.prices[inst.key] = 1010  # ran away; limit at 1001 won't fill
    pos = Executor(b, fill_timeout_s=1, sleep=lambda s: None).open(plan, at(10, 0))
    assert pos is None and b.net == {}
    assert all(o.status == CANCELLED for o in b.orders.values())
