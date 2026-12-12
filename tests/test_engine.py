import csv

import pytest

from autotrader.brokers.paper import PaperBroker
from autotrader.engine import Engine
from autotrader.execution import Executor
from autotrader.journal import Journal
from autotrader.models import Product

from .conftest import at, eq
from .test_strategies import orb_candles


def build(settings, market, price=1006.0):
    inst = eq("RELIANCE")
    market.add(inst, price)
    market.candle_data[("RELIANCE", "5minute")] = orb_candles()
    broker = PaperBroker(market, settings.capital, slippage_pct=0)
    eng = Engine(settings, market, broker, ["RELIANCE"],
                 executor=Executor(broker, sleep=lambda s: None))
    eng.state = eng.journal.load_day(at(10, 0).date())
    return eng, inst, broker


def tick(eng, market, h, m, s=0):
    market.now = at(h, m, s)
    eng.run_cycle(at(h, m, s))


def test_enters_with_stop_then_stop_hit(settings, market):
    eng, inst, broker = build(settings, market)
    tick(eng, market, 10, 0, 30)
    assert len(eng.positions) == 1
    pos = eng.positions[0]
    assert pos.product is Product.MIS and pos.stop < 1006 < pos.target
    assert pos.plan.max_loss <= settings.risk_per_trade
    assert eng.state.trades == 1
    # same signal again next cycle: no duplicate trade
    tick(eng, market, 10, 1)
    assert len(eng.positions) == 1 and eng.state.trades == 1
    # price falls through the stop: broker stop fills, loss booked
    market.prices[inst.key] = pos.stop - 1
    tick(eng, market, 10, 5)
    assert eng.positions == []
    assert -settings.risk_per_trade - 30 < eng.state.realized_pnl < 0
    with open(eng.journal.trades_path) as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 1 and rows[0]["strategy"] == "intraday"


def test_target_exit(settings, market):
    eng, inst, _ = build(settings, market)
    tick(eng, market, 10, 0, 30)
    market.prices[inst.key] = eng.positions[0].target + 0.5
    tick(eng, market, 10, 10)
    assert eng.positions == [] and eng.state.realized_pnl > 0


def test_daily_loss_limit_halts_and_flattens(settings, market):
    eng, inst, _ = build(settings, market)
    tick(eng, market, 10, 0, 30)
    eng.state.realized_pnl = -480  # earlier losses today
    market.prices[inst.key] = eng.positions[0].entry_prices[0] - 1.5  # small open loss tips it over
    tick(eng, market, 10, 3)
    assert eng.state.halted_reason and "daily loss" in eng.state.halted_reason
    assert eng.positions == []


def test_manual_stop_file(settings, market):
    eng, _, _ = build(settings, market)
    open(settings.kill_switch_file, "w").close()
    tick(eng, market, 10, 0, 30)
    assert eng.positions == [] and "manual stop" in eng.state.halted_reason


def test_square_off(settings, market):
    eng, inst, _ = build(settings, market)
    tick(eng, market, 10, 0, 30)
    assert eng.positions
    tick(eng, market, 15, 16)
    assert eng.positions == []
    with open(eng.journal.trades_path) as fh:
        assert "square-off" in fh.read()


def test_no_orders_when_market_closed(settings, market):
    eng, _, broker = build(settings, market)
    tick(eng, market, 8, 0)
    assert broker.orders == {}


def test_positions_survive_restart(settings, market):
    eng, _, broker = build(settings, market)
    tick(eng, market, 10, 0, 30)
    again = Engine(settings, market, broker, ["RELIANCE"])
    assert len(again.positions) == 1
    assert again.positions[0].stop_order_ids == eng.positions[0].stop_order_ids
    day = Journal(settings.state_dir, "paper").load_day(at(10, 0).date())
    assert day.trades == 1 and "intraday:RELIANCE" in day.traded_keys


def test_breakeven_trail_moves_broker_stop(settings, market):
    eng, inst, broker = build(settings, market)
    tick(eng, market, 10, 0, 30)
    pos = eng.positions[0]
    r = pos.plan.signal.risk_per_unit
    from autotrader.models import Candle
    later = orb_candles() + [Candle(at(10, 0), 1010, 1020, 1009, pos.plan.signal.entry + r + 1, 6000)]
    market.candle_data[("RELIANCE", "5minute")] = later
    market.prices[inst.key] = pos.plan.signal.entry + r + 1
    tick(eng, market, 10, 6)
    assert pos.stop == pytest.approx(pos.plan.signal.entry, abs=0.05)
    assert broker.orders[pos.stop_order_ids[0]].trigger == pytest.approx(pos.stop)
