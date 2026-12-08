"""Small immutable messages at component boundaries. Timestamps are UTC ns."""

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True, slots=True)
class Bar:
    symbol: str
    timestamp_ns: int
    open: float
    high: float
    low: float
    close: float
    volume: float

    def __post_init__(self) -> None:
        values = (self.open, self.high, self.low, self.close, self.volume)
        if not all(isfinite(v) for v in values):
            raise ValueError("Bar values must be finite")
        if min(values[:4]) <= 0 or self.volume < 0:
            raise ValueError("Prices must be positive and volume nonnegative")
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close):
            raise ValueError("Invalid OHLC range")
        if self.timestamp_ns <= 0 or not self.symbol:
            raise ValueError("A symbol and positive UTC timestamp are required")


@dataclass(frozen=True, slots=True)
class Target:
    symbol: str
    weight: float


@dataclass(frozen=True, slots=True)
class Order:
    id: str
    symbol: str
    timestamp_ns: int
    quantity: int  # Signed whole shares: positive buy, negative sell.
    reference_price: float


@dataclass(frozen=True, slots=True)
class Fill:
    order_id: str
    symbol: str
    timestamp_ns: int
    quantity: int
    price: float
    commission: float


@dataclass(frozen=True, slots=True)
class PendingOrder:
    order: Order
    remaining: int


Frame = tuple[Bar, ...]
