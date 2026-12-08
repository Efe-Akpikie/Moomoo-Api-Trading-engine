# Performance design

The objective is to reduce avoidable Python overhead and history duplication while keeping components replaceable. No benchmark has been run and no speedup factor is claimed.

## Native computation

The streaming strategy updates rolling sums in O(1) work. Its ring uses `8 * slow` bytes per symbol for closes, plus scalar and Python object overhead. A bar update still crosses Python and Numba, so tiny scalar updates may be dominated by call overhead.

The screening kernel keeps a full single-asset simulation loop in native code with `@njit(cache=True, nogil=True)`. Independent parameter jobs use shared read-only arrays. A user-invoked sweep warms its Numba signature before launching worker threads. There is no nested Numba parallel pool.

Caching can reduce compilation on later processes; software, hardware, and cache availability affect reuse. No JIT work occurs on package import. Event-report elapsed time includes any compilation during the run and is not a benchmark.

## Storage growth

| Component | Storage |
| --- | --- |
| CSV merge | O(symbols), including one open reader/file per symbol |
| Strategy | O(symbols * slow window) |
| Portfolio | O(symbols) |
| Working orders | At most one per symbol through risk admission |
| Push handling | Bounded raw queue, bounded finalized heap, one current candle per symbol |
| Statistics | O(1) summary state, O(report capacity) equity tail |
| Audit output | O(events) disk space, buffered writes |
| CSV-to-NPY | Two streaming passes and a disk-backed structured array |
| Research | O(price count + parameter count + workers) memory |

The NPY maps timestamps/open/close from disk. Screening makes one contiguous float64 open column and one close column, approximately `16 * N` bytes shared across all jobs. The mapped file's resident pages and temporary validation arrays also contribute to peak memory. Mapping is not zero RAM usage. Results grow with the number of parameter pairs.

The core retains no pandas history. The optional SDK returns pandas frames at its boundary; pagination bounds those frames before conversion or writing.

## Future measurement methodology

When validation is in scope, record:

1. Python, NumPy, Numba, SDK, OS, CPU, and physical core count.
2. Exact dataset, universe, windows, observations, trading semantics, and costs.
3. Cold-process elapsed time separately from warmed numerical throughput.
4. Peak RSS, input allocation, worker count, and disk-cache conditions.
5. Equivalent mechanics before comparing end-to-end results with QSTrader.
6. Single-worker and multi-worker results, including small scheduling-bound workloads.

Fractional screening cannot establish an end-to-end advantage over a richer event backtester. Offline kernel throughput says nothing about broker-network latency. Numerical validation, integration checks, and reproducible benchmarks remain future work; none were run for this build.
