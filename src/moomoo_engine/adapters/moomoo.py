"""Optional Moomoo SDK boundary. No context is created at import time.

Only US equity/ETF paper trading is implemented. Every trade call explicitly
passes SIMULATE and an account ID; SDK defaults are never used for environment.
"""

import csv
from dataclasses import dataclass
from heapq import heappop, heappush
import importlib
from itertools import groupby
import logging
from math import ceil, floor, isfinite
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Lock
from typing import Any, Iterator

from ..concurrency import RequestPacer, bounded_map
from ..config import ExecutionConfig, MoomooConfig
from ..feeds import utc_ns
from ..models import Bar, Fill, Frame, Order, PendingOrder

logger = logging.getLogger(__name__)
TERMINAL = frozenset({
    "FILLED_ALL", "CANCELLED_ALL", "CANCELLED_PART", "SUBMIT_FAILED",
    "FAILED", "DISABLED", "DELETED", "REJECTED",
})


def sdk() -> Any:
    try:
        return importlib.import_module("moomoo")
    except ImportError as exc:
        raise RuntimeError('Install the SDK extra: pip install -e ".[moomoo]"') from exc


def checked(api: Any, response: tuple, operation: str) -> Any:
    code, data = response[:2]
    if code != api.RET_OK:
        raise RuntimeError(f"Moomoo {operation} failed: {data}")
    return data


def trade_context(api: Any, config: MoomooConfig) -> Any:
    return api.OpenSecTradeContext(
        filter_trdmarket=api.TrdMarket.US, host=config.host, port=config.port,
        security_firm=getattr(api.SecurityFirm, config.security_firm),
    )


def list_accounts(config: MoomooConfig) -> list[dict]:
    api = sdk()
    context = trade_context(api, config)
    try:
        return checked(api, context.get_acc_list(), "get_acc_list").to_dict("records")
    finally:
        context.close()


class MoomooHistoryDownloader:
    """One quote context per worker; pages are written directly to CSV."""

    def __init__(self, config: MoomooConfig):
        self.config = config
        self._pacer = RequestPacer(config.history_requests_per_second)

    def download(
        self, symbols: tuple[str, ...], start: str, end: str, directory: Path,
        *, interval: str = "K_DAY", workers: int = 2,
    ) -> list[Path]:
        if interval not in {"K_DAY", "K_1M", "K_5M", "K_15M", "K_60M"}:
            raise ValueError("Unsupported history interval")
        directory.mkdir(parents=True, exist_ok=True)
        api = sdk()

        def download_symbol(symbol: str) -> Path:
            context = api.OpenQuoteContext(host=self.config.host, port=self.config.port)
            target = directory / f"{symbol}.csv"
            temporary = target.with_suffix(".csv.part")
            fields = ("code", "time_key", "open", "high", "low", "close", "volume")
            key = None
            previous = 0
            try:
                with temporary.open("w", newline="", encoding="utf-8") as output:
                    writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
                    writer.writeheader()
                    while True:
                        self._pacer.acquire()
                        response = context.request_history_kline(
                            symbol, start=start, end=end, ktype=getattr(api.KLType, interval),
                            autype=api.AuType.NONE, max_count=1000, page_req_key=key,
                            extended_time=False,
                        )
                        data = checked(api, response, "request_history_kline")
                        for row in data.to_dict("records"):
                            timestamp = utc_ns(str(row["time_key"]))
                            if timestamp <= previous:
                                raise RuntimeError("History pages must be strictly ascending")
                            previous = timestamp
                            writer.writerow(row)
                        key = response[2]
                        if key is None:
                            break
                if previous == 0:
                    raise RuntimeError(f"No historical bars returned for {symbol}")
                temporary.replace(target)
                return target
            finally:
                context.close()
                temporary.unlink(missing_ok=True)

        return sorted(bounded_map(download_symbol, symbols, workers))


