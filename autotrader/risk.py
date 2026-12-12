"""Position sizing and the hard limits that protect the account."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

from .config import Settings
from .costs import round_trip_cost
from .models import Instrument, Leg, Position, Product, Side, Signal, TradePlan


@dataclass
class DayState:
    day: date
    realized_pnl: float = 0.0
    trades: int = 0
    consecutive_losses: int = 0
    halted_reason: str = ""
    traded_keys: set[str] = field(default_factory=set)  # "strategy:symbol" entered today


class RiskManager:
    def __init__(self, settings: Settings):
        self.s = settings

    # --- sizing ------------------------------------------------------------
    def size_equity(self, signal: Signal, inst: Instrument) -> TradePlan | None:
        """Shares so that hitting the stop loses at most RISK_PER_TRADE (costs included)."""
        if signal.product is Product.CNC and signal.side is Side.SELL:
            return None  # cannot short in delivery
        per_unit = signal.risk_per_unit
        if per_unit <= 0:
            return None
        margin_factor = 0.2 if signal.product is Product.MIS else 1.0
        qty = math.floor(self.s.risk_per_trade / per_unit)
        qty = min(qty, math.floor(self.s.max_capital_per_trade / (signal.entry * margin_factor)))
        while qty > 0:
            max_loss = per_unit * qty + self._equity_cost(signal, qty)
            if max_loss <= self.s.risk_per_trade:
                break
            qty -= 1
        if qty < 1:
            return None
        leg = Leg(inst, signal.side, qty, signal.entry)
        return TradePlan(signal, [leg], signal.stop, signal.target, max_loss)

    def _equity_cost(self, signal: Signal, qty: int) -> float:
        entry_val = signal.entry * qty
        stop_val = signal.stop * qty
        buy, sell = (entry_val, stop_val) if signal.side is Side.BUY else (stop_val, entry_val)
        return round_trip_cost(buy, sell, signal.product, is_option=False)

    def size_option_buy(
        self, signal: Signal, inst: Instrument, premium: float, stop_premium: float,
        target_premium: float,
    ) -> TradePlan | None:
        per_lot = (premium - stop_premium) * inst.lot_size
        if per_lot <= 0 or premium <= 0:
            return None
        lots = math.floor(self.s.risk_per_trade / per_lot)
        lots = min(lots, math.floor(self.s.max_capital_per_trade / (premium * inst.lot_size)))
        while lots > 0:
            qty = lots * inst.lot_size
            cost = round_trip_cost(premium * qty, stop_premium * qty, signal.product, True)
            max_loss = per_lot * lots + cost
            if max_loss <= self.s.risk_per_trade:
                break
            lots -= 1
        if lots < 1:
            return None
        qty = lots * inst.lot_size
        return TradePlan(signal, [Leg(inst, Side.BUY, qty, premium)], stop_premium, target_premium,
                         max_loss, margin_needed=premium * qty)

    def size_spread(
        self, signal: Signal, short: Instrument, long: Instrument, short_prem: float,
        long_prem: float, stop_value: float, target_value: float,
    ) -> TradePlan | None:
        """Credit spread. stop/target are the net spread value (short - long premium)."""
        credit = short_prem - long_prem
        width = abs(short.strike - long.strike)
        if credit <= 0 or width <= 0 or short.lot_size != long.lot_size:
            return None
        lot = short.lot_size
        stop_loss_per_lot = (stop_value - credit) * lot
        worst_per_lot = (width - credit) * lot
        if stop_loss_per_lot <= 0:
            return None
        lots = math.floor(self.s.risk_per_trade / stop_loss_per_lot)
        # Gaps can jump past the stop, so the worst case must fit the daily limit too.
        lots = min(lots, math.floor(self.s.daily_loss_limit / worst_per_lot))
        lots = min(lots, math.floor(self.s.max_capital_per_trade / (width * lot)))
        while lots > 0:
            qty = lots * lot
            cost = 2 * round_trip_cost(long_prem * qty, short_prem * qty, signal.product, True)
            if stop_loss_per_lot * lots + cost <= self.s.risk_per_trade:
                break
            lots -= 1
        if lots < 1:
            return None
        qty = lots * lot
        legs = [Leg(long, Side.BUY, qty, long_prem), Leg(short, Side.SELL, qty, short_prem)]
        return TradePlan(signal, legs, stop_value, target_value, worst_per_lot * lots,
                         margin_needed=width * qty, is_spread=True)

    # --- approval ----------------------------------------------------------
    def approve(
        self,
        plan: TradePlan,
        state: DayState,
        open_positions: list[Position],
        unrealized_pnl: float,
        available_margin: float,
        required_margin: float,
    ) -> list[str]:
        errs = []
        sig = plan.signal
        if state.halted_reason:
            errs.append(f"trading halted: {state.halted_reason}")
        if state.trades >= self.s.max_trades_per_day:
            errs.append(f"max {self.s.max_trades_per_day} trades per day reached")
        if len(open_positions) >= self.s.max_open_positions:
            errs.append(f"max {self.s.max_open_positions} open positions reached")
        if any(p.plan.signal.symbol == sig.symbol for p in open_positions):
            errs.append(f"already holding a position in {sig.symbol}")
        if f"{sig.strategy}:{sig.symbol}" in state.traded_keys:
            errs.append(f"{sig.strategy} already traded {sig.symbol} today")
        if state.consecutive_losses >= self.s.max_consecutive_losses:
            errs.append(f"{state.consecutive_losses} losses in a row, pausing for the day")
        planned_loss = plan.max_loss if not plan.is_spread else self._spread_stop_loss(plan)
        if planned_loss > self.s.risk_per_trade + 1e-6:
            errs.append(f"risk Rs {planned_loss:.0f} above per-trade limit Rs {self.s.risk_per_trade:.0f}")
        budget_left = self.s.daily_loss_limit + state.realized_pnl + min(unrealized_pnl, 0)
        open_risk = sum(p.plan.max_loss for p in open_positions)
        if plan.max_loss + open_risk > budget_left:
            errs.append(
                f"worst case Rs {plan.max_loss + open_risk:.0f} would exceed today's remaining "
                f"loss budget Rs {budget_left:.0f}"
            )
        if required_margin > available_margin:
            errs.append(f"needs margin Rs {required_margin:.0f}, only Rs {available_margin:.0f} free")
        if required_margin > self.s.max_capital_per_trade:
            errs.append(
                f"needs margin Rs {required_margin:.0f}, above per-trade cap "
                f"Rs {self.s.max_capital_per_trade:.0f}"
            )
        if any(l.instrument.is_option for l in plan.legs) and sig.product is Product.CNC:
            errs.append("options cannot use CNC")
        return errs

    @staticmethod
    def _spread_stop_loss(plan: TradePlan) -> float:
        long_leg, short_leg = plan.legs
        credit = short_leg.price - long_leg.price
        return (plan.stop - credit) * short_leg.quantity

    # --- daily kill switch -------------------------------------------------
    def check_daily_limit(self, state: DayState, unrealized_pnl: float) -> str | None:
        total = state.realized_pnl + unrealized_pnl
        if total <= -self.s.daily_loss_limit:
            return f"daily loss Rs {-total:.0f} hit the {self.s.daily_loss_limit_pct}% limit"
        return None

    def record_close(self, state: DayState, pnl: float) -> None:
        state.realized_pnl += pnl
        state.consecutive_losses = state.consecutive_losses + 1 if pnl < 0 else 0
