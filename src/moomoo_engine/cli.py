"""CLI entry points. Only accounts/history/paper instantiate OpenD contexts."""

import argparse
from dataclasses import replace
from datetime import date
from itertools import islice, product
import json
import logging
from pathlib import Path
import sys

from .broker import SimulatedBroker
from .config import EngineConfig
from .engine import TradingEngine
from .feeds import CSVFeed, SyntheticFeed, record_csv
from .performance import Journal, write_report
from .portfolio import Portfolio
from .strategy import MovingAverageCross

logger = logging.getLogger(__name__)


def positive_int(value: str) -> int:
    result = int(value)
    if result < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return result


def print_summary(report: dict, destination: Path) -> None:
    print(json.dumps({
        key: report[key] for key in (
            "source", "bars_processed", "orders_submitted", "fills", "final_equity",
            "total_return", "max_drawdown", "sharpe_zero_risk_free", "risk_halted",
        )
    }, indent=2))
    print(f"Report: {destination.resolve()}")


def local_session(args: argparse.Namespace, config: EngineConfig) -> None:
    output = args.output
    if args.command == "demo":
        feed = SyntheticFeed(config.symbols, args.bars, config.seed)
    else:
        feed = CSVFeed(args.data, config.symbols)
    if args.command == "demo" and args.save_data:
        feed = record_csv(feed, args.save_data, config.symbols)
    portfolio = Portfolio(config.initial_cash, config.symbols)
    with Journal(output / "events.jsonl") as journal:
        engine = TradingEngine(
            config, portfolio, MovingAverageCross(config.symbols, config.strategy),
            SimulatedBroker(config.execution, portfolio), journal,
        )
        report = engine.run(feed, source="synthetic" if args.command == "demo" else "csv")
    destination = output / "report.json"
    write_report(destination, report)
    print_summary(report, destination)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="Modular Moomoo research and paper-trading engine")
    root.add_argument("--config", type=Path, help="TOML configuration (before the command)")
    root.add_argument("--verbose", action="store_true")
    commands = root.add_subparsers(dest="command", required=True)

    demo = commands.add_parser("demo", help="Offline seeded synthetic daily-bar session")
    demo.add_argument("--bars", type=positive_int, default=1500)
    demo.add_argument("--save-data", type=Path, help="Optionally export the fictional OHLCV bars")
    demo.add_argument("--output", type=Path, default=Path("artifacts/demo"))

    backtest = commands.add_parser("backtest", help="Stream local per-symbol OHLCV CSV files")
    backtest.add_argument("--data", type=Path, required=True)
    backtest.add_argument("--output", type=Path, default=Path("artifacts/backtest"))

    history = commands.add_parser("history", help="Download paginated Moomoo history to CSV")
    history.add_argument("--start", required=True, type=date.fromisoformat)
    history.add_argument("--end", required=True, type=date.fromisoformat)
    history.add_argument("--interval", choices=("K_DAY", "K_1M", "K_5M", "K_15M", "K_60M"), default="K_DAY")
    history.add_argument("--workers", type=positive_int, default=2)
    history.add_argument("--output", type=Path, default=Path("data/history"))

    commands.add_parser("accounts", help="List accounts through OpenD (read only)")

    paper = commands.add_parser("paper", help="Closed-minute-bar strategy on an explicit paper account")
    paper.add_argument("--frames", type=positive_int, default=120)
    paper.add_argument("--output", type=Path, default=Path("artifacts/paper"))

    export = commands.add_parser("export-prices", help="Convert a symbol's CSV to a disk-backed NPY")
    export.add_argument("--data", type=Path, required=True)
    export.add_argument("--symbol", required=True)
    export.add_argument("--output", type=Path, required=True)

    sweep = commands.add_parser("sweep", help="Concurrent single-asset Numba parameter screening")
    sweep.add_argument("--prices", type=Path, required=True)
    sweep.add_argument("--fast", nargs="+", type=positive_int, default=[5, 10, 20])
    sweep.add_argument("--slow", nargs="+", type=positive_int, default=[40, 80, 120])
    sweep.add_argument("--workers", type=positive_int, default=4)
    sweep.add_argument("--fee-bps", type=float, default=1.0)
    sweep.add_argument("--output", type=Path, default=Path("artifacts/sweep.json"))
    return root


def dispatch(args: argparse.Namespace, config: EngineConfig) -> None:
    if args.command in {"demo", "backtest"}:
        local_session(args, config)
    elif args.command == "history":
        from .adapters.moomoo import MoomooHistoryDownloader
        if args.start > args.end:
            raise ValueError("start must precede end")
        paths = MoomooHistoryDownloader(config.moomoo).download(
            config.symbols, args.start.isoformat(), args.end.isoformat(), args.output,
            interval=args.interval, workers=args.workers,
        )
        for path in paths:
            print(path.resolve())
    elif args.command == "accounts":
        from .adapters.moomoo import list_accounts
        # Account identifiers are intentionally displayed only for this explicit command.
        for account in list_accounts(config.moomoo):
            print(f"{account['acc_id']}  {account['trd_env']}  {account.get('sim_acc_type', '')}")
    elif args.command == "paper":
        from .adapters.moomoo import MoomooBarFeed, MoomooPaperBroker
        with MoomooPaperBroker(config.moomoo, config.execution) as broker:
            actual = replace(config, initial_cash=broker.initial_cash)
            portfolio = Portfolio(actual.initial_cash, actual.symbols)
            with Journal(args.output / "events.jsonl") as journal:
                engine = TradingEngine(
                    actual, portfolio, MovingAverageCross(actual.symbols, actual.strategy),
                    broker, journal,
                )
                with MoomooBarFeed(actual.moomoo, actual.symbols) as feed:
                    report = engine.run(islice(feed, args.frames), source="moomoo-paper")
            destination = args.output / "report.json"
            write_report(destination, report)
            print_summary(report, destination)
    elif args.command == "export-prices":
        from .research import csv_to_prices
        if args.symbol not in config.symbols:
            raise ValueError("symbol must be in the configured universe")
        count = csv_to_prices(args.data, args.symbol, args.output)
        print(f"Wrote {count} bars to {args.output.resolve()}")
    elif args.command == "sweep":
        from .research import ParameterSweep
        pairs = [(f, s) for f, s in product(sorted(set(args.fast)), sorted(set(args.slow))) if f < s]
        if not pairs:
            raise ValueError("No pairs satisfy fast < slow")
        research = ParameterSweep(args.prices)
        results = research.run(
            pairs, workers=args.workers, initial_cash=config.initial_cash,
            target_weight=config.strategy.target_weight, fee_bps=args.fee_bps,
            slippage_bps=config.execution.slippage_bps, periods_per_year=config.periods_per_year,
        )
        write_report(args.output, {
            "model": "single-asset fractional regime-change screening; not the event backtester",
            "prices": str(args.prices), "bars": int(research.closes.size),
            "initial_cash": config.initial_cash, "target_weight": config.strategy.target_weight,
            "fee_bps": args.fee_bps, "slippage_bps": config.execution.slippage_bps,
            "periods_per_year": config.periods_per_year, "results": results,
        })
        print(json.dumps(results[:5], indent=2))
        print(f"Full sweep: {args.output.resolve()}")


def main() -> None:
    root = parser()
    args = root.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        config = EngineConfig.from_toml(args.config) if args.config else EngineConfig()
        dispatch(args, config)
    except KeyboardInterrupt:
        logger.warning("Session interrupted; inspect paper orders if connected")
        sys.exit(130)
    except Exception:
        logger.exception("Session failed")
        sys.exit(1)
