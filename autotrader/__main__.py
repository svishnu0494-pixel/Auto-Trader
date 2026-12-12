"""Command line: python -m autotrader <command>

  login             Log in to Zerodha (needed once per day)
  check             Validate settings, the Nifty 50 list and instruments
  run               Start trading (paper unless live mode is fully confirmed)
  status            Show open positions and today's P&L state
  update-universe   Download the current Nifty 50 list from niftyindices.com
"""
from __future__ import annotations

import argparse
import logging
import os
import sys

from .config import LIVE_CONFIRM_PHRASE, load_settings
from .journal import Journal
from .market_hours import now_ist
from .universe import load_universe, staleness_warning, update_universe


def _setup_logging(mode: str) -> None:
    os.makedirs("logs", exist_ok=True)
    fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    logging.basicConfig(
        level=logging.INFO,
        format=fmt,
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(os.path.join("logs", f"{mode}-{now_ist().date()}.log")),
        ],
    )


def _build(settings):
    from .brokers.paper import PaperBroker
    from .brokers.zerodha import ZerodhaBroker, ZerodhaMarketData, connect

    kite = connect(settings.kite_api_key)
    market = ZerodhaMarketData(kite)
    if settings.is_live:
        broker = ZerodhaBroker(kite)
    else:
        broker = PaperBroker(market, settings.capital)
    return market, broker


def cmd_login(settings, args) -> None:
    from .brokers.zerodha import create_session, login_url

    if not settings.kite_api_key:
        sys.exit("Set KITE_API_KEY and KITE_API_SECRET in .env first.")
    print("1. Open this URL and log in:\n  ", login_url(settings.kite_api_key))
    print("2. After login you are redirected; copy the request_token value from that URL.")
    token = input("request_token: ").strip()
    create_session(settings.kite_api_key, settings.kite_api_secret, token)
    print("Logged in. The session is valid until early tomorrow morning.")


def cmd_check(settings, args) -> None:
    symbols, as_of = load_universe(settings.universe_file)
    print(f"Mode: {settings.mode.upper()}")
    print(f"Capital Rs {settings.capital:,.0f} | risk per trade Rs {settings.risk_per_trade:,.0f} "
          f"| daily loss limit Rs {settings.daily_loss_limit:,.0f}")
    print(f"Strategies: {', '.join(settings.strategies)} | options mode: {settings.options_mode}")
    print(f"Nifty 50 list: {len(symbols)} symbols, as of {as_of}")
    warn = staleness_warning(as_of, now_ist().date())
    if warn:
        print("WARNING:", warn)
    if not settings.kite_api_key:
        print("Kite API key not set; skipping instrument check.")
        return
    market, _ = _build(settings)
    nse = {i.tradingsymbol for i in market.instruments("NSE") if i.instrument_type == "EQ"}
    missing = sorted(set(symbols) - nse)
    print("All symbols found on NSE." if not missing else f"NOT FOUND on NSE: {missing}")


def cmd_run(settings, args) -> None:
    from .engine import Engine

    _setup_logging(settings.mode)
    log = logging.getLogger("autotrader")
    symbols, as_of = load_universe(settings.universe_file)
    warn = staleness_warning(as_of, now_ist().date())
    if warn:
        log.warning(warn)
    if settings.is_live:
        log.warning("LIVE MODE: real orders will be placed on Zerodha with up to Rs %.0f capital.",
                    settings.capital)
    else:
        log.info("Paper mode. For live trading set TRADING_MODE=live and LIVE_CONFIRM=%r",
                 LIVE_CONFIRM_PHRASE)
    market, broker = _build(settings)
    Engine(settings, market, broker, symbols).run_forever(args.poll)


def cmd_status(settings, args) -> None:
    j = Journal(settings.state_dir, settings.mode)
    day = j.load_day(now_ist().date())
    print(f"[{settings.mode.upper()}] {day.day}: realized P&L Rs {day.realized_pnl:.2f}, "
          f"{day.trades} trades, halted: {day.halted_reason or 'no'}")
    for p in j.load_positions():
        s = p.plan.signal
        legs = ", ".join(f"{l.side.value} {l.quantity} {l.instrument.tradingsymbol}" for l in p.plan.legs)
        print(f"  {s.strategy:<10} {legs} | entry {p.entry_prices} stop {p.stop:.2f} "
              f"target {p.target:.2f} | since {p.opened_at:%Y-%m-%d %H:%M}")


def cmd_update_universe(settings, args) -> None:
    symbols = update_universe(settings.universe_file, now_ist().date())
    print(f"Saved {len(symbols)} symbols to {settings.universe_file}")


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="autotrader")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login")
    sub.add_parser("check")
    run = sub.add_parser("run")
    run.add_argument("--poll", type=int, default=15, help="seconds between cycles")
    sub.add_parser("status")
    sub.add_parser("update-universe")
    args = parser.parse_args(argv)
    settings = load_settings()
    {
        "login": cmd_login,
        "check": cmd_check,
        "run": cmd_run,
        "status": cmd_status,
        "update-universe": cmd_update_universe,
    }[args.cmd](settings, args)


if __name__ == "__main__":
    main()
