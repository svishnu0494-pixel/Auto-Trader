"""The list of symbols the bot may trade: Nifty 50 stocks plus the NIFTY index (for options)."""
from __future__ import annotations

import csv
import io
import re
import urllib.request
from datetime import date

NIFTY_INDEX = "NIFTY 50"  # Kite symbol for the index (NSE:NIFTY 50)
NIFTY_OPTION_NAME = "NIFTY"  # `name` field of NIFTY options in the NFO instrument list
NIFTY50_CSV_URL = "https://www.niftyindices.com/IndexConstituent/ind_nifty50list.csv"
STALE_AFTER_DAYS = 120


def load_universe(path: str) -> tuple[list[str], date | None]:
    symbols: list[str] = []
    as_of: date | None = None
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if line.startswith("#"):
                m = re.search(r"as-of:\s*(\d{4}-\d{2}-\d{2})", line)
                if m:
                    as_of = date.fromisoformat(m.group(1))
                continue
            if line:
                symbols.append(line.upper())
    if len(set(symbols)) != len(symbols):
        raise ValueError(f"Duplicate symbols in {path}")
    return symbols, as_of


def staleness_warning(as_of: date | None, today: date) -> str | None:
    if as_of is None:
        return "Nifty 50 list has no as-of date. Run `python -m autotrader update-universe`."
    age = (today - as_of).days
    if age > STALE_AFTER_DAYS:
        return (
            f"Nifty 50 list is {age} days old (as of {as_of}). "
            "Run `python -m autotrader update-universe` to refresh it."
        )
    return None


def parse_constituents_csv(text: str) -> list[str]:
    rows = list(csv.DictReader(io.StringIO(text)))
    symbols = [r["Symbol"].strip().upper() for r in rows if r.get("Symbol", "").strip()]
    if not 45 <= len(symbols) <= 55:
        raise ValueError(f"Expected about 50 symbols, got {len(symbols)}")
    return symbols


def update_universe(path: str, today: date) -> list[str]:
    req = urllib.request.Request(NIFTY50_CSV_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        symbols = parse_constituents_csv(resp.read().decode("utf-8"))
    with open(path, "w") as fh:
        fh.write(f"# Nifty 50 constituents (NSE symbols). as-of: {today.isoformat()}\n")
        fh.write("# Refresh with: python -m autotrader update-universe\n")
        fh.write("\n".join(symbols) + "\n")
    return symbols
