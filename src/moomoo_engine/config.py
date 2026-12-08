"""Validated TOML configuration; no SDK import or network side effects."""

from dataclasses import dataclass, field
from math import isfinite
from pathlib import Path
import tomllib


def positive(name: str, value: float) -> None:
    if not isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")


@dataclass(frozen=True, slots=True)
class StrategyConfig:
    fast: int = 20
    slow: int = 80
    target_weight: float = 0.25
    rebalance_every: int = 5

    def __post_init__(self) -> None:
        if not 1 <= self.fast < self.slow:
            raise ValueError("Require 1 <= fast < slow")
        if not 0 < self.target_weight <= 1 or self.rebalance_every < 1:
            raise ValueError("Invalid target weight or rebalance interval")


@dataclass(frozen=True, slots=True)
class RiskConfig:
    max_position_weight: float = 0.35
    max_gross_weight: float = 0.95
    max_order_notional: float = 25_000.0
    max_drawdown: float = 0.20
    min_order_notional: float = 25.0
    cash_buffer: float = 0.02

    def __post_init__(self) -> None:
        for name in ("max_position_weight", "max_gross_weight", "max_drawdown"):
            value = getattr(self, name)
            if not 0 < value <= 1:
                raise ValueError(f"{name} must be in (0, 1]")
        positive("max_order_notional", self.max_order_notional)
        positive("min_order_notional", self.min_order_notional)
        if self.min_order_notional > self.max_order_notional:
            raise ValueError("Minimum order notional exceeds maximum")
        if not 0 <= self.cash_buffer < 1:
            raise ValueError("cash_buffer must be in [0, 1)")


@dataclass(frozen=True, slots=True)
class ExecutionConfig:
    slippage_bps: float = 2.0
    commission_per_share: float = 0.005
    minimum_commission: float = 1.0
    max_volume_participation: float = 0.05
    order_ttl_bars: int = 5

    def __post_init__(self) -> None:
        for name in ("slippage_bps", "commission_per_share", "minimum_commission"):
            if not isfinite(getattr(self, name)) or getattr(self, name) < 0:
                raise ValueError(f"{name} must be finite and nonnegative")
        if self.slippage_bps >= 10_000:
            raise ValueError("slippage_bps must be below 10000")
        if not 0 < self.max_volume_participation <= 1 or self.order_ttl_bars < 1:
            raise ValueError("Invalid participation or order lifetime")


@dataclass(frozen=True, slots=True)
class MoomooConfig:
    host: str = "127.0.0.1"
    port: int = 11111
    account_id: int = 0
    security_firm: str = "NONE"
    queue_capacity: int = 4096
    idle_timeout_seconds: float = 120.0
    history_requests_per_second: float = 0.4

    def __post_init__(self) -> None:
        if not self.host or not 1 <= self.port <= 65535 or self.account_id < 0:
            raise ValueError("Invalid OpenD address or account ID")
        if self.queue_capacity < 1:
            raise ValueError("queue_capacity must be positive")
        positive("idle_timeout_seconds", self.idle_timeout_seconds)
        positive("history_requests_per_second", self.history_requests_per_second)


@dataclass(frozen=True, slots=True)
class EngineConfig:
    symbols: tuple[str, ...] = ("US.AAPL", "US.MSFT", "US.SPY")
    initial_cash: float = 100_000.0
    periods_per_year: int = 252
    report_capacity: int = 2048
    seed: int = 42
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    execution: ExecutionConfig = field(default_factory=ExecutionConfig)
    moomoo: MoomooConfig = field(default_factory=MoomooConfig)

    def __post_init__(self) -> None:
        if not self.symbols or len(set(self.symbols)) != len(self.symbols):
            raise ValueError("Supply a nonempty, unique symbol universe")
        if any(not s.startswith("US.") or len(s) <= 3 for s in self.symbols):
            raise ValueError("This implementation supports US equities/ETFs in USD")
        positive("initial_cash", self.initial_cash)
        if self.periods_per_year < 1 or self.report_capacity < 2:
            raise ValueError("Invalid annualization or report capacity")

    @classmethod
    def from_toml(cls, path: str | Path) -> "EngineConfig":
        with Path(path).open("rb") as source:
            data = tomllib.load(source)
        sections = {
            "strategy": StrategyConfig,
            "risk": RiskConfig,
            "execution": ExecutionConfig,
            "moomoo": MoomooConfig,
        }
        kwargs = dict(data.pop("engine", {}))
        if "symbols" in kwargs:
            kwargs["symbols"] = tuple(kwargs["symbols"])
        for name, constructor in sections.items():
            kwargs[name] = constructor(**data.pop(name, {}))
        if data:
            raise ValueError(f"Unknown config sections: {', '.join(data)}")
        return cls(**kwargs)
