from .base import Strategy
from .intraday import IntradayStrategy
from .options import OptionsStrategy
from .positional import PositionalStrategy
from .scalping import ScalpingStrategy
from .swing import SwingStrategy

REGISTRY: dict[str, type[Strategy]] = {
    "scalping": ScalpingStrategy,
    "intraday": IntradayStrategy,
    "swing": SwingStrategy,
    "positional": PositionalStrategy,
    "options": OptionsStrategy,
}

__all__ = ["Strategy", "REGISTRY"]
