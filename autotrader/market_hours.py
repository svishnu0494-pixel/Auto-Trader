"""NSE trading calendar and the time windows each style may trade in (IST)."""
from __future__ import annotations

import os
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

MARKET_OPEN = time(9, 15)
MARKET_CLOSE = time(15, 30)

# New entries are allowed only inside these windows. Avoids the noisy first
# minutes and leaves time to exit intraday trades before the square-off.
ENTRY_WINDOWS = {
    "scalping": (time(9, 20), time(14, 45)),
    "intraday": (time(9, 30), time(14, 30)),
    "options": (time(9, 30), time(14, 30)),
    "swing": (time(15, 0), time(15, 25)),  # decide near the close on the day's candle
    "positional": (time(15, 0), time(15, 25)),
}

# Intraday (MIS) positions are closed by the bot at this time, before the
# broker's own auto square-off (which charges extra).
SQUARE_OFF = time(15, 15)

_HOLIDAYS_FILE = os.path.join(os.path.dirname(__file__), "data", "nse_holidays.txt")


def load_holidays(path: str = _HOLIDAYS_FILE) -> set[date]:
    out: set[date] = set()
    if not os.path.exists(path):
        return out
    with open(path) as fh:
        for line in fh:
            line = line.split("#", 1)[0].strip()
            if line:
                out.add(date.fromisoformat(line))
    return out


HOLIDAYS = load_holidays()


def now_ist() -> datetime:
    return datetime.now(IST)


def to_ist(ts: datetime) -> datetime:
    return ts.replace(tzinfo=IST) if ts.tzinfo is None else ts.astimezone(IST)


def is_trading_day(d: date, holidays: set[date] = HOLIDAYS) -> bool:
    return d.weekday() < 5 and d not in holidays


def is_market_open(ts: datetime, holidays: set[date] = HOLIDAYS) -> bool:
    ts = to_ist(ts)
    return is_trading_day(ts.date(), holidays) and MARKET_OPEN <= ts.time() < MARKET_CLOSE


def in_entry_window(style: str, ts: datetime, holidays: set[date] = HOLIDAYS) -> bool:
    ts = to_ist(ts)
    if not is_market_open(ts, holidays):
        return False
    start, end = ENTRY_WINDOWS[style]
    return start <= ts.time() <= end


def past_square_off(ts: datetime) -> bool:
    return to_ist(ts).time() >= SQUARE_OFF
