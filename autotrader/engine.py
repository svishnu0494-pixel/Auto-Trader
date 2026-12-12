"""The trading loop: watch positions, enforce limits, look for new trades."""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timedelta

from .brokers.base import Broker, BrokerError, MarketData
from .config import Settings
from .costs import round_trip_cost
from .execution import Executor
from .journal import Journal
from .market_hours import (
    in_entry_window,
    is_market_open,
    is_trading_day,
    now_ist,
    past_square_off,
    to_ist,
)
from .models import Candle, Instrument, Position, Product, Side, Signal
from .options import build_option_plan
from .risk import RiskManager
from .strategies import REGISTRY, Strategy
from .universe import NIFTY_INDEX
from .verify import verify_plan

log = logging.getLogger(__name__)

INTERVAL_MINUTES = {"minute": 1, "5minute": 5, "15minute": 15, "day": 5}


class Engine:
    def __init__(self, settings: Settings, market: MarketData, broker: Broker,
                 universe: list[str], journal: Journal | None = None,
                 strategies: list[Strategy] | None = None, executor: Executor | None = None):
        self.s = settings
        self.market = market
        self.broker = broker
        self.universe = set(universe)
        self.journal = journal or Journal(settings.state_dir, settings.mode)
        self.strategies = strategies or [REGISTRY[n]() for n in settings.strategies]
        self.by_name = {st.name: st for st in self.strategies}
        self.executor = executor or Executor(broker)
        self.risk = RiskManager(settings)
        self.positions: list[Position] = self.journal.load_positions()
        self.state = self.journal.load_day(now_ist().date())
        self._candle_cache: dict[tuple[str, str], tuple[str, list[Candle]]] = {}
        self._equities: dict[str, Instrument] = {}
        self._index: Instrument | None = None
        self._nfo: list[Instrument] | None = None

    # --- instruments and data ---------------------------------------------
    def _load_instruments(self) -> None:
        if self._equities:
            return
        for inst in self.market.instruments("NSE"):
            if inst.instrument_type == "EQ" and inst.tradingsymbol in self.universe:
                self._equities[inst.tradingsymbol] = inst
            elif inst.tradingsymbol == NIFTY_INDEX:
                self._index = inst
        missing = self.universe - set(self._equities)
        if missing:
            log.warning("Not found on NSE (check the Nifty 50 list): %s", sorted(missing))

    def _nfo_instruments(self) -> list[Instrument]:
        if self._nfo is None:
            self._nfo = self.market.instruments("NFO")
        return self._nfo

    def _instrument_for(self, symbol: str) -> Instrument | None:
        return self._index if symbol == NIFTY_INDEX else self._equities.get(symbol)

    def _candles(self, strategy: Strategy, symbol: str, now: datetime) -> list[Candle]:
        inst = self._instrument_for(symbol)
        if inst is None:
            return []
        minutes = INTERVAL_MINUTES.get(strategy.interval, 5)
        bucket = to_ist(now).replace(second=0, microsecond=0)
        bucket = bucket - timedelta(minutes=bucket.minute % minutes)
        key = (symbol, strategy.interval)
        cached = self._candle_cache.get(key)
        if cached and cached[0] == bucket.isoformat():
            return cached[1]
        candles = self.market.candles(inst, strategy.interval, now - strategy.lookback, now)
        if strategy.interval != "day" and candles:
            # Drop the candle that is still forming.
            if to_ist(candles[-1].ts) + timedelta(minutes=minutes) > to_ist(now):
                candles = candles[:-1]
        self._candle_cache[key] = (bucket.isoformat(), candles)
        return candles

    def _leg_prices(self, pos: Position) -> list[float] | None:
        quotes = self.market.quotes([l.instrument for l in pos.plan.legs])
        prices = []
        for leg in pos.plan.legs:
            q = quotes.get(leg.instrument.key)
            if q is None or q.last_price <= 0:
                return None
            prices.append(q.last_price)
        return prices

    def _open(self) -> list[Position]:
        return [p for p in self.positions if not p.closed]

    def _unrealized(self) -> float:
        total = 0.0
        for p in self._open():
            prices = self._leg_prices(p)
            if prices:
                total += p.pnl(prices)
        return total

    # --- closing -----------------------------------------------------------
    def _costs(self, p: Position) -> float:
        total = 0.0
        for leg, entry, exit_ in zip(p.plan.legs, p.entry_prices, p.exit_prices):
            a, b = entry * leg.quantity, exit_ * leg.quantity
            buy, sell = (a, b) if leg.side is Side.BUY else (b, a)
            total += round_trip_cost(buy, sell, p.product, leg.instrument.is_option)
        return total

    def _book_close(self, p: Position) -> None:
        pnl = p.pnl(p.exit_prices) - self._costs(p)
        self.risk.record_close(self.state, pnl)
        self.journal.log_trade(p, pnl)
        log.info("CLOSED %s %s %s: %s, P&L Rs %.2f (after est. charges)", p.strategy,
                 p.plan.signal.symbol, p.plan.signal.side.value, p.exit_reason, pnl)

    def _close(self, p: Position, reason: str, now: datetime) -> None:
        if self.executor.close(p, reason, now):
            self._book_close(p)
        else:
            log.error("Could not fully close %s. Will retry next cycle. CHECK KITE.", p.plan.signal.symbol)

    def _sync_closed(self, now: datetime) -> None:
        for p in self._open():
            try:
                hit, prices = self.executor.protection_filled(p)
            except BrokerError as e:
                log.warning("Could not check stop for %s: %s", p.plan.signal.symbol, e)
                continue
            if hit:
                p.closed, p.exit_prices, p.closed_at = True, prices, now
                p.exit_reason = "stop-loss or target order filled"
                self._book_close(p)

    # --- managing open positions -------------------------------------------
    def _manage(self, now: datetime) -> None:
        for p in self._open():
            prices = self._leg_prices(p)
            if prices is None:
                continue
            strat = self.by_name.get(p.strategy)
            max_hold = strat.max_hold if strat else timedelta(days=1)
            if to_ist(now) - to_ist(p.opened_at) > max_hold:
                self._close(p, "max holding time reached", now)
                continue
            if p.plan.is_spread:
                long_now, short_now = prices
                net = short_now - long_now
                if net >= p.stop:
                    self._close(p, "spread stop-loss", now)
                elif net <= p.target:
                    self._close(p, "spread target", now)
                continue
            if p.product is Product.CNC:
                self._trail(p, strat, now)
                continue  # GTT at the broker handles stop and target
            price = prices[0]
            leg = p.plan.legs[0]
            hit_target = price >= p.target if leg.side is Side.BUY else price <= p.target
            if hit_target:
                self._close(p, "target reached", now)
                continue
            self._trail(p, strat, now)

    def _trail(self, p: Position, strat: Strategy | None, now: datetime) -> None:
        leg = p.plan.legs[0]
        new_stop = None
        if leg.instrument.is_option:
            prices = self._leg_prices(p)
            entry = p.entry_prices[0]
            if prices and p.stop < entry and prices[0] >= entry + (entry - p.plan.stop):
                new_stop = entry  # 1R in profit: stop to break-even
        elif strat is not None:
            new_stop = strat.trail_stop(p, self._candles(strat, p.plan.signal.symbol, now))
        if new_stop is None:
            return
        better = new_stop > p.stop if leg.side is Side.BUY else new_stop < p.stop
        if not better:
            return
        try:
            self.executor.move_stop(p, new_stop)
            log.info("Moved stop for %s to %.2f", p.plan.signal.symbol, p.stop)
        except BrokerError as e:
            log.warning("Could not move stop for %s: %s", p.plan.signal.symbol, e)

    # --- new trades --------------------------------------------------------
    def _try_trade(self, sig: Signal, now: datetime) -> bool:
        if sig.symbol == NIFTY_INDEX:
            spot_q = self.market.quotes([self._index]).get(self._index.key) if self._index else None
            if spot_q is None:
                return False
            plan, why = build_option_plan(sig, spot_q.last_price, self._nfo_instruments(),
                                          self.market.quotes, self.risk, self.s.options_mode,
                                          to_ist(now).date())
        else:
            inst = self._equities.get(sig.symbol)
            plan = self.risk.size_equity(sig, inst) if inst else None
            why = "stop too wide for the per-trade risk limit" if inst else "instrument not found"
        if plan is None:
            log.info("SKIP %s %s: %s", sig.strategy, sig.symbol, why)
            return False
        quotes = self.market.quotes([l.instrument for l in plan.legs])
        errs = verify_plan(plan, quotes, now, self.universe)
        if not errs and not plan.is_spread:
            # Re-anchor on the live price, keeping the same stop and target distances.
            leg = plan.legs[0]
            delta = quotes[leg.instrument.key].last_price - leg.price
            leg.price += delta
            plan.stop += delta
            plan.target += delta
        try:
            margin = self.broker.required_margin(plan.legs, sig.product)
            available = self.broker.available_margin()
        except BrokerError as e:
            errs.append(f"margin check failed: {e}")
            margin, available = float("inf"), 0.0
        errs += self.risk.approve(plan, self.state, self._open(), self._unrealized(), available, margin)
        if errs:
            log.info("SKIP %s %s %s: %s", sig.strategy, sig.symbol, sig.side.value, "; ".join(errs))
            return False
        log.info("ENTER %s %s %s (%s). Max loss Rs %.0f", sig.strategy, sig.symbol, sig.side.value,
                 sig.reason, plan.max_loss)
        pos = self.executor.open(plan, now)
        self.state.traded_keys.add(f"{sig.strategy}:{sig.symbol}")
        if pos is None:
            return False
        self.positions.append(pos)
        self.state.trades += 1
        self._save()
        return True

    def _scan(self, now: datetime) -> None:
        for strat in self.strategies:
            if not in_entry_window(strat.name, now):
                continue
            symbols = [NIFTY_INDEX] if strat.uses_index else sorted(self._equities)
            for symbol in symbols:
                if len(self._open()) >= self.s.max_open_positions or self.state.halted_reason:
                    return
                if f"{strat.name}:{symbol}" in self.state.traded_keys:
                    continue
                if any(p.plan.signal.symbol == symbol for p in self._open()):
                    continue
                try:
                    sig = strat.evaluate(symbol, self._candles(strat, symbol, now), now)
                    if sig:
                        self._try_trade(sig, now)
                except BrokerError as e:
                    log.warning("%s %s: %s", strat.name, symbol, e)

    # --- the cycle ---------------------------------------------------------
    def _save(self) -> None:
        self.journal.save_positions(self.positions)
        self.journal.save_day(self.state)
        self.positions = self._open()

    def _halt(self, reason: str, now: datetime) -> None:
        if not self.state.halted_reason:
            self.state.halted_reason = reason
            log.error("TRADING HALTED: %s. Closing intraday and option positions.", reason)
        for p in self._open():
            if p.product is not Product.CNC:
                self._close(p, f"halted: {reason}", now)

    def run_cycle(self, now: datetime | None = None) -> None:
        now = to_ist(now or now_ist())
        if self.state.day != now.date():
            self.state = self.journal.load_day(now.date())
        self._load_instruments()
        self.broker.process(now)
        self._sync_closed(now)

        if not is_market_open(now):
            self._save()
            return  # orders can only go out while the market is open

        if os.path.exists(self.s.kill_switch_file):
            self._halt(f"manual stop file '{self.s.kill_switch_file}' found", now)
        reason = self.risk.check_daily_limit(self.state, self._unrealized())
        if reason:
            self._halt(reason, now)

        if past_square_off(now):
            for p in self._open():
                if p.product is not Product.CNC:
                    self._close(p, "end-of-day square-off", now)

        self._manage(now)
        if not self.state.halted_reason:
            self._scan(now)
        self._save()

    def run_forever(self, poll_seconds: int = 15) -> None:
        log.info("Starting in %s mode with strategies %s", self.s.mode.upper(),
                 ", ".join(st.name for st in self.strategies))
        errors = 0
        while True:
            now = now_ist()
            t = now.time()
            active = is_trading_day(now.date()) and (9, 14) <= (t.hour, t.minute) <= (15, 31)
            if not active:
                time.sleep(60)
                continue
            try:
                self.run_cycle(now)
                errors = 0
            except Exception:  # keep running; stops already sit at the broker
                errors += 1
                log.exception("Cycle failed (%d in a row)", errors)
                if errors >= 5 and not self.state.halted_reason:
                    self.state.halted_reason = "5 errors in a row"
                    self.journal.save_day(self.state)
            time.sleep(poll_seconds)
