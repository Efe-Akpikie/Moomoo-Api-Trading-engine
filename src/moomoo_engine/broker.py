"""Deterministic next-bar execution with volume caps, expiry, and partial fills."""

from dataclasses import dataclass
from math import floor

from .config import ExecutionConfig
from .models import Fill, Frame, Order, PendingOrder
from .portfolio import Portfolio


@dataclass(slots=True)
class _Working:
    order: Order
    remaining: int
    age: int = 0
    filled: int = 0
    commission_paid: float = 0.0


class SimulatedBroker:
    def __init__(self, config: ExecutionConfig, portfolio: Portfolio):
        self.config = config
        self.portfolio = portfolio
        self._working: dict[str, _Working] = {}
        self.cancelled = 0

    @property
    def pending(self) -> tuple[PendingOrder, ...]:
        return tuple(PendingOrder(w.order, w.remaining) for w in self._working.values())

    def submit(self, order: Order) -> None:
        if order.id in self._working or order.quantity == 0:
            raise ValueError("Duplicate or empty order")
        self._working[order.id] = _Working(order, order.quantity)

    def poll(self, frame: Frame) -> list[Fill]:
        bars = {bar.symbol: bar for bar in frame}
        fills: list[Fill] = []
        cash = self.portfolio.cash
        c = self.config
        for order_id, working in tuple(self._working.items()):
            bar = bars.get(working.order.symbol)
            if bar is None or bar.timestamp_ns <= working.order.timestamp_ns:
                continue
            working.age += 1
            direction = 1 if working.remaining > 0 else -1
            quantity = min(abs(working.remaining), floor(bar.volume * c.max_volume_participation))
            price = bar.open * (1.0 + direction * c.slippage_bps / 10_000.0)
            if direction > 0:
                # Gaps cannot spend cash the ledger does not have. Reserve the full
                # minimum conservatively, then charge only the incremental fee.
                quantity = min(quantity, floor(max(0.0, cash - c.minimum_commission)
                                               / (price + c.commission_per_share)))
            if quantity > 0:
                fee_total = max(c.minimum_commission, (working.filled + quantity) * c.commission_per_share)
                fee = fee_total - working.commission_paid
                signed = direction * quantity
                fills.append(Fill(order_id, bar.symbol, bar.timestamp_ns, signed, price, fee))
                cash -= signed * price + fee
                working.remaining -= signed
                working.filled += quantity
                working.commission_paid = fee_total
            if working.remaining == 0:
                del self._working[order_id]
            elif working.age >= c.order_ttl_bars:
                del self._working[order_id]
                self.cancelled += 1
        return fills

    def cancel_all(self) -> None:
        self.cancelled += len(self._working)
        self._working.clear()