class MoomooBarFeed:
    """SDK producer threads -> bounded queue -> single engine consumer.

    A candle closes only when a later candle arrives for that symbol. A universe
    watermark orders finalized candles across symbols. A stalled symbol causes
    a timeout/overflow halt instead of silently dropping market data.
    """

    def __init__(self, config: MoomooConfig, symbols: tuple[str, ...]):
        self.config, self.symbols = config, symbols
        self._queue: Queue[Bar] = Queue(maxsize=config.queue_capacity)
        self._failed = Event()
        self._lock = Lock()
        self._error: Exception | None = None
        self._context = None

    def _fail(self, error: Exception) -> None:
        with self._lock:
            if self._error is None:
                self._error = error
        self._failed.set()

    def __enter__(self) -> "MoomooBarFeed":
        api = sdk()
        feed = self

        class Handler(api.CurKlineHandlerBase):
            def on_recv_rsp(self, rsp_pb):
                code, data = super().on_recv_rsp(rsp_pb)
                if code != api.RET_OK:
                    feed._fail(RuntimeError(f"K-line callback failed: {data}"))
                    return code, data
                try:
                    for row in data.itertuples(index=False):
                        bar = Bar(str(row.code), utc_ns(str(row.time_key)), float(row.open),
                                  float(row.high), float(row.low), float(row.close), float(row.volume))
                        feed._queue.put_nowait(bar)
                except Full:
                    feed._fail(RuntimeError("Market-data queue overflow; session must be reconciled"))
                except Exception as exc:
                    feed._fail(exc)
                return code, data

        try:
            self._context = api.OpenQuoteContext(host=self.config.host, port=self.config.port)
            self._context.set_handler(Handler())
            checked(api, self._context.subscribe(
                list(self.symbols), [api.SubType.K_1M], is_first_push=True,
                subscribe_push=True, extended_time=False,
            ), "subscribe")
            return self
        except BaseException:
            self.close()
            raise

    def __iter__(self) -> Iterator[Frame]:
        if self._context is None:
            raise RuntimeError("Use MoomooBarFeed as a context manager")
        current: dict[str, Bar] = {}
        finalized: list[tuple[int, str, Bar]] = []
        last_emitted = 0
        # Bound stalled-watermark waiting even if other symbols keep pushing.
        from time import monotonic
        last_progress = monotonic()
        while True:
            if self._failed.is_set():
                raise RuntimeError("Moomoo callback stopped") from self._error
            remaining = self.config.idle_timeout_seconds - (monotonic() - last_progress)
            if remaining <= 0:
                raise TimeoutError("No completed universe frame before the configured timeout")
            try:
                bar = self._queue.get(timeout=min(remaining, 1.0))
            except Empty:
                continue
            if bar.symbol not in self.symbols:
                raise RuntimeError(f"Unexpected push for {bar.symbol}")
            old = current.get(bar.symbol)
            if old is None or old.timestamp_ns == bar.timestamp_ns:
                current[bar.symbol] = bar
                continue
            if bar.timestamp_ns < old.timestamp_ns:
                # OpenD can repeat old snapshots; never revise a finalized candle.
                continue
            heappush(finalized, (old.timestamp_ns, old.symbol, old))
            current[bar.symbol] = bar
            if len(finalized) > self.config.queue_capacity:
                raise RuntimeError("Finalized-bar buffer overflow; a symbol is stalled")
            if len(current) < len(self.symbols):
                continue
            watermark = min(b.timestamp_ns for b in current.values())
            ready = []
            while finalized and finalized[0][0] < watermark:
                ready.append(heappop(finalized)[2])
            for timestamp, rows in groupby(ready, key=lambda b: b.timestamp_ns):
                if self._failed.is_set():
                    raise RuntimeError("Moomoo callback stopped") from self._error
                if timestamp <= last_emitted:
                    raise RuntimeError("Late closed candle would violate engine ordering")
                last_emitted = timestamp
                last_progress = monotonic()
                yield tuple(rows)

    def close(self) -> None:
        if self._context is not None:
            self._context.close()
            self._context = None

    def __exit__(self, *exc) -> None:
        self.close()


@dataclass(slots=True)
class _RemoteOrder:
    order: Order
    remote_id: str
    dealt: int = 0
    notional: float = 0.0
    commission: float = 0.0
    age: int = 0
    cancel_requested: bool = False


