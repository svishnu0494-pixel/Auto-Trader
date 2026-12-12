import pytest

from autotrader.config import LIVE_CONFIRM_PHRASE, ConfigError, load_settings


def test_defaults_to_paper():
    s = load_settings({})
    assert s.mode == "paper" and not s.is_live
    assert s.capital == 50_000 and s.daily_loss_limit == 2_500 and s.risk_per_trade == 1_000


def test_live_without_phrase_stays_paper():
    s = load_settings({"TRADING_MODE": "live", "KITE_API_KEY": "k", "KITE_API_SECRET": "s"})
    assert s.mode == "paper"


def test_live_with_phrase_and_keys():
    s = load_settings({"TRADING_MODE": "live", "LIVE_CONFIRM": LIVE_CONFIRM_PHRASE,
                       "KITE_API_KEY": "k", "KITE_API_SECRET": "s"})
    assert s.is_live


def test_live_needs_keys():
    with pytest.raises(ConfigError):
        load_settings({"TRADING_MODE": "live", "LIVE_CONFIRM": LIVE_CONFIRM_PHRASE})


@pytest.mark.parametrize("env", [
    {"CAPITAL": "-5"},
    {"DAILY_LOSS_LIMIT_PCT": "50"},
    {"RISK_PER_TRADE_PCT": "10", "DAILY_LOSS_LIMIT_PCT": "5"},
    {"STRATEGIES": "martingale"},
    {"OPTIONS_MODE": "naked"},
    {"CAPITAL": "lots"},
])
def test_rejects_bad_values(env):
    with pytest.raises(ConfigError):
        load_settings(env)
