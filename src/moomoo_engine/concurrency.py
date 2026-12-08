"""Bounded futures and a shared request pacer; no unbounded executor queue."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from math import isfinite
from threading import Lock
from time import monotonic, sleep
from typing import Callable, Iterable, Iterator, TypeVar

T = TypeVar("T")
R = TypeVar("R")


def bounded_map(function: Callable[[T], R], items: Iterable[T], workers: int) -> Iterator[R]:
    """Yield completion order, with at most `workers` submitted jobs at once."""
    if workers < 1:
        raise ValueError("workers must be positive")
    iterator = iter(items)
    exhausted = object()
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="moomoo-worker") as pool:
        active = set()
        try:
            for _ in range(workers):
                item = next(iterator, exhausted)
                if item is exhausted:
                    break
                active.add(pool.submit(function, item))
            while active:
                done, active = wait(active, return_when=FIRST_COMPLETED)
                for future in done:
                    yield future.result()
                    item = next(iterator, exhausted)
                    if item is not exhausted:
                        active.add(pool.submit(function, item))
        finally:
            for future in active:
                future.cancel()


class RequestPacer:
    """Space request start times across workers. Quotas remain account-specific."""

    def __init__(self, requests_per_second: float):
        if not isfinite(requests_per_second) or requests_per_second <= 0:
            raise ValueError("requests_per_second must be positive")
        self.interval = 1.0 / requests_per_second
        self._next = 0.0
        self._lock = Lock()

    def acquire(self) -> None:
        with self._lock:
            now = monotonic()
            delay = max(0.0, self._next - now)
            if delay:
                sleep(delay)
            self._next = monotonic() + self.interval