class MoomooPaperBroker:
    """Explicit SIMULATE-only execution with cumulative-fill reconciliation.

    Requires a dedicated, flat US paper account. Fees in the local ledger are
    estimates. No live-account unlock, auto-reconnect, or submit retry exists.
    """

    def __init__(self, config: MoomooConfig, execution: ExecutionConfig):
        if config.account_id <= 0:
            raise ValueError("Set moomoo.account_id to an explicit paper account ID")
        self.config, self.execution = config, execution
        self.api = sdk()
        self.context = trade_context(self.api, config)
        self._orders: dict[str, _RemoteOrder] = {}
        try:
            accounts = checked(self.api, self.context.get_acc_list(), "get_acc_list")
            matching = accounts[accounts["acc_id"] == config.account_id]
            if len(matching) != 1 or str(matching.iloc[0]["trd_env"]) != "SIMULATE":
                raise ValueError("Configured account is not a paper account")
            positions = self._call("position_list_query")
            if any(float(q) != 0 for q in positions["qty"]):
                raise ValueError("Start with a flat, dedicated paper account")
            orders = self._call("order_list_query")
            if any(str(s) not in TERMINAL for s in orders["order_status"]):
                raise ValueError("Paper account has existing working orders")
            funds = self._call("accinfo_query", currency=self.api.Currency.USD)
            self.initial_cash = float(funds.iloc[0]["cash"])
            if not isfinite(self.initial_cash) or self.initial_cash <= 0:
                raise ValueError("Paper account must have positive USD cash")
        except BaseException:
            self.context.close()
            raise

    def _call(self, name: str, **kwargs) -> Any:
        return checked(self.api, getattr(self.context, name)(
            trd_env=self.api.TrdEnv.SIMULATE, acc_id=self.config.account_id, **kwargs,
        ), name)

    @property
    def pending(self) -> tuple[PendingOrder, ...]:
        return tuple(PendingOrder(r.order, (1 if r.order.quantity > 0 else -1)
                                  * (abs(r.order.quantity) - r.dealt)) for r in self._orders.values())

    def submit(self, order: Order) -> None:
        if order.id in self._orders or not order.symbol.startswith("US.") or not order.quantity:
            raise ValueError("Invalid or duplicate paper order")
        buy = order.quantity > 0
        # Passive limit orders bound execution prices. The simulated broker uses
        # next-open market fills, so its results are not a paper-fill forecast.
        cents = order.reference_price * 100
        price = (floor(cents) if buy else ceil(cents)) / 100.0
        if price <= 0:
            raise ValueError("Limit price rounds to zero")
        data = self._call(
            "place_order", price=price, qty=abs(order.quantity), code=order.symbol,
            trd_side=self.api.TrdSide.BUY if buy else self.api.TrdSide.SELL,
            order_type=self.api.OrderType.NORMAL, time_in_force=self.api.TimeInForce.DAY,
            fill_outside_rth=False, remark=order.id,
        )
        if len(data) != 1:
            raise RuntimeError("Ambiguous order acknowledgement; reconcile account before restart")
        remote_id = str(data.iloc[0]["order_id"])
        self._orders[order.id] = _RemoteOrder(order, remote_id)
        logger.info("Paper order %s acknowledged as %s", order.id, remote_id)

    def _cancel(self, remote: _RemoteOrder) -> None:
        self._call("modify_order", modify_order_op=self.api.ModifyOrderOp.CANCEL,
                   order_id=remote.remote_id, qty=0, price=0)
        remote.cancel_requested = True

    def poll(self, frame: Frame) -> list[Fill]:
        if not self._orders:
            return []
        data = self._call("order_list_query")
        rows = {str(row["order_id"]): row for row in data.to_dict("records")}
        symbols = {b.symbol for b in frame}
        fills = []
        for local_id, remote in tuple(self._orders.items()):
            if remote.remote_id not in rows:
                raise RuntimeError(f"Missing broker order {remote.remote_id}; reconcile account")
            row = rows[remote.remote_id]
            dealt_float = float(row["dealt_qty"])
            dealt = int(dealt_float)
            if dealt != dealt_float or not remote.dealt <= dealt <= abs(remote.order.quantity):
                raise RuntimeError("Unexpected cumulative fill quantity")
            if dealt > remote.dealt:
                notional = dealt * float(row["dealt_avg_price"])
                delta = dealt - remote.dealt
                price = (notional - remote.notional) / delta
                if not isfinite(price) or price <= 0:
                    raise RuntimeError("Invalid cumulative execution price")
                total_fee = max(self.execution.minimum_commission,
                                dealt * self.execution.commission_per_share)
                timestamp = utc_ns(str(row["updated_time"]))
                fills.append(Fill(local_id, remote.order.symbol, timestamp,
                                  delta if remote.order.quantity > 0 else -delta,
                                  price, total_fee - remote.commission))
                remote.dealt, remote.notional, remote.commission = dealt, notional, total_fee
            status = str(row["order_status"])
            if status in TERMINAL:
                logger.info("Paper order %s terminal: %s", local_id, status)
                del self._orders[local_id]
            elif remote.order.symbol in symbols:
                remote.age += 1
                if remote.age >= self.execution.order_ttl_bars and not remote.cancel_requested:
                    self._cancel(remote)
        return fills

    def cancel_all(self) -> None:
        failures = []
        for remote in self._orders.values():
            if not remote.cancel_requested:
                try:
                    self._cancel(remote)
                except Exception as exc:
                    failures.append(exc)
        if failures:
            raise RuntimeError("Could not cancel all paper orders; inspect the account") from failures[0]

    def close(self) -> None:
        try:
            self.cancel_all()
        finally:
            self.context.close()

    def __enter__(self) -> "MoomooPaperBroker":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
