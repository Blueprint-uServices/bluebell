# `analyse_des.py`

## Purpose

Classifies Metafor DES abstract-model experiments (produced by
`sweep_abstract.sh`) as `stable`/`vulnerable`/`metastable`, following the
Bronson et al. definitions of system state, by comparing a fixed pre-fault
baseline window against a fixed post-fault comparison window:

- **Pre-fault baseline window**: always `[0, pre_fault_baseline_window)`
- **Post-fault comparison window**: always
  `[sim_time - post_fault_comparison_window, sim_time)` — i.e. it always
  ends at the experiment's end time (`sim_time`), regardless of when the
  fault itself occurred.

A single KS statistic (queueing/latency behaviour in the comparison window
vs. the baseline window) and a single goodput ratio (over the comparison
window) drive the classification — no sub-windowing:

- **Metastable**: the comparison window's goodput ratio is below
  `--goodput-threshold`. This is the metastable failure state itself — a
  permanent overload with ultra-low goodput that (per Bronson et al.)
  persists even after the triggering fault has been removed.
- **Stable**: goodput is fine, AND the comparison window's KS statistic (vs.
  the pre-fault baseline) is below `--ks-threshold` — i.e. the queueing
  behaviour has settled back to the low-load baseline by the end of the
  experiment. A stable system is one under a low enough load that it
  recovers fully from temporary overloads.
- **Vulnerable**: goodput is fine, but the KS statistic is at or above
  `--ks-threshold` — the system handles the (high) offered load without its
  goodput collapsing, but its queueing behaviour never returns to the
  low-load baseline by the end of the run. High load that is handled fine
  on its own, but which has not been shown to be low enough to fully
  recover, and so may be tipped into a metastable failure by a future
  trigger.

Also generates per-server diagnostic plots (queue length, latency
percentiles, goodput over time) for each server in the experiment, a
per-experiment KS summary bar chart, and a 2D vulnerability map using the
run-level classification.

`analyse_sweep.py` (see `docs/analyse_sweep.py.md`) uses the exact same
classification logic, driven by the exact same
`pre_fault_baseline_window`/`post_fault_comparison_window` config values —
this is the reference implementation the real-system script mirrors.

## Usage

```
python analyse_des.py --input-dir /path/to/experiments --output-dir ./plots \
    --ks-threshold 0.1 \
    --goodput-threshold 0.5 \
    --pre-fault-baseline-window 10 \
    --post-fault-comparison-window 10
```

## Line-by-line notes

- **Line 2**: module docstring kept minimal — `main`'s `argparse` builds
  its own description string (line 602), not `__doc__`, so this isn't
  functionally load-bearing.
- **Lines 19–37, `CSV_COLUMNS`**: the fixed column schema of the raw
  `*_exp_results.csv` files the DES simulator writes — one row per
  request/event, no header row in the file itself, so this list supplies
  the names.
- **Lines 48–54, `find_experiment_dirs`**: an experiment directory is
  identified by containing a `data/` subfolder with at least one
  `*_exp_results.csv` file — this is what lets `sweep_abstract.sh`'s
  per-`(rho, fault_duration)` run directories be discovered generically.
- **Lines 57–91, `load_run_params`**: parses `run_params.txt` (written by
  `sweep_abstract.sh` — see `docs/sweep_abstract.sh.md`) into a dict,
  coercing numeric-looking values to `float`. Requires `sim_time`,
  `fault_time`, and `fault_duration` (`REQUIRED_RUN_PARAMS`, line 45) to be
  present, skipping the experiment with a named-fields message if not.
- **Lines 93–133, `load_experiment_events`**: reads and concatenates every
  `*_exp_results.csv` in an experiment's `data/` directory (there's one per
  server) into a single sorted-by-timestamp DataFrame, coercing to numeric
  and dropping rows with unparseable `timestamp`/`latency`/`dropped`.
- **Lines 136–154, `_window_drops_by_server`**: for a given time window,
  computes `(n_dropped, n_total)` per server by diffing the *cumulative*
  `dropped` counter's value at the window's start vs. end — this is why it
  looks up the last known `dropped` value strictly before the window
  starts (line 145) rather than assuming it starts at 0.
- **Lines 157–164, `window_goodput_ratio`**: aggregates
  `_window_drops_by_server`'s per-server counts into one whole-experiment
  goodput ratio for the window.
- **Lines 167–173, `window_goodput_by_server`**: same underlying data, but
  keeps per-server ratios separate — this is what lets
  `classify_experiments` catch a single struggling server rather than
  averaging it away against healthy ones.
- **Lines 176–182, `window_ks_statistic`**: the actual `ks_2samp` call
  between a baseline latency sample and a window's latency sample, guarded
  by `MIN_SAMPLES` (line 43, = 10) on both sides.
- **Lines 185–277**: three plotting functions (`plot_queue_vs_time`,
  `plot_latency_percentiles_vs_time`, `plot_goodput_vs_time`) — all purely
  diagnostic, called once per server from `classify_experiments`, no effect
  on classification.
- **Lines 279–397, `classify_experiments`**: the main per-experiment loop.
  - **Lines 301–307**: baseline-window overlap guard — if
    `pre_fault_baseline_window` would extend past `fault_time`, the
    experiment is skipped rather than computing a baseline contaminated by
    fault-time data.
  - **Lines 309–315**: comparison-window overlap guard — symmetric check
    that the window doesn't start before the fault has actually ended.
  - **Lines 331–339**: `worst_server_goodput`/`worst_server_id` — the
    minimum per-server goodput ratio in the comparison window, and which
    server it belongs to; falls back to the aggregate ratio if
    per-server data isn't available.
  - **Lines 348–353**: the three-way label decision — metastable (goodput
    collapse) takes priority over the KS-based stable/vulnerable split.
  - **Lines 355–371, `rec`**: the record appended to the results
    DataFrame — this is what becomes a row in `classification_results.csv`
    (see `docs/select_configs.py.md` for the columns it reads:
    `rho`, `rho_fault`, `fault_duration`, `fault_duration_pct`, `label`).
- **Lines 401–472, `plot_ks_summary`**: renders a bar chart of every
  experiment's `ks` value, colored by label, with the threshold line drawn
  in, plus a printed summary table.
- **Lines 474–599, `plot_vulnerability_analysis`**: same
  `griddata`-based contour-map approach as `analyse_sweep.py`'s function of
  the same name (see `docs/analyse_sweep.py.md`) — renders the 2D
  vulnerability map (rho × fault_duration_pct, optionally split by
  `rho_fault`).
- **Lines 601–712, `main`**: CLI entry point — parses arguments, calls
  `classify_experiments`, writes `classification_results.csv`, and
  produces `plot_ks_summary`/`plot_vulnerability_analysis` output.
