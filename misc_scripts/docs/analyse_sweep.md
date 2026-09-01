
## analyse_sweep.py
Parse sweep_logs/, classify every run, generate per-run
queue and latency percentile plots, and plot aggregate results.


Queue logs are discovered by globbing for queue*.log inside each run directory.
Each file is treated as an independent server: KS statistics and classification
are computed separately, and a distinct set of plots is produced for every
(run, server) pair.

Latency/failure data comes from wlgen_proc's own CSV output (Start,Duration,
IsError in nanoseconds), written by sweep.sh to baseline.csv and spike.csv in
each run directory -- not from a separate text log.

Classification logic (Bronson et al. definitions of system states, evaluated
over the last 3 time windows of the load period):

    • Metastable : ANY window has a goodput ratio (successful requests per
                   second, normalized by the request rate actually *offered*
                   to the system at that point in time -- BASELINE_RPS
                   outside the fault-injection window, SPIKE_RPS during it,
                   both read per-run from meta.env) below
                   --goodput-threshold. This is the metastable failure
                   state itself — a permanent overload with ultra-low
                   goodput that (per Bronson et al.) persists even after the
                   triggering fault has been removed.
    • Stable     : no window has ultra-low goodput, AND at least one window's
                   KS statistic is below threshold — i.e. the queueing
                   behaviour has settled back to the low-load baseline. A
                   stable system is one under a low enough load that it
                   recovers fully from temporary overloads.
    • Vulnerable : no window has ultra-low goodput, but every window's KS
                   statistic is at or above threshold — the system is
                   handling the (high) offered load without its goodput
                   collapsing, but its queueing behaviour never returns to
                   the low-load baseline. This matches the "vulnerable"
                   state: high load that is handled fine on its own, but
                   which has not been shown to be low enough to fully
                   recover, and so may be tipped into a metastable failure
                   by a future trigger.

There is no "recovering" state: whether the KS trend happens to be trending
down or not, a system that hasn't (yet) shown a stable baseline-matching
window in the observed tail is classified as vulnerable, not as
provisionally recovering.

## Usage
    ```python3 scripts/analyse_sweep.py --input-dir sweep_logs --output-dir results \
        [--ks-threshold 0.1] [--goodput-threshold 0.5]
```