"""Native numerical loops; deliberately avoid fastmath for accounting values."""

from numba import njit


@njit(cache=True, nogil=True)
def update_sma(ring, index, count, fast_sum, slow_sum, value, fast, slow):
    """O(1) update with a fixed slow-window float64 ring."""
    if count >= fast:
        fast_sum -= ring[(index - fast) % slow]
    if count >= slow:
        slow_sum -= ring[index]
    ring[index] = value
    fast_sum += value
    slow_sum += value
    return (index + 1) % slow, count + 1, fast_sum, slow_sum


@njit(cache=True, nogil=True)
def crossover_research(opens, closes, fast, slow, initial_cash, weight, fee_bps, slip_bps):
    """Single-asset screening: close signal -> next open, fractional allocation.

    Deliberately separate from the whole-share, volume-aware event simulator.
    Returns final equity, max drawdown, number of executions, and return moments.
    """
    cash = initial_cash
    shares = 0.0
    fast_sum = 0.0
    slow_sum = 0.0
    desired_weight = 0.0
    peak = initial_cash
    previous = initial_cash
    max_dd = 0.0
    executions = 0
    mean = 0.0
    m2 = 0.0
    fee = fee_bps / 10_000.0
    slip = slip_bps / 10_000.0
    for i in range(closes.size):
        if i > 0:
            equity_open = cash + shares * opens[i]
            desired_shares = equity_open * desired_weight / opens[i]
            delta = desired_shares - shares
            # Only trade regime changes: avoid implicit per-bar rebalancing.
            if desired_weight == 0.0 and shares > 0.0:
                price = opens[i] * (1.0 - slip)
                cash += shares * price * (1.0 - fee)
                shares = 0.0
                executions += 1
            elif desired_weight > 0.0 and shares == 0.0 and delta > 0.0:
                price = opens[i] * (1.0 + slip)
                shares = min(delta, cash / (price * (1.0 + fee)))
                cash -= shares * price * (1.0 + fee)
                executions += 1
        fast_sum += closes[i]
        slow_sum += closes[i]
        if i >= fast:
            fast_sum -= closes[i - fast]
        if i >= slow:
            slow_sum -= closes[i - slow]
        if i + 1 >= slow:
            desired_weight = weight if fast_sum / fast > slow_sum / slow else 0.0
        equity = cash + shares * closes[i]
        peak = max(peak, equity)
        max_dd = max(max_dd, 1.0 - equity / peak)
        change = equity / previous - 1.0
        count = i + 1
        step = change - mean
        mean += step / count
        m2 += step * (change - mean)
        previous = equity
    return previous, max_dd, executions, mean, m2
