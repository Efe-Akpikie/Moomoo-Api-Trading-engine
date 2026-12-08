"""Lazy feeds: one CSV row per instrument, or one synthetic frame, in memory."""

import csv
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from heapq import merge
from itertools import groupby
from pathlib import Path
from typing import Iterator
from zoneinfo import ZoneInfo

import numpy as np

from .models import Bar, Frame


def record_csv(feed, directory: Path, symbols: tuple[str, ...]) -> Iterator[Frame]:
    """Pass frames through while exporting one OHLCV file per symbol."""
    directory.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        writers = {}
        for symbol in symbols:
            output = stack.enter_context((directory / f"{symbol}.csv").open("w", newline="", encoding="utf-8"))
            writer = csv.writer(output)
            writer.writerow(("code", "time_key", "open", "high", "low", "close", "volume"))
            writers[symbol] = writer
        for frame in feed:
            for bar in frame:
                timestamp = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=bar.timestamp_ns // 1000)
                writers[bar.symbol].writerow((bar.symbol, timestamp.isoformat(), bar.open,
                                              bar.high, bar.low, bar.close, bar.volume))
            yield frame


def utc_ns(value: str, naive_timezone: str = "America/New_York") -> int:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        # US regular-session bars avoid the DST transition's ambiguous local hour.
        parsed = parsed.replace(tzinfo=ZoneInfo(naive_timezone))
    utc = parsed.astimezone(timezone.utc)
    delta = utc - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86400 + delta.seconds) * 1_000_000_000 + delta.microseconds * 1000


class CSVFeed:
    """Each <symbol>.csv is ascending and uses Moomoo's OHLCV column names."""

    def __init__(self, directory: Path, symbols: tuple[str, ...]):
        self.directory = directory
        self.symbols = symbols

    def _rows(self, symbol: str) -> Iterator[Bar]:
        previous = 0
        path = self.directory / f"{symbol}.csv"
        with path.open(newline="", encoding="utf-8-sig") as source:
            reader = csv.DictReader(source)
            required = {"time_key", "open", "high", "low", "close", "volume"}
            if not required.issubset(reader.fieldnames or ()):
                raise ValueError(f"{path}: missing {sorted(required - set(reader.fieldnames or ()))!r}")
            for row in reader:
                if row.get("code", symbol) != symbol:
                    raise ValueError(f"{path}: unexpected code {row['code']}")
                timestamp = utc_ns(row["time_key"])
                if timestamp <= previous:
                    raise ValueError(f"{path}: timestamps must be unique and ascending")
                previous = timestamp
                yield Bar(symbol, timestamp, *(float(row[k]) for k in ("open", "high", "low", "close", "volume")))

    def __iter__(self) -> Iterator[Frame]:
        # heapq.merge keeps at most one unconsumed row per file.
        streams = [self._rows(s) for s in self.symbols]
        try:
            ordered = merge(*streams, key=lambda b: (b.timestamp_ns, b.symbol))
            for _, rows in groupby(ordered, key=lambda b: b.timestamp_ns):
                yield tuple(rows)
        finally:
            for stream in streams:
                stream.close()


class SyntheticFeed:
    """Seeded, fictional weekday daily bars. No exchange calendar is implied."""

    def __init__(self, symbols: tuple[str, ...], bars: int = 1500, seed: int = 42):
        if bars < 1:
            raise ValueError("bars must be positive")
        self.symbols, self.bars, self.seed = symbols, bars, seed

    def __iter__(self) -> Iterator[Frame]:
        rng = np.random.default_rng(self.seed)
        prices = np.linspace(90.0, 250.0, len(self.symbols))
        day = datetime(2018, 1, 2, 16, tzinfo=ZoneInfo("America/New_York"))
        for i in range(self.bars):
            while day.weekday() >= 5:
                day += timedelta(days=1)
            timestamp = utc_ns(day.isoformat())
            frame = []
            market = rng.normal(0.0003, 0.006)
            for j, symbol in enumerate(self.symbols):
                opening = prices[j] * np.exp(rng.normal(0.0, 0.002))
                change = market + 0.001 * np.sin(i / 35.0 + j) + rng.normal(0.0, 0.009)
                close = opening * np.exp(change)
                spread = abs(rng.normal(0.003, 0.002))
                high = max(opening, close) * (1.0 + spread)
                low = min(opening, close) * (1.0 - spread)
                frame.append(Bar(symbol, timestamp, float(opening), float(high), float(low),
                                 float(close), float(rng.integers(100_000, 2_000_000))))
                prices[j] = close
            yield tuple(frame)
            day += timedelta(days=1)
