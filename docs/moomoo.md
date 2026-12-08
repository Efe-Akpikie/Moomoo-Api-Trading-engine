# Moomoo integration

The optional `moomoo-api` distribution exposes the `moomoo` module. Only the explicitly invoked `accounts`, `history`, and `paper` commands connect to OpenD. The implementation is based on official interfaces and has not been validated against an installed SDK or OpenD instance.

## Interfaces

| Interface | Use |
| --- | --- |
| [OpenSecTradeContext](https://openapi.moomoo.com/moomoo-api-doc/en/trade/base.html) | US securities context and brokerage selection |
| [get_acc_list](https://openapi.moomoo.com/moomoo-api-doc/en/trade/get-acc-list.html) | Explicit SIMULATE account selection |
| [accinfo_query](https://openapi.moomoo.com/moomoo-api-doc/en/trade/get-funds.html) | Starting cash requested in USD |
| [position_list_query](https://openapi.moomoo.com/moomoo-api-doc/en/trade/get-position-list.html) | Flat-start requirement |
| [request_history_kline](https://openapi.moomoo.com/moomoo-api-doc/en/quote/request-history-kline.html) | Paginated unadjusted history |
| [CurKlineHandlerBase](https://openapi.moomoo.com/moomoo-api-doc/en/quote/update-kl.html) | Minute-candle pushes |
| [place_order](https://openapi.moomoo.com/moomoo-api-doc/en/trade/place-order.html) | Paper limit orders with client remarks |
| [order_list_query](https://openapi.moomoo.com/moomoo-api-doc/en/trade/get-order-list.html) | Cumulative quantities, prices, and status |
| [modify_order](https://openapi.moomoo.com/moomoo-api-doc/en/trade/modify-order.html) | Cancellation requests |

## Candle finalization

A push may repeatedly update an unfinished candle. The consumer retains the latest version per symbol and finalizes it only when a later timestamp arrives. Updates replace the current candle; older snapshots are ignored after advancement.

The minimum forming timestamp across the universe is a watermark. Only finalized candles older than that watermark reach the engine. This orders frames across symbols but introduces latency; quiet or halted symbols can stall the universe. Bounded storage and a no-progress timeout stop the session before memory grows indefinitely.

There is no timer-based guess that a candle has closed. A session's last candle may remain un-emitted until the next session; the default timeout will halt first. This is a supervised regular-session paper demonstration adapter with no exchange-calendar scheduler. Expect at least one subsequent candle before a strategy sees a bar.

Overflow, malformed bars, subscription failures, late closed candles, or stalled-watermark timeout terminate the feed. There is no automatic backfill or reconnect. Cleanup requests cancellation of tracked orders.

## Execution and reconciliation

Startup requires a SIMULATE account, zero positions, and no working orders. Every trade call explicitly carries the account ID and `TrdEnv.SIMULATE`. There is no real-money or unlock-trade path.

Orders use `OrderType.NORMAL`, `TimeInForce.DAY`, and regular-session execution. Prices round to a cent, downward for buys and upward for sells. This simplified convention has no instrument-specific tick-size resolver. Passive reference-close limits may remain unfilled when the offline market-fill simulator would trade.

Polling occurs on completed market frames using cached order queries. For cumulative quantity `q` and average price `p`:

```text
new quantity = q - previous q
new notional = q * p - previous cumulative notional
new price    = new notional / new quantity
```

Repeated snapshots add no fills. Partial fills remain reserved until terminal status. Age-based cancellation keeps orders tracked until a later poll confirms termination. Commissions are local estimates. Manual account activity after startup is not reconciled.

Moomoo may deliver callbacks before a synchronous submission returns. This adapter uses cumulative queries after an acknowledged submission instead of callback arrival order. Ambiguous submissions stop without retry. An order whose acknowledgement was lost may have reached the broker and may not be tracked for cleanup; inspect the account before restarting.

## Shutdown and recovery

Cleanup requests cancellation and closes contexts, including on Ctrl+C. It does not await terminal cancellation or consume final racing fills. Failures surface for inspection. Holdings remain open.

The report reflects locally processed data, not necessarily post-cancellation broker state. A restart with residual positions or orders is refused. Persistent order recovery and crash-safe event replay are not implemented. Use a dedicated paper account and reconcile manually between sessions.

Generated data and artifacts are Git-ignored. Reports can contain the paper account ID and OpenD host from session configuration; consider that before sharing local artifacts.
