"""Position sizing and projected-exposure checks including working orders."""

from math import floor, isfinite

from .config import ExecutionConfig, RiskConfig
from .models import Order, PendingOrder, Target
from .portfolio import Portfolio


class RiskManager:
    def __init__(self, config: RiskConfig, execution: ExecutionConfig, initial_equity: float):
        self.config = config
        self.execution = execution
        self.peak = initial_equity
        self.halted = False
        self.last_rejection: str | None = None
        self._sequence = 0

    def observe(self, equity: float) -> bool:
        self.peak = max(self.peak, equity)
        if equity <= 0 or 1.0 - equity / self.peak >= self.config.max_drawdown:
            self.halted = True
        return self.halted

    def size(
        self, target: Target, portfolio: Portfolio,
        pending: tuple[PendingOrder, ...], timestamp_ns: int,
    ) -> Order | None:
        self.last_rejection = None

        def reject(reason: str) -> None:
            self.last_rejection = reason

        if self.halted:
            reject("drawdown halt")
            return None
        if not isfinite(target.weight) or not 0 <= target.weight <= 1:
            reject("invalid target weight")
            return None
        if target.symbol not in portfolio.positions or target.symbol not in portfolio.prices:
            reject("unknown or unpriced symbol")
            return None
        if any(p.order.symbol == target.symbol for p in pending):
            reject("working order already exists")
            return None
        c = self.config
        price = portfolio.prices[target.symbol]
        equity = portfolio.equity
        current = portfolio.positions[target.symbol].quantity
        desired = floor(equity * min(target.weight, c.max_position_weight) / price)
        quantity = desired - current
        max_shares = floor(c.max_order_notional / price)
        quantity = max(-max_shares, min(quantity, max_shares))
        if quantity > 0:
            # Reserve pending buys conservatively; do not spend expected sell proceeds.
            slip = self.execution.slippage_bps / 10_000.0
            reserve = sum(
                p.remaining * p.order.reference_price * (1.0 + slip)
                + max(self.execution.minimum_commission,
                      p.remaining * self.execution.commission_per_share)
                for p in pending if p.remaining > 0
            )
            projected_gross = portfolio.gross_value + sum(
                p.remaining * max(p.order.reference_price, portfolio.prices.get(p.order.symbol, 0.0))
                for p in pending if p.remaining > 0
            )
            free_cash = portfolio.cash - reserve - c.cash_buffer * equity
            per_share = price * (1.0 + slip) + self.execution.commission_per_share
            affordable = floor(max(0.0, free_cash - self.execution.minimum_commission) / per_share)
            gross_capacity = floor(max(0.0, c.max_gross_weight * equity - projected_gross) / price)
            quantity = min(quantity, affordable, gross_capacity)
        if quantity == 0 or abs(quantity) * price < c.min_order_notional:
            reject("below minimum size or insufficient risk capacity")
            return None
        self._sequence += 1
        return Order(f"order-{self._sequence:08d}", target.symbol, timestamp_ns, quantity, price)
