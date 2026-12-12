from datetime import timedelta

from autotrader.models import Leg, Position, Product, Side, Signal, TradePlan
from autotrader.options import build_option_plan
from autotrader.risk import DayState, RiskManager
from autotrader.verify import check_plan_shape, round_to_tick, verify_plan

from .conftest import DAY, at, eq, opt

UNIVERSE = {"RELIANCE", "INFY"}


def sig(side=Side.BUY, entry=1000.0, stop=995.0, target=1010.0, product=Product.MIS,
        strategy="intraday", symbol="RELIANCE"):
    return Signal(strategy, symbol, side, entry, stop, target, product, "test")


def test_equity_sizing_respects_risk(settings):
    plan = RiskManager(settings).size_equity(sig(), eq("RELIANCE"))
    # Rs 200 risk / Rs 5 stop = 40 shares minus room for charges
    assert plan is not None and 30 <= plan.legs[0].quantity <= 40
    assert plan.max_loss <= settings.risk_per_trade


def test_equity_sizing_capped_by_capital(settings):
    # Tiny stop would allow 2000 shares, but MIS margin cap is Rs 6000 / (0.2 * 1000) = 30
    plan = RiskManager(settings).size_equity(sig(stop=999.9, target=1000.3), eq("RELIANCE"))
    assert plan.legs[0].quantity <= 30


def test_no_short_selling_in_delivery(settings):
    s = sig(side=Side.SELL, stop=1010, target=980, product=Product.CNC, strategy="swing")
    assert RiskManager(settings).size_equity(s, eq("RELIANCE")) is None


def test_option_buy_too_big_for_10k(settings, market):
    expiry = DAY + timedelta(days=6)
    for k in (25900, 25950, 26000, 26050, 26100):
        for t in ("CE", "PE"):
            market.add(opt(k, t, expiry), 120.0)
    s = sig(entry=26000, stop=25960, target=26080, symbol="NIFTY 50", strategy="options")
    plan, why = build_option_plan(s, 26003, market.instruments("NFO"), market.quotes,
                                  RiskManager(settings), "buy", DAY)
    assert plan is None and "per-trade limit" in why


def test_option_buy_fits_bigger_account(settings, market):
    from dataclasses import replace
    big = replace(settings, capital=200_000)
    expiry = DAY + timedelta(days=6)
    for k in (25950, 26000, 26050):
        market.add(opt(k, "CE", expiry), 120.0)
    s = sig(entry=26000, stop=25960, target=26080, symbol="NIFTY 50", strategy="options")
    plan, why = build_option_plan(s, 26010, market.instruments("NFO"), market.quotes,
                                  RiskManager(big), "buy", DAY)
    assert plan is not None, why
    leg = plan.legs[0]
    assert leg.instrument.strike == 26000 and leg.instrument.instrument_type == "CE"
    assert leg.quantity % 65 == 0 and plan.stop < 120 < plan.target


def test_spread_is_hedged_and_skips_expiry_day(settings, market):
    from dataclasses import replace
    big = replace(settings, capital=500_000)
    today_exp, next_exp = DAY, DAY + timedelta(days=7)
    for exp in (today_exp, next_exp):
        for k in range(25800, 26201, 50):
            market.add(opt(k, "PE", exp, token=k * 100 + exp.day), max(5.0, (k - 26000) * 0.6 + 60))
    s = sig(entry=26000, stop=25960, target=26080, symbol="NIFTY 50", strategy="options")
    plan, why = build_option_plan(s, 26000, market.instruments("NFO"), market.quotes,
                                  RiskManager(big), "spreads", DAY)
    assert plan is not None, why
    long_leg, short_leg = plan.legs
    assert long_leg.side is Side.BUY and short_leg.side is Side.SELL
    assert long_leg.instrument.expiry == next_exp
    assert long_leg.instrument.strike < short_leg.instrument.strike  # bull put spread
    assert check_plan_shape(plan) == []


def test_naked_short_option_blocked():
    o = opt(26000, "CE", DAY + timedelta(days=5))
    plan = TradePlan(sig(symbol="NIFTY 50", entry=26000, stop=26040, target=25920, side=Side.SELL),
                     [Leg(o, Side.SELL, 65, 100)], 150, 50, 3000)
    assert any("naked" in e for e in check_plan_shape(plan))


def test_verify_passes_good_trade(settings, market):
    inst = eq("RELIANCE")
    market.add(inst, 1000.0)
    market.now = at(10, 0)
    plan = RiskManager(settings).size_equity(sig(), inst)
    assert verify_plan(plan, market.quotes([inst]), at(10, 0), UNIVERSE) == []


