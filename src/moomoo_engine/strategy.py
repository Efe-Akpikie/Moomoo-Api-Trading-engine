"""A stateful long/flat moving-average strategy with bounded per-symbol memory."""

from dataclasses import dataclass

import numpy as np

from .config import StrategyConfig
from .kernels import update_sma
from .models import Bar, Target


@dataclass(slots=True)
class _Window:
    ring: np.ndarray
    index: int = 0
    count: int = 0
    fast_sum: float = 0.0
    slow_sum: float = 0.0


class MovingAverageCross:
    def __init__(self, symbols: tuple[str, ...], config: StrategyConfig):
        self.config = config
        self._windows = {s: _Window(np.zeros(config.slow, dtype=np.float64)) for s in symbols}

    def on_bar(self, bar: Bar) -> Target | None:
        state = self._windows[bar.symbol]
        c = self.config
        state.index, state.count, state.fast_sum, state.slow_sum = update_sma(
            state.ring, state.index, state.count, state.fast_sum, state.slow_sum,
            bar.close, c.fast, c.slow,
        )
        if state.count < c.slow or (state.count - c.slow) % c.rebalance_every:
            return None
        bullish = state.fast_sum / c.fast > state.slow_sum / c.slow
        return Target(bar.symbol, c.target_weight if bullish else 0.0)
