"""Online moments and drawdown; full audit data is streamed to disk."""

from collections import deque
import json
from math import sqrt
from pathlib import Path
from typing import Any


class Journal:
    def __init__(self, path: Path | None = None):
        self._file = None
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._file = path.open("w", encoding="utf-8", buffering=64 * 1024)

    def emit(self, event: str, **fields: Any) -> None:
        if self._file is not None:
            self._file.write(json.dumps({"event": event, **fields}, allow_nan=False) + "\n")

    def close(self) -> None:
        if self._file is not None:
            self._file.close()

    def __enter__(self) -> "Journal":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class PerformanceTracker:
    def __init__(self, initial_equity: float, periods_per_year: int, capacity: int):
        self.initial = self.previous = self.peak = initial_equity
        self.periods_per_year = periods_per_year
        self.count = 0
        self.mean = self.m2 = self.max_drawdown = 0.0
        self.tail: deque[dict[str, int | float]] = deque(maxlen=capacity)

    def update(self, timestamp_ns: int, equity: float, cash: float) -> None:
        change = equity / self.previous - 1.0 if self.previous > 0 else 0.0
        self.count += 1
        delta = change - self.mean
        self.mean += delta / self.count
        self.m2 += delta * (change - self.mean)
        self.peak = max(self.peak, equity)
        self.max_drawdown = max(self.max_drawdown, 1.0 - equity / self.peak)
        self.previous = equity
        self.tail.append({"timestamp_ns": timestamp_ns, "equity": equity, "cash": cash})

    def summary(self) -> dict[str, Any]:
        variance = self.m2 / (self.count - 1) if self.count > 1 else 0.0
        volatility = sqrt(max(0.0, variance))
        return {
            "observations": self.count,
            "initial_equity": self.initial,
            "final_equity": self.previous,
            "total_return": self.previous / self.initial - 1.0,
            "max_drawdown": self.max_drawdown,
            "annualized_volatility": volatility * sqrt(self.periods_per_year),
            "sharpe_zero_risk_free": self.mean / volatility * sqrt(self.periods_per_year)
            if volatility > 0 else 0.0,
            "periods_per_year": self.periods_per_year,
            "equity_tail": list(self.tail),
        }


def write_report(path: Path, report: dict[str, Any]) -> None:
    """Replace a report atomically after serialization succeeds."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)
