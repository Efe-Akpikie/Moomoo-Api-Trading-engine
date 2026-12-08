"""Structural interfaces: custom modules need no framework inheritance."""

from typing import Iterator, Protocol

from .models import Bar, Fill, Frame, Order, PendingOrder, Target


class Feed(Protocol):
    def __iter__(self) -> Iterator[Frame]: ...


class Strategy(Protocol):
    def on_bar(self, bar: Bar) -> Target | None: ...


class Broker(Protocol):
    @property
    def pending(self) -> tuple[PendingOrder, ...]: ...

    def submit(self, order: Order) -> None: ...

    def poll(self, frame: Frame) -> list[Fill]: ...

    def cancel_all(self) -> None: ...
