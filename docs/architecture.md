# Architecture and event semantics

## Component boundaries

`contracts.py` defines structural protocols. A strategy implements `on_bar`; it need not inherit from a framework base class. A feed yields tuples of completed `Bar` messages sharing one timestamp. A broker accepts signed whole-share orders and returns fills. The engine composes these with a portfolio ledger and a risk manager.

The default strategy is long/flat moving-average crossover. Each symbol owns one float64 ring of `slow` closes, two rolling sums, and scalar indices. The Numba update subtracts expired values before overwriting the ring slot. After warmup, the strategy emits target weights every configured rebalance interval. Flat signals target zero; equal averages select flat.

`Target`, `Order`, `Fill`, and `Bar` are immutable slotted dataclasses. Prices and accounting use float64/Python floats, rather than decimal-exact broker-statement arithmetic. Quantities are signed integer shares throughout the event engine.

## One frame through the engine

1. Validate strictly increasing frame time, equal timestamps, distinct symbols, and universe membership.
2. Poll fills on existing orders. The simulator fills only on a later bar of the same symbol, at its opening price plus adverse slippage.
3. Apply fills to cash, average cost, realized P&L, commissions, and turnover.
4. Mark all supplied symbols at their completed closes. Missing instruments retain their last marks.
5. Update the equity peak and drawdown halt. A latched halt requests cancellation and blocks new orders for the session.
6. Visit strategies in alphabetic symbol order. Size targets using the ledger and outstanding orders.
7. Journal intent, submit once, and journal acknowledgement. Submission errors abort instead of retrying ambiguous orders.
8. Update online statistics once per frame and stream an equity event.

Close-derived decisions cannot fill at that same close in the simulator. All closing marks in a frame update before any new target is sized. There is no intrabar signal processing.

## Portfolio and risk

The portfolio starts with cash and zero positions. Buys update weighted average cost; sells realize P&L against average cost. Equity includes cash and marked holdings. Realized P&L excludes commissions, which are tracked and debited separately. Total return includes unrealized P&L. Session end does not force liquidation.

Sizing converts weights into whole shares, caps position weight and order notional, and clips purchases to cash and gross capacity. Working buys reserve reference notional, configured slippage, and estimated fees. Pending sells do not fund buys until they fill. A symbol may have one outstanding order, including partial fills or pending cancellation.

These are order-admission controls. Market moves can push existing exposure above a configured percentage. The simulator also clips buys to affordable shares at the actual simulated fill price, preventing a price gap from spending absent cash. The admission-time cash buffer is not guaranteed through a gap.

## Simulation mechanics

- Orders begin working after the strategy's completed bar.
- Each later bar offers `floor(volume * max_volume_participation)` shares of capacity.
- Orders can fill across multiple bars, with adverse slippage at each opening price.
- Minimum commission applies once per order across partial fills. Subsequent fills debit only incremental estimated fees.
- Lifetimes count eligible bars of the order's symbol. Remaining shares expire after `order_ttl_bars` attempts.
- Orders without a subsequent bar never fill. Session cleanup cancels the remainder.

This is a liquidity approximation. Simulated fills may lie outside observed OHLC after slippage. It does not reconstruct the order book, repair data gaps, or adjust corporate actions.

## Concurrency and failure boundaries

Only the consumer engine mutates accounting state. SDK handlers enqueue messages. History workers own separate quote contexts and share a request pacer. Research threads share read-only arrays while compiled loops release the GIL. At most `workers` jobs are submitted at a time.

The push queue and finalized-candle heap are bounded. Overflow, invalid data, or a stalled universe watermark stops the session. No reconnect or automatic recovery is attempted.

The buffered JSONL journal is a research trace, not a durable transaction log: there is no fsync, event replay, persistent order registry, or crash recovery. Exceptions may leave a partial journal without a final report.

Statistics use Welford's online moments of simple frame returns, zero-risk-free Sharpe, and running peak drawdown. The first observation compares the first marked equity to starting cash. Only the last `report_capacity` equity points remain in memory; summary statistics cover the full run. Annualization assumes the configured observation frequency.

Shutdown requests cancellation and closes the journal. The Moomoo report is the ledger at the last processed frame; terminal cancellation state and racing fills require manual account reconciliation.
