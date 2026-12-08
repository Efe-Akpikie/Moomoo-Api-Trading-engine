"""A minimal extension: return weights; leave sizing and execution to the engine.

Usage from your own composition root:
    strategy = BuyAndHold(config.symbols, weight=0.20)
    engine = TradingEngine(config, portfolio, strategy, broker, journal)

See src/moomoo_engine/cli.py:local_session for complete wiring.
"""

from moomoo_engine.models import Bar, Target


class BuyAndHold:
    def __init__(self, symbols: tuple[str, ...], weight: float = 0.20):
        if not 0 < weight <= 1:
            raise ValueError("weight must be in (0, 1]")
        self.symbols = frozenset(symbols)
        self.weight = weight

    def on_bar(self, bar: Bar) -> Target:
        if bar.symbol not in self.symbols:
            raise ValueError("Symbol outside strategy universe")
        # Repeating the target lets the risk/execution layer work through order
        # caps and partial fills. It may also rebalance as equity changes.
        return Target(bar.symbol, self.weight)
