## analyse_des.py
==========================

Standalone script that:
  1. Walks a base directory looking for experiment subfolders (each containing
     a `data/` folder with `*_exp_results.csv` files).
  2. Reads experiment parameters (rho, rho_fault, fault_duration, sim_time,
     fault_time, ...) out of each experiment's own `run_params.txt` file.
  3. Classifies each experiment as 'stable', 'vulnerable', or 'metastable'
     following the Bronson et al. definitions of system state, evaluated over
     the last 3 time windows of the post-fault load period:

        • Metastable : ANY of the last 3 windows has a goodput ratio below
                        --goodput-threshold. This is the metastable failure
                        state itself -- a permanent overload with ultra-low
                        goodput that (per Bronson et al.) persists even after
                        the triggering fault has been removed.
        • Stable     : no window has ultra-low goodput, AND at least one
                        window's KS statistic (vs. the pre-fault baseline) is
                        below --ks-threshold -- i.e. the queueing behaviour
                        has settled back to the low-load baseline at least
                        once. A stable system is one under a low enough load
                        that it recovers fully from temporary overloads.
        • Vulnerable : no window has ultra-low goodput, but every window's KS
                        statistic is at or above --ks-threshold -- the system
                        handles the (high) offered load without its goodput
                        collapsing, but its queueing behaviour never returns
                        to the low-load baseline. High load that is handled
                        fine on its own, but which has not been shown to be
                        low enough to fully recover, and so may be tipped
                        into a metastable failure by a future trigger.

  4. Generates per‑server diagnostic plots (queue length, latency percentiles,
     goodput over time) for each server in the experiment.
  5. Produces a per‑experiment KS summary bar chart and a 2D vulnerability map
     using the run‑level classification.

## Usage
````
    python analyse_des.py --input-dir /path/to/experiments --output-dir ./plots \
        --ks-threshold 0.1 \
        --goodput-threshold 0.5 \
        --comparison-window 10
```