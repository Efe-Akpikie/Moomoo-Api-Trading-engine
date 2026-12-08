"""Deterministic event coordinator; only this thread mutates the portfolio."""

from collections import Counter
from dataclasses import asdict
from typing import Iterable
from time import perf_counter

from . import __version__
from .config import EngineConfig
from .contracts import Broker, Strategy
from .models import Frame
from .performance import Journal, PerformanceTracker
from .portfolio import Portfolio
from .risk import RiskManager


class TradingEngine:
    def __init__(
        self, config: EngineConfig, portfolio: Portfolio, strategy: Strategy,
        broker: Broker, journal: Journal | None = None,
    ):
        self.config = config
        self.portfolio = portfolio
        self.strategy = strategy
        self.broker = broker
        self.journal = journal or Journal()
        self.risk = RiskManager(config.risk, config.execution, portfolio.equity)
        self.performance = PerformanceTracker(
            portfolio.equity, config.periods_per_year, config.report_capacity,
        )
        self._has_run = False

    def run(self, feed: Iterable[Frame], *, source: str = "custom") -> dict:
        if self._has_run:
            raise RuntimeError("Construct a fresh engine for each session")
        self._has_run = True
        started = perf_counter()
        previous = 0
        bars_seen = orders_submitted = 0
        rejections: Counter[str] = Counter()
        self.journal.emit("session", version=__version__, source=source, config=asdict(self.config))
        try:
            for frame in feed:
                if not frame:
                    continue
                timestamp = frame[0].timestamp_ns
                if timestamp <= previous or any(b.timestamp_ns != timestamp for b in frame):
                    raise ValueError("Feed must yield strictly increasing, equal-timestamp frames")
                if len({b.symbol for b in frame}) != len(frame):
                    raise ValueError("Duplicate symbol in frame")
                if any(b.symbol not in self.portfolio.positions for b in frame):
                    raise ValueError("Feed symbol is outside the configured universe")
                previous = timestamp
                # Existing orders may execute at this bar's open. New close-based
                # decisions are submitted only after all marks in the frame update.
                for fill in self.broker.poll(frame):
                    self.portfolio.apply(fill)
                    self.journal.emit("fill", **asdict(fill))
                for bar in frame:
                    self.portfolio.prices[bar.symbol] = bar.close
                halted_before = self.risk.halted
                if self.risk.observe(self.portfolio.equity):
                    self.broker.cancel_all()
                    if not halted_before:
                        self.journal.emit("risk_halt", timestamp_ns=timestamp, equity=self.portfolio.equity)
                for bar in sorted(frame, key=lambda b: b.symbol):
                    bars_seen += 1
                    target = self.strategy.on_bar(bar)
                    if target is None:
                        continue
                    order = self.risk.size(target, self.portfolio, self.broker.pending, timestamp)
                    if order is not None:
                        # An exception is terminal: ambiguous submissions are never retried.
                        self.journal.emit("order_intent", **asdict(order))
                        self.broker.submit(order)
                        orders_submitted += 1
                        self.journal.emit("order_submitted", **asdict(order))
                    elif self.risk.last_rejection:
                        rejections[self.risk.last_rejection] += 1
                self.performance.update(timestamp, self.portfolio.equity, self.portfolio.cash)
                self.journal.emit("equity", timestamp_ns=timestamp,
                                  equity=self.portfolio.equity, cash=self.portfolio.cash)
        except BaseException as exc:
            self.journal.emit("session_error", error_type=type(exc).__name__, detail=str(exc))
            raise
        finally:
            # Applies on normal end, Ctrl+C, or failure. Does not liquidate holdings.
            try:
                self.broker.cancel_all()
            finally:
                self.journal.close()
        result = self.performance.summary()
        result.update({
            "engine_version": __version__, "source": source, "config": asdict(self.config),
            "bars_processed": bars_seen, "orders_submitted": orders_submitted,
            "fills": self.portfolio.fill_count, "commissions": self.portfolio.commissions,
            "turnover_notional": self.portfolio.turnover,
            "risk_halted": self.risk.halted, "rejections": dict(rejections),
            "positions": {s: asdict(p) for s, p in self.portfolio.positions.items()},
            "elapsed_seconds_including_jit": perf_counter() - started,
        })
        return result
