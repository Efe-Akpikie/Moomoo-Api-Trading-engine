"""Threaded screening over shared read-only NumPy price arrays."""

from dataclasses import asdict, dataclass
from math import sqrt
from pathlib import Path
from typing import Iterable

import numpy as np

from .concurrency import bounded_map
from .feeds import CSVFeed
from .kernels import crossover_research

PRICE_DTYPE = np.dtype([("timestamp_ns", "<i8"), ("open", "<f8"), ("close", "<f8")])


def csv_to_prices(directory: Path, symbol: str, destination: Path) -> int:
    """Two streaming passes, then a disk-backed NPY write; no row list."""
    count = sum(1 for _ in CSVFeed(directory, (symbol,)))
    if count == 0:
        raise ValueError("Cannot export an empty price series")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".part")
    prices = np.lib.format.open_memmap(temporary, mode="w+", dtype=PRICE_DTYPE, shape=(count,))
    try:
        written = 0
        for i, frame in enumerate(CSVFeed(directory, (symbol,))):
            if i >= count:
                raise RuntimeError("CSV changed between export passes")
            bar = frame[0]
            prices[i] = bar.timestamp_ns, bar.open, bar.close
            written += 1
        if written != count:
            raise RuntimeError("CSV changed between export passes")
        prices.flush()
    finally:
        del prices  # Release the mapping before replace, including on Windows.
    temporary.replace(destination)
    return count


@dataclass(frozen=True, slots=True)
class SweepResult:
    fast: int
    slow: int
    final_equity: float
    total_return: float
    max_drawdown: float
    executions: int
    sharpe_zero_risk_free: float


class ParameterSweep:
    def __init__(self, path: Path):
        self._mapping = np.load(path, mmap_mode="r", allow_pickle=False)
        if self._mapping.dtype != PRICE_DTYPE or self._mapping.ndim != 1:
            raise ValueError("Use an NPY produced by export-prices")
        if self._mapping.size < 2:
            raise ValueError("At least two bars are required")
        timestamps = self._mapping["timestamp_ns"]
        if np.any(timestamps[1:] <= timestamps[:-1]):
            raise ValueError("Price timestamps must be strictly ascending")
        # One contiguous copy per column, shared by every thread. No per-job
        # pickling or duplicated input arrays, and no nested Numba thread pool.
        self.opens = np.ascontiguousarray(self._mapping["open"])
        self.closes = np.ascontiguousarray(self._mapping["close"])
        for array in (self.opens, self.closes):
            if not np.all(np.isfinite(array)) or np.any(array <= 0):
                raise ValueError("Prices must be finite and positive")
            array.flags.writeable = False

    def run(
        self, pairs: Iterable[tuple[int, int]], *, workers: int = 4,
        initial_cash: float = 100_000.0, target_weight: float = 0.25,
        fee_bps: float = 1.0, slippage_bps: float = 2.0, periods_per_year: int = 252,
    ) -> list[dict]:
        if not np.isfinite(initial_cash) or initial_cash <= 0 or not 0 < target_weight <= 1:
            raise ValueError("Invalid initial cash or weight")
        if any(not np.isfinite(x) or not 0 <= x < 10_000 for x in (fee_bps, slippage_bps)):
            raise ValueError("Invalid costs")
        if workers < 1 or periods_per_year < 1:
            raise ValueError("Workers and annualization must be positive")
        # Compile this readonly-array signature before launching worker threads.
        # This is part of a user-invoked research run, never an import side effect.
        crossover_research(self.opens[:2], self.closes[:2], 1, 2,
                           initial_cash, target_weight, fee_bps, slippage_bps)

        def evaluate(pair: tuple[int, int]) -> SweepResult:
            fast, slow = pair
            if not 1 <= fast < slow <= self.closes.size:
                raise ValueError(f"Invalid window pair: {pair}")
            final, drawdown, executions, mean, m2 = crossover_research(
                self.opens, self.closes, fast, slow, initial_cash, target_weight, fee_bps, slippage_bps,
            )
            volatility = sqrt(max(0.0, m2 / (self.closes.size - 1)))
            sharpe = mean / volatility * sqrt(periods_per_year) if volatility else 0.0
            return SweepResult(fast, slow, final, final / initial_cash - 1.0,
                               drawdown, executions, sharpe)

        results = list(bounded_map(evaluate, pairs, workers))
        return [asdict(row) for row in sorted(results, key=lambda r: (-r.total_return, r.fast, r.slow))]
