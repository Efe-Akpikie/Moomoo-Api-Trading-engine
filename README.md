# Moomoo Trading Engine

**A modular Python framework for systematic US equity research and Moomoo paper trading, built around Numba kernels, bounded concurrency, and streaming data.**

Signal generation, portfolio accounting, risk management, and execution are independent components. Run the same strategy through an offline event backtest or a Moomoo paper account. Screen parameter sets concurrently without copying the entire price history into every worker.

Inspired by [QSTrader's modular research architecture](https://github.com/mhallsmoore/qstrader). This is an independent implementation with a narrower US equity/ETF scope and a Moomoo-specific adapter; it does not depend on or copy QSTrader code.

> **Project status:** portfolio implementation. Runtime tests, benchmarks, and OpenD verification were intentionally deferred. Performance improvements are design objectives; no measured advantage over QSTrader is claimed. The default workflow is offline.

## Highlights

| Area | Implementation |
| --- | --- |
| Numerical work | Cached `@njit(nogil=True)` kernels for constant-time moving averages and array-based strategy screening |
| Concurrency | Bounded `ThreadPoolExecutor` jobs; shared read-only research arrays; separate SDK producer threads and engine consumer |
| Memory | Fixed-size indicator rings, lazy CSV merging, bounded push buffers, disk-backed price exports, online return statistics |
| Portfolio | Cash ledger, average cost, realized P&L, estimated commissions, whole-share positions, mark-to-market equity |
| Risk | Position/gross limits, order-notional caps, working-order cash reservations, cash buffer, latched drawdown halt |
| Simulation | Close-based decisions, next-bar-open fills, slippage, partial fills, volume participation, order expiry |
| Moomoo | Paginated history, closed-minute-bar streaming, explicit paper-account selection, limit orders, cumulative-fill reconciliation |
| Reproducibility | Seeded synthetic feed, TOML settings, streamed JSONL journal, JSON report with configuration and engine version |
| Extensibility | Typed protocols for feeds, strategies, and brokers; components composed through constructors |

## Architecture

```mermaid
flowchart LR
    CSV[Streaming CSV] --> Frames[Time-ordered frames]
    Demo[Seeded synthetic data] --> Frames
    OpenD[Moomoo OpenD] --> Queue[Bounded callback queue]
    Queue --> Closed[Closed-bar watermark]
    Closed --> Frames
    Frames --> Engine[TradingEngine]
    Engine --> Strategy[Strategy / Numba indicators]
    Strategy --> Targets[Target weights]
    Targets --> Risk[Risk and sizing]
    Portfolio[Portfolio ledger] --> Risk
    Risk --> Broker[Simulated or paper broker]
    Broker --> Fills[Fills]
    Fills --> Portfolio
    Engine --> Journal[JSONL journal / JSON report]
```

The engine is the sole owner of mutable portfolio state. Concurrency lives around that ordered accounting loop: SDK callbacks deliver data, history workers overlap network I/O, and research workers run independent native computations. See [architecture and event semantics](docs/architecture.md).

## Install

Use **Python 3.11 or 3.12** as the suggested starting point; package metadata also permits 3.13 when compatible dependency wheels are available.

```powershell
git clone https://github.com/Efe-Akpikie/Moomoo-Api-Trading-engine.git
cd Moomoo-Api-Trading-engine
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
```

On macOS/Linux, activate with `source .venv/bin/activate`. NumPy and Numba are the core numerical dependencies. The optional Moomoo SDK is imported only by connected commands. No OpenD process is needed for `demo`, `backtest`, `export-prices`, or `sweep`.

## Offline walkthrough

Generate a reproducible fictional dataset and run the event engine:

```powershell
moomoo-engine --config config/demo.toml demo --bars 1500 --save-data data/demo
```

This command is designed to write:

```text
data/demo/
    US.AAPL.csv
    US.MSFT.csv
    US.SPY.csv
artifacts/demo/
    events.jsonl      # Configuration, order intents, submissions, fills, equity, halts
    report.json       # Return, drawdown, Sharpe, positions, costs, bounded equity tail
```

The data is synthetic and has no relationship to the historical returns of those tickers. Its weekdays do not implement an exchange holiday calendar. Metrics are generated when you run the command; no example profit figures are fabricated in this repository.

Replay the files through the same event engine:

```powershell
moomoo-engine --config config/demo.toml backtest --data data/demo --output artifacts/replay
```

Convert one instrument to a disk-backed research array and screen window combinations:

```powershell
moomoo-engine export-prices --data data/demo --symbol US.AAPL --output data/aapl.npy
moomoo-engine sweep --prices data/aapl.npy --fast 5 10 20 --slow 40 80 120 --workers 4
```

The sweep ranks results by total return, with deterministic window ordering for ties. It is a **single-asset, fractional-share screening model**, trading regime changes with proportional fees. The event backtester uses whole shares, minimum commissions, periodic rebalancing, risk limits, volume caps, and order expiry. Use the event engine to investigate shortlisted parameters; the two models intentionally have different mechanics.

`python -m moomoo_engine` is an alternative to the installed console command. Pass global options such as `--config` **before** the command. Output paths are overwritten on subsequent runs; select a new `--output` directory to retain a session.

## Moomoo integration

Install the optional SDK:

```powershell
python -m pip install -e ".[moomoo]"
```

Connected commands require an appropriately configured [Moomoo OpenD](https://openapi.moomoo.com/moomoo-api-doc/) process, account permissions, and market-data subscriptions. The adapter uses the Python SDK's `moomoo` module. There are no connection attempts during package import or the offline workflow.

### Historical data

```powershell
moomoo-engine --config config/paper.toml history --start 2024-01-02 --end 2025-12-31 --interval K_DAY --output data/history --workers 2
moomoo-engine --config config/demo.toml backtest --data data/history --output artifacts/history
```

The downloader writes each page directly to a temporary CSV, then replaces the destination on success. Each active worker owns its quote context. A shared pacer spaces history requests across workers; quotas and history entitlements still depend on your account. Downloads use **unadjusted, regular-session** bars. Splits and dividends are not modeled, so raw history spanning corporate actions requires preparation before research.

### Paper trading

```powershell
moomoo-engine --config config/paper.toml accounts
```

Copy the desired **US SIMULATE account ID** into `config/paper.toml`, and select the `security_firm` enum name for your brokerage region. Start with a dedicated flat paper account and no working orders:

```powershell
moomoo-engine --config config/paper.toml paper --frames 120 --output artifacts/paper
```

This command can submit **paper orders** when you run it. It consumes completed one-minute candles, warms up the strategy from the arriving feed, and stops after the requested number of completed frames. The paper account's cash replaces `initial_cash` at startup. Signals produce passive, cent-rounded limit orders; local simulated next-open fills are a different execution model.

Every trade call explicitly passes `TrdEnv.SIMULATE` and the configured account ID. Real-money trading is not implemented. The broker queries cumulative filled quantity and notional, applying only new fill deltas to avoid double counting across polls. The local ledger estimates commissions; it is not the broker's official account statement.

On exit or failure, tracked working orders receive cancellation requests and contexts close. Cancellation acknowledgements do **not** guarantee final order state: inspect the paper account afterward. A fill racing with shutdown may be absent from the final local report. Existing holdings are left open. Restart requires manually reconciling the account and restoring the flat starting condition.

See [Moomoo behavior and boundaries](docs/moomoo.md) for candle finalization, queue overflow, timeouts, and API references.

## Configuration

The complete offline settings are in [config/demo.toml](config/demo.toml); connected settings are in [config/paper.toml](config/paper.toml). Unknown sections and invalid ranges raise errors.

```toml
[strategy]
fast = 20
slow = 80
target_weight = 0.25
rebalance_every = 5

[risk]
max_position_weight = 0.35
max_gross_weight = 0.95
max_order_notional = 25000.0
max_drawdown = 0.20
cash_buffer = 0.02
```

Weights are fractions of current equity. `target_weight` applies to **each** symbol; the gross cap determines whether the combined portfolio can fund every target. `periods_per_year` must match the frequency of report observations: `252` for daily bars or roughly `252 * 390` for regular-session US minute bars. Missing observations and partial sessions affect annualization.

The drawdown halt is latched for the session: it stops new orders and requests cancellation of pending orders. It does not automatically liquidate positions. With multiple simultaneous targets, symbols are processed alphabetically for deterministic allocation of scarce cash.

## Bring your own data or strategy

CSV input is one ascending file per configured instrument, named `<symbol>.csv`, with unique timestamps and these columns:

```csv
code,time_key,open,high,low,close,volume
US.AAPL,2024-01-02T16:00:00-05:00,185.0,188.0,184.0,187.0,1000000
```

`code` is optional but must match when present. ISO timestamps with offsets are preferred. Naive Moomoo US timestamps are interpreted as `America/New_York` and normalized to integer UTC nanoseconds. Inputs must represent completed bars. Missing symbols are not forward-filled into fabricated bars; existing position marks carry forward.

Strategies return `Target(symbol, weight)` and have no broker dependency:

```python
from moomoo_engine.models import Target

class EqualWeight:
    def on_bar(self, bar):
        return Target(bar.symbol, 0.20)
```

Wire a strategy into `TradingEngine(config, portfolio, strategy, broker, journal)`. See [examples/custom_strategy.py](examples/custom_strategy.py), the [component protocols](src/moomoo_engine/contracts.py), and [CLI composition](src/moomoo_engine/cli.py).

## Performance design

| Choice | Intended benefit | Boundary |
| --- | --- | --- |
| O(1) SMA updates | Avoid rescanning the full window per bar | Python-to-Numba call overhead can dominate tiny updates |
| Native array screening | Keep long numerical loops inside compiled code | First use pays JIT compilation cost |
| GIL-releasing kernels + threads | Share input arrays while running independent numeric jobs | Native kernels benefit; ordinary Python code remains GIL-bound |
| Bounded job submission | Cap executor backlog at worker count | Results still occupy O(parameter count) memory |
| Lazy CSV k-way merge | Avoid concatenating full pandas histories | Holds one open file per symbol |
| Fixed indicator/report buffers | Keep event-engine state independent of history length | Optional audit files grow on disk |
| Shared research price columns | Avoid one history copy per worker | Two contiguous columns and mapped data still consume memory |

The Python event coordinator is deliberately sequential. Numba is applied to numerical work; threading is applied where it can overlap I/O or native computation. This is not an HFT or exchange co-location system. See [performance design and future measurement methodology](docs/performance.md).

## Repository map

```text
config/                        Offline and paper TOML examples
docs/                          Architecture, Moomoo details, performance rationale
examples/custom_strategy.py    A strategy extension
src/moomoo_engine/
    adapters/moomoo.py         SDK boundary, history, streaming, paper execution
    broker.py                  Next-bar simulator and partial fills
    cli.py                     Composition roots and commands
    concurrency.py             Bounded futures and request pacing
    config.py                  Validated settings
    contracts.py               Feed / Strategy / Broker protocols
    engine.py                  Ordered event processing
    feeds.py                   Lazy CSV and seeded synthetic data
    kernels.py                 Cached, GIL-releasing Numba loops
    models.py                  Slotted immutable messages
    performance.py             Online statistics, journal, JSON export
    portfolio.py               Positions and cash ledger
    research.py                Disk-backed exports and concurrent screening
    risk.py                    Sizing, reservations, exposure, drawdown halt
    strategy.py                Moving-average strategy and fixed-size rings
```

## Scope and next steps

Supported scope is long-only, whole-share US equities/ETFs in a single USD ledger, plus fractional single-asset screening. There is no corporate-action engine, settlement calendar, short borrow, margin model, FX ledger, exchange matching engine, persistent recovery, automatic reconnect, or external-trade reconciliation. Research ranking is in-sample; walk-forward validation and out-of-sample analysis remain future work.

No generated report or runtime output is committed as if it were observed.

## Portfolio talking points

- Designed a composable Python trading framework separating alpha, risk, accounting, market data, and execution.
- Implemented Numba numerical kernels and concurrent parameter screening using shared read-only arrays and bounded futures.
- Built streaming CSV ingestion, bounded live-data buffers, online performance statistics, and disk-backed research exports.
- Developed a Moomoo paper-trading adapter with explicit account selection, working-order reservations, and cumulative-fill reconciliation.

These describe implementation choices, not measured production results.

## References and license

- [QSTrader](https://github.com/mhallsmoore/qstrader): inspiration for independent, replaceable research components.
- [Moomoo Python API](https://openapi.moomoo.com/moomoo-api-doc/): external market-data and paper-trading interfaces.
- [Numba compilation options](https://numba.readthedocs.io/en/stable/user/jit.html): native execution, GIL release, and compilation caching.

Released under the [MIT License](LICENSE).
