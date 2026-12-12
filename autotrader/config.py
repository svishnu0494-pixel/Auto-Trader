"""Settings, read from environment variables (or a .env file).

Live trading is OFF unless TRADING_MODE=live AND LIVE_CONFIRM holds the exact
confirmation phrase. Anything else runs in paper mode.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

LIVE_CONFIRM_PHRASE = "I ACCEPT REAL MONEY RISK"

ALL_STRATEGIES = ("scalping", "intraday", "swing", "positional", "options")


class ConfigError(ValueError):
    pass


def _f(env: dict, key: str, default: float) -> float:
    raw = env.get(key, "")
    try:
        return float(raw) if raw.strip() else default
    except ValueError as e:
        raise ConfigError(f"{key} must be a number, got {raw!r}") from e


def _i(env: dict, key: str, default: int) -> int:
    return int(_f(env, key, default))


@dataclass(frozen=True)
class Settings:
    mode: str = "paper"  # "paper" or "live"
    kite_api_key: str = ""
    kite_api_secret: str = ""
    capital: float = 50_000.0
    daily_loss_limit_pct: float = 5.0
    risk_per_trade_pct: float = 2.0
    max_capital_per_trade_pct: float = 60.0
    max_open_positions: int = 2
    max_trades_per_day: int = 10
    max_consecutive_losses: int = 3
    strategies: tuple[str, ...] = ALL_STRATEGIES
    options_mode: str = "both"  # "buy", "spreads" or "both"
    state_dir: str = "state"
    kill_switch_file: str = "STOP"
    universe_file: str = field(
        default_factory=lambda: os.path.join(os.path.dirname(__file__), "data", "nifty50.txt")
    )

    @property
    def is_live(self) -> bool:
        return self.mode == "live"

    @property
    def daily_loss_limit(self) -> float:
        return self.capital * self.daily_loss_limit_pct / 100

    @property
    def risk_per_trade(self) -> float:
        return self.capital * self.risk_per_trade_pct / 100

    @property
    def max_capital_per_trade(self) -> float:
        return self.capital * self.max_capital_per_trade_pct / 100

    def validate(self) -> None:
        if self.mode not in ("paper", "live"):
            raise ConfigError("TRADING_MODE must be 'paper' or 'live'")
        if self.capital <= 0:
            raise ConfigError("CAPITAL must be positive")
        if not 0 < self.daily_loss_limit_pct <= 20:
            raise ConfigError("DAILY_LOSS_LIMIT_PCT must be between 0 and 20")
        if not 0 < self.risk_per_trade_pct <= self.daily_loss_limit_pct:
            raise ConfigError("RISK_PER_TRADE_PCT must be >0 and not above DAILY_LOSS_LIMIT_PCT")
        if not 0 < self.max_capital_per_trade_pct <= 100:
            raise ConfigError("MAX_CAPITAL_PER_TRADE_PCT must be between 0 and 100")
        if self.max_open_positions < 1 or self.max_trades_per_day < 1:
            raise ConfigError("MAX_OPEN_POSITIONS and MAX_TRADES_PER_DAY must be at least 1")
        unknown = set(self.strategies) - set(ALL_STRATEGIES)
        if unknown:
            raise ConfigError(f"Unknown strategies: {sorted(unknown)}")
        if self.options_mode not in ("buy", "spreads", "both"):
            raise ConfigError("OPTIONS_MODE must be 'buy', 'spreads' or 'both'")
        if self.is_live and not (self.kite_api_key and self.kite_api_secret):
            raise ConfigError("Live mode needs KITE_API_KEY and KITE_API_SECRET")


def load_settings(env: dict | None = None) -> Settings:
    if env is None:
        try:
            from dotenv import load_dotenv

            load_dotenv()
        except ImportError:
            pass
        env = dict(os.environ)

    requested = env.get("TRADING_MODE", "paper").strip().lower() or "paper"
    confirmed = env.get("LIVE_CONFIRM", "").strip() == LIVE_CONFIRM_PHRASE
    mode = "live" if requested == "live" and confirmed else "paper"
    if requested == "live" and not confirmed:
        print(
            "TRADING_MODE=live was requested but LIVE_CONFIRM is not set to the exact phrase "
            f"{LIVE_CONFIRM_PHRASE!r}. Running in PAPER mode."
        )
    elif requested not in ("paper", "live"):
        raise ConfigError("TRADING_MODE must be 'paper' or 'live'")

    strategies = tuple(
        s.strip().lower() for s in env.get("STRATEGIES", ",".join(ALL_STRATEGIES)).split(",") if s.strip()
    )
    s = Settings(
        mode=mode,
        kite_api_key=env.get("KITE_API_KEY", "").strip(),
        kite_api_secret=env.get("KITE_API_SECRET", "").strip(),
        capital=_f(env, "CAPITAL", 50_000),
        daily_loss_limit_pct=_f(env, "DAILY_LOSS_LIMIT_PCT", 5),
        risk_per_trade_pct=_f(env, "RISK_PER_TRADE_PCT", 2),
        max_capital_per_trade_pct=_f(env, "MAX_CAPITAL_PER_TRADE_PCT", 60),
        max_open_positions=_i(env, "MAX_OPEN_POSITIONS", 2),
        max_trades_per_day=_i(env, "MAX_TRADES_PER_DAY", 10),
        max_consecutive_losses=_i(env, "MAX_CONSECUTIVE_LOSSES", 3),
        strategies=strategies,
        options_mode=env.get("OPTIONS_MODE", "both").strip().lower(),
        state_dir=env.get("STATE_DIR", "state"),
    )
    s.validate()
    return s
