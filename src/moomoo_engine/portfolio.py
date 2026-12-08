"""Single-owner cash ledger and whole-share, long-only positions."""

from dataclasses import dataclass

from .models import Fill


@dataclass(slots=True)
class Position:
    quantity: int = 0
    average_cost: float = 0.0
    realized_pnl: float = 0.0  # Excludes commissions; tracked separately.


class Portfolio:
    def __init__(self, initial_cash: float, symbols: tuple[str, ...]):
        self.cash = initial_cash
        self.positions = {symbol: Position() for symbol in symbols}
        self.prices: dict[str, float] = {}
        self.commissions = 0.0
        self.fill_count = 0
        self.turnover = 0.0

    @property
    def equity(self) -> float:
        return self.cash + sum(
            p.quantity * self.prices.get(s, p.average_cost)
            for s, p in self.positions.items()
        )

    @property
    def gross_value(self) -> float:
        return sum(p.quantity * self.prices.get(s, p.average_cost) for s, p in self.positions.items())

    def apply(self, fill: Fill) -> None:
        position = self.positions[fill.symbol]
        quantity = position.quantity + fill.quantity
        if quantity < 0:
            raise RuntimeError("Execution would create a short position")
        if fill.quantity > 0:
            position.average_cost = (
                position.quantity * position.average_cost + fill.quantity * fill.price
            ) / quantity
        else:
            position.realized_pnl += -fill.quantity * (fill.price - position.average_cost)
        position.quantity = quantity
        if quantity == 0:
            position.average_cost = 0.0
        self.cash -= fill.quantity * fill.price + fill.commission
        self.commissions += fill.commission
        self.fill_count += 1
        self.turnover += abs(fill.quantity) * fill.price
