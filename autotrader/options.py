"""Turns an index signal into a NIFTY option trade (bought option or hedged credit spread)."""
from __future__ import annotations

from datetime import date
from typing import Callable

from .models import Instrument, Quote, Side, Signal, TradePlan
from .risk import RiskManager
from .universe import NIFTY_OPTION_NAME
from .verify import round_to_tick

ATM_DELTA = 0.5
MAX_PREMIUM_LOSS = 0.40  # never risk more than 40% of the premium on a bought option
SPREAD_WIDTH_STEPS = 1


def nifty_options(instruments: list[Instrument]) -> list[Instrument]:
    return [i for i in instruments if i.name == NIFTY_OPTION_NAME and i.segment == "NFO-OPT"]


def nearest_expiry(options: list[Instrument], today: date) -> date | None:
    """Nearest expiry that is not today (expiry-day options move too violently)."""
    future = sorted({o.expiry for o in options if o.expiry and o.expiry > today})
    return future[0] if future else None


def strike_step(chain: list[Instrument]) -> float:
    strikes = sorted({o.strike for o in chain})
    diffs = [b - a for a, b in zip(strikes, strikes[1:]) if b > a]
    return min(diffs) if diffs else 50.0


def find(chain: list[Instrument], strike: float, opt_type: str) -> Instrument | None:
    for o in chain:
        if abs(o.strike - strike) < 1e-6 and o.instrument_type == opt_type:
            return o
    return None


def build_option_plan(
    signal: Signal,
    spot: float,
    instruments: list[Instrument],
    get_quotes: Callable[[list[Instrument]], dict[str, Quote]],
    risk: RiskManager,
    mode: str,
    today: date,
) -> tuple[TradePlan | None, str]:
    """Returns (plan, reason). plan is None when no sensible, affordable contract exists.

    mode "both" tries buying first and falls back to a hedged credit spread.
    """
    if mode == "both":
        plan, why_buy = build_option_plan(signal, spot, instruments, get_quotes, risk, "buy", today)
        if plan is not None:
            return plan, why_buy
        plan, why_spread = build_option_plan(signal, spot, instruments, get_quotes, risk,
                                             "spreads", today)
        return plan, why_spread if plan is not None else f"buy: {why_buy}; spread: {why_spread}"
    opts = nifty_options(instruments)
    expiry = nearest_expiry(opts, today)
    if expiry is None:
        return None, "no NIFTY option expiry found"
    chain = [o for o in opts if o.expiry == expiry]
    step = strike_step(chain)
    atm = round(spot / step) * step
    bullish = signal.side is Side.BUY

    if mode == "buy":
        inst = find(chain, atm, "CE" if bullish else "PE")
        if inst is None:
            return None, f"ATM option {atm} not found"
        q = get_quotes([inst]).get(inst.key)
        if q is None or q.last_price <= 0:
            return None, f"no price for {inst.tradingsymbol}"
        prem = q.last_price
        move_to_stop = signal.risk_per_unit * ATM_DELTA
        stop_prem = max(prem - move_to_stop, prem * (1 - MAX_PREMIUM_LOSS))
        target_prem = prem + abs(signal.target - signal.entry) * ATM_DELTA
        stop_prem = round_to_tick(stop_prem, inst.tick_size, Side.BUY)
        target_prem = round_to_tick(target_prem, inst.tick_size, Side.SELL)
        plan = risk.size_option_buy(signal, inst, prem, stop_prem, target_prem)
        if plan is None:
            loss_per_lot = (prem - stop_prem) * inst.lot_size
            return None, (
                f"one lot of {inst.tradingsymbol} risks about Rs {loss_per_lot:.0f} "
                f"(premium Rs {prem * inst.lot_size:.0f}); per-trade limit is Rs {risk.s.risk_per_trade:.0f}"
            )
        return plan, "ok"

    # Credit spread: bullish -> bull put spread, bearish -> bear call spread.
    opt_type = "PE" if bullish else "CE"
    direction = -1 if bullish else 1  # move away from the money
    short_strike = atm + direction * step
    long_strike = short_strike + direction * SPREAD_WIDTH_STEPS * step
    short, long = find(chain, short_strike, opt_type), find(chain, long_strike, opt_type)
    if short is None or long is None:
        return None, "spread strikes not found"
    qs = get_quotes([short, long])
    qshort, qlong = qs.get(short.key), qs.get(long.key)
    if not qshort or not qlong or qshort.last_price <= 0 or qlong.last_price <= 0:
        return None, "no prices for spread legs"
    credit = qshort.last_price - qlong.last_price
    width = abs(short_strike - long_strike)
    if credit <= 0:
        return None, "spread has no credit"
    stop_value = min(credit * 2, credit + 0.5 * (width - credit))
    target_value = credit * 0.5
    plan = risk.size_spread(signal, short, long, qshort.last_price, qlong.last_price,
                            stop_value, target_value)
    if plan is None:
        per_lot = (stop_value - credit) * short.lot_size
        worst = (width - credit) * short.lot_size
        return None, (
            f"one spread lot risks Rs {per_lot:.0f} at the stop (worst case Rs {worst:.0f}); "
            f"per-trade limit is Rs {risk.s.risk_per_trade:.0f}"
        )
    return plan, "ok"
