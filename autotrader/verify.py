"""Checks every trade must pass before any order is sent.

Each check returns a reason string when it fails. An empty list means the
trade may go ahead (subject to the risk manager).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from .market_hours import in_entry_window, to_ist
from .models import Instrument, Quote, Side, TradePlan
from .universe import NIFTY_INDEX, NIFTY_OPTION_NAME

MAX_QUOTE_AGE = timedelta(seconds=90)
MAX_SPREAD_PCT_EQUITY = 0.15
MAX_SPREAD_PCT_OPTION = 3.0
MIN_OPTION_PREMIUM = 5.0
MIN_OPTION_VOLUME = 5_000
MIN_EQUITY_VOLUME = 50_000  # shares traded so far today
CIRCUIT_BUFFER_PCT = 1.0  # stay away from the circuit limits
MAX_SIGNAL_DRIFT_PCT = 0.5  # price moved too far since the signal
MIN_REWARD_RISK = 1.5


def round_to_tick(price: float, tick: float, side: Side | None = None) -> float:
    """Round to the instrument's tick. Buys round up, sells round down when a side is given."""
    import math

    steps = price / tick
    if side is Side.BUY:
        steps = math.ceil(steps - 1e-9)
    elif side is Side.SELL:
        steps = math.floor(steps + 1e-9)
    else:
        steps = round(steps)
    return round(steps * tick, 2)


def check_instrument(inst: Instrument, universe: set[str], today: date) -> list[str]:
    errs = []
    if inst.is_option:
        if inst.exchange != "NFO" or inst.segment != "NFO-OPT":
            errs.append(f"{inst.tradingsymbol}: not an NFO option")
        if inst.name != NIFTY_OPTION_NAME and inst.name not in universe:
            errs.append(f"{inst.tradingsymbol}: underlying {inst.name} not in Nifty 50")
        if inst.expiry is None or inst.expiry <= today:
            errs.append(f"{inst.tradingsymbol}: expires today or already expired")
        if inst.strike <= 0:
            errs.append(f"{inst.tradingsymbol}: missing strike")
    else:
        if inst.exchange != "NSE" or inst.instrument_type != "EQ":
            errs.append(f"{inst.tradingsymbol}: not an NSE equity")
        if inst.tradingsymbol not in universe:
            errs.append(f"{inst.tradingsymbol}: not in Nifty 50 list")
    if inst.lot_size < 1:
        errs.append(f"{inst.tradingsymbol}: invalid lot size")
    if inst.tick_size <= 0:
        errs.append(f"{inst.tradingsymbol}: invalid tick size")
    return errs


def check_quote(inst: Instrument, q: Quote | None, now: datetime) -> list[str]:
    name = inst.tradingsymbol
    if q is None or q.last_price <= 0:
        return [f"{name}: no live price"]
    errs = []
    age = to_ist(now) - to_ist(q.timestamp)
    if age > MAX_QUOTE_AGE:
        errs.append(f"{name}: price is stale ({int(age.total_seconds())}s old)")
    max_spread = MAX_SPREAD_PCT_OPTION if inst.is_option else MAX_SPREAD_PCT_EQUITY
    if q.spread_pct > max_spread:
        errs.append(f"{name}: bid-ask spread too wide ({q.spread_pct:.2f}% > {max_spread}%)")
    if q.lower_circuit > 0 and q.upper_circuit > 0:
        buf = CIRCUIT_BUFFER_PCT / 100
        if q.last_price <= q.lower_circuit * (1 + buf) or q.last_price >= q.upper_circuit * (1 - buf):
            errs.append(f"{name}: too close to its circuit limit")
    if inst.is_option:
        if q.last_price < MIN_OPTION_PREMIUM:
            errs.append(f"{name}: premium below Rs {MIN_OPTION_PREMIUM}")
        if q.volume < MIN_OPTION_VOLUME:
            errs.append(f"{name}: too little volume today ({q.volume})")
    elif q.volume < MIN_EQUITY_VOLUME:
        errs.append(f"{name}: too little volume today ({q.volume})")
    return errs


def check_plan_shape(plan: TradePlan) -> list[str]:
    s = plan.signal
    errs = []
    if s.risk_per_unit <= 0:
        errs.append("stop-loss equals entry")
    if s.side is Side.BUY and not (s.stop < s.entry < s.target):
        errs.append("long trade needs stop < entry < target")
    if s.side is Side.SELL and not (s.target < s.entry < s.stop):
        errs.append("short trade needs target < entry < stop")
    if s.reward_risk < MIN_REWARD_RISK:
        errs.append(f"reward:risk {s.reward_risk:.2f} below {MIN_REWARD_RISK}")
    for leg in plan.legs:
        if leg.quantity <= 0 or leg.quantity % leg.instrument.lot_size:
            errs.append(
                f"{leg.instrument.tradingsymbol}: quantity {leg.quantity} not a multiple of lot "
                f"size {leg.instrument.lot_size}"
            )
    short_opts = [l for l in plan.legs if l.instrument.is_option and l.side is Side.SELL]
    long_opts = [l for l in plan.legs if l.instrument.is_option and l.side is Side.BUY]
    for short in short_opts:
        hedged = any(
            h.instrument.instrument_type == short.instrument.instrument_type
            and h.instrument.expiry == short.instrument.expiry
            and h.quantity >= short.quantity
            and (
                h.instrument.strike > short.instrument.strike
                if short.instrument.instrument_type == "CE"
                else h.instrument.strike < short.instrument.strike
            )
            for h in long_opts
        )
        if not hedged:
            errs.append(f"{short.instrument.tradingsymbol}: naked option selling is blocked")
    return errs


def verify_plan(
    plan: TradePlan,
    quotes: dict[str, Quote],
    now: datetime,
    universe: set[str],
) -> list[str]:
    errs: list[str] = []
    s = plan.signal
    if s.symbol != NIFTY_INDEX and s.symbol not in universe:
        errs.append(f"{s.symbol}: not in Nifty 50 list")
    if not in_entry_window(s.strategy, now):
        errs.append(f"outside the {s.strategy} entry window")
    errs += check_plan_shape(plan)
    today = to_ist(now).date()
    for leg in plan.legs:
        errs += check_instrument(leg.instrument, universe, today)
        q = quotes.get(leg.instrument.key)
        errs += check_quote(leg.instrument, q, now)
        if q and q.last_price > 0 and not plan.is_spread:
            drift = abs(q.last_price - leg.price) / leg.price * 100
            if drift > MAX_SIGNAL_DRIFT_PCT * (4 if leg.instrument.is_option else 1):
                errs.append(f"{leg.instrument.tradingsymbol}: price moved {drift:.2f}% since signal")
    return errs