def test_verify_catches_problems(settings, market):
    inst = eq("RELIANCE")
    market.add(inst, 1000.0)
    plan = RiskManager(settings).size_equity(sig(), inst)
    # stale quote, outside entry window
    market.now = at(9, 0)
    errs = verify_plan(plan, market.quotes([inst]), at(15, 0), UNIVERSE)
    assert any("stale" in e for e in errs) and any("window" in e for e in errs)
    # wide spread and not in universe
    market.now, market.spread = at(10, 0), 0.01
    errs = verify_plan(plan, market.quotes([inst]), at(10, 0), {"INFY"})
    assert any("spread" in e for e in errs) and any("Nifty 50" in e for e in errs)
    # bad lot multiple
    plan.legs[0].instrument = opt(26000, "CE", DAY + timedelta(days=3))
    assert any("lot size" in e for e in check_plan_shape(plan))


def test_verify_rejects_low_reward_risk(settings):
    plan = RiskManager(settings).size_equity(sig(target=1002), eq("RELIANCE"))
    assert any("reward:risk" in e for e in check_plan_shape(plan))


def test_approve_limits(settings):
    rm = RiskManager(settings)
    plan = rm.size_equity(sig(), eq("RELIANCE"))
    st = DayState(DAY)
    assert rm.approve(plan, st, [], 0, 10_000, 2_000) == []
    # margin
    assert rm.approve(plan, st, [], 0, 1_000, 2_000)
    # daily loss budget nearly used
    st.realized_pnl = -400
    assert any("loss budget" in e for e in rm.approve(plan, st, [], 0, 10_000, 2_000))
    # too many positions / duplicates
    st = DayState(DAY)
    pos = Position("x", plan, at(10, 0), [1000], 995, 1010)
    errs = rm.approve(plan, st, [pos, pos], 0, 10_000, 2_000)
    assert any("open positions" in e for e in errs) and any("already holding" in e for e in errs)
    # halted
    st.halted_reason = "test"
    assert any("halted" in e for e in rm.approve(plan, st, [], 0, 10_000, 2_000))


def test_daily_limit(settings):
    rm = RiskManager(settings)
    st = DayState(DAY, realized_pnl=-300)
    assert rm.check_daily_limit(st, -150) is None
    assert rm.check_daily_limit(st, -250) is not None


def test_round_to_tick():
    assert round_to_tick(100.03, 0.05) == 100.05
    assert round_to_tick(100.03, 0.05, Side.SELL) == 100.0
    assert round_to_tick(100.01, 0.05, Side.BUY) == 100.05


def _chain(market, typ, expiry, price_fn):
    for k in range(25800, 26201, 50):
        market.add(opt(k, typ, expiry), price_fn(k))


def test_50k_option_buy_fits_with_tight_stop(settings, market):
    from dataclasses import replace
    s50 = replace(settings, capital=50_000)  # risk per trade Rs 1,000
    _chain(market, "CE", DAY + timedelta(days=6), lambda k: 120.0)
    # 25-point index stop -> ~12.5 premium points x 65 = Rs 812 + charges
    s = sig(entry=26000, stop=25975, target=26050, symbol="NIFTY 50", strategy="options")
    plan, why = build_option_plan(s, 26000, market.instruments("NFO"), market.quotes,
                                  RiskManager(s50), "buy", DAY)
    assert plan is not None, why
    assert plan.legs[0].quantity == 65 and plan.max_loss <= 1_000


def test_50k_option_buy_skips_wide_stop(settings, market):
    from dataclasses import replace
    s50 = replace(settings, capital=50_000)
    _chain(market, "CE", DAY + timedelta(days=6), lambda k: 120.0)
    s = sig(entry=26000, stop=25950, target=26100, symbol="NIFTY 50", strategy="options")
    plan, why = build_option_plan(s, 26000, market.instruments("NFO"), market.quotes,
                                  RiskManager(s50), "buy", DAY)
    assert plan is None and "per-trade limit" in why


def test_50k_spread_fits(settings, market):
    from dataclasses import replace
    s50 = replace(settings, capital=50_000)
    _chain(market, "PE", DAY + timedelta(days=6), lambda k: max(5.0, (k - 26000) * 0.6 + 60))
    s = sig(entry=26000, stop=25970, target=26060, symbol="NIFTY 50", strategy="options")
    plan, why = build_option_plan(s, 26000, market.instruments("NFO"), market.quotes,
                                  RiskManager(s50), "spreads", DAY)
    assert plan is not None, why
    long_leg, short_leg = plan.legs
    assert short_leg.instrument.strike - long_leg.instrument.strike == 50
    assert plan.max_loss <= s50.daily_loss_limit


def test_both_mode_falls_back_to_spread(settings, market):
    from dataclasses import replace
    s50 = replace(settings, capital=50_000)
    expiry = DAY + timedelta(days=6)
    _chain(market, "PE", expiry, lambda k: max(5.0, (k - 26000) * 0.6 + 60))
    _chain(market, "CE", expiry, lambda k: 120.0)
    # 50-point stop is too wide to buy a lot, so it should fall back to a spread
    s = sig(entry=26000, stop=25950, target=26100, symbol="NIFTY 50", strategy="options")
    plan, why = build_option_plan(s, 26000, market.instruments("NFO"), market.quotes,
                                  RiskManager(s50), "both", DAY)
    assert plan is not None and plan.is_spread, why
