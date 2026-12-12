"""Saves open positions, the day's risk state and a trade log, so a restart
never forgets a live position or resets the daily loss limit."""
from __future__ import annotations

import csv
import json
import os
from dataclasses import asdict
from datetime import date, datetime

from .models import Instrument, Leg, Position, Product, Side, Signal, TradePlan
from .risk import DayState


def _inst_from(d: dict) -> Instrument:
    d = dict(d)
    if d.get("expiry"):
        d["expiry"] = date.fromisoformat(d["expiry"])
    return Instrument(**d)


def _position_to_dict(p: Position) -> dict:
    def inst(i: Instrument) -> dict:
        d = asdict(i)
        d["expiry"] = i.expiry.isoformat() if i.expiry else None
        return d

    s = p.plan.signal
    return {
        "id": p.id,
        "opened_at": p.opened_at.isoformat(),
        "entry_prices": p.entry_prices,
        "stop": p.stop,
        "target": p.target,
        "stop_order_ids": p.stop_order_ids,
        "signal": {**asdict(s), "side": s.side.value, "product": s.product.value},
        "legs": [{"instrument": inst(l.instrument), "side": l.side.value, "quantity": l.quantity,
                  "price": l.price} for l in p.plan.legs],
        "plan": {"stop": p.plan.stop, "target": p.plan.target, "max_loss": p.plan.max_loss,
                 "margin_needed": p.plan.margin_needed, "is_spread": p.plan.is_spread},
    }


def _position_from_dict(d: dict) -> Position:
    sd = dict(d["signal"])
    sd["side"], sd["product"] = Side(sd["side"]), Product(sd["product"])
    signal = Signal(**sd)
    legs = [Leg(_inst_from(l["instrument"]), Side(l["side"]), l["quantity"], l["price"])
            for l in d["legs"]]
    plan = TradePlan(signal, legs, **d["plan"])
    return Position(
        id=d["id"], plan=plan, opened_at=datetime.fromisoformat(d["opened_at"]),
        entry_prices=d["entry_prices"], stop=d["stop"], target=d["target"],
        stop_order_ids=d["stop_order_ids"],
    )


class Journal:
    def __init__(self, state_dir: str, mode: str):
        self.dir = os.path.join(state_dir, mode)  # paper and live never share state
        os.makedirs(self.dir, exist_ok=True)
        self.positions_path = os.path.join(self.dir, "positions.json")
        self.day_path = os.path.join(self.dir, "day.json")
        self.trades_path = os.path.join(self.dir, "trades.csv")

    def _atomic_write(self, path: str, data) -> None:
        tmp = path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, path)

    def load_positions(self) -> list[Position]:
        if not os.path.exists(self.positions_path):
            return []
        with open(self.positions_path) as fh:
            return [_position_from_dict(d) for d in json.load(fh)]

    def save_positions(self, positions: list[Position]) -> None:
        self._atomic_write(self.positions_path, [_position_to_dict(p) for p in positions if not p.closed])

    def load_day(self, today: date) -> DayState:
        if os.path.exists(self.day_path):
            with open(self.day_path) as fh:
                d = json.load(fh)
            if d.get("day") == today.isoformat():
                return DayState(today, d["realized_pnl"], d["trades"], d["consecutive_losses"],
                                d["halted_reason"], set(d.get("traded_keys", [])))
        return DayState(today)

    def save_day(self, s: DayState) -> None:
        self._atomic_write(self.day_path, {
            "day": s.day.isoformat(), "realized_pnl": s.realized_pnl, "trades": s.trades,
            "consecutive_losses": s.consecutive_losses, "halted_reason": s.halted_reason,
            "traded_keys": sorted(s.traded_keys),
        })

    def log_trade(self, p: Position, pnl: float) -> None:
        new = not os.path.exists(self.trades_path)
        with open(self.trades_path, "a", newline="") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(["opened_at", "closed_at", "strategy", "symbol", "side", "instruments",
                            "quantity", "entry_prices", "exit_prices", "pnl", "exit_reason", "reason"])
            s = p.plan.signal
            w.writerow([
                p.opened_at.isoformat(), p.closed_at.isoformat() if p.closed_at else "",
                s.strategy, s.symbol, s.side.value,
                "|".join(l.instrument.tradingsymbol for l in p.plan.legs),
                "|".join(str(l.quantity) for l in p.plan.legs),
                "|".join(f"{x:.2f}" for x in p.entry_prices),
                "|".join(f"{x:.2f}" for x in p.exit_prices),
                f"{pnl:.2f}", p.exit_reason, s.reason,
            ])
