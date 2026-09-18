# `analyse_sweep.py`

## Purpose

Parses `sweep_logs/` (real-system data produced by `sweep_real.sh`),
classifies every run, generates per-run queue and latency percentile
plots, and plots aggregate vulnerability results.

Queue logs are discovered by globbing for `queue*.log` inside each run
directory. Each file is treated as an independent server: KS statistics
and classification are computed separately, and a distinct set of plots is
produced for every `(run, server)` pair.

Latency/failure data comes from `wlgen_proc`'s own CSV output
(`Start,Duration,IsError` in nanoseconds), written by `sweep_real.sh` to
`baseline.csv` and `spike.csv` in each run directory — not from a separate
text log.

## Classification logic

The same logic used by `analyse_des.py` (see `docs/analyse_des.py.md`): a
fixed pre-fault baseline window is compared against a fixed post-fault
comparison window via a single KS statistic — no sub-windowing.

- **Pre-fault baseline window**: always `[0, pre_fault_baseline_window)`
- **Post-fault comparison window**: always
  `[total_duration_s - post_fault_comparison_window, total_duration_s)` —
  i.e. it always ends at the experiment's end time (`total_duration_s`,
  read from `meta.env`'s `TOTAL_DURATION_S` — the total time the baseline
  load was run for), regardless of when the fault itself occurred.

- **Metastable**: the comparison window's goodput ratio (successful
  requests per second, normalized by the request rate actually *offered*
  to the system at that point in time — `BASELINE_RPS` outside the
  fault-injection window, `SPIKE_RPS` during it, both read per-run from
  `meta.env`) is below `--goodput-threshold`. This is the metastable
  failure state itself — a permanent overload with ultra-low goodput that
  (per Bronson et al.) persists even after the triggering fault has been
  removed.
- **Stable**: goodput is fine, AND the comparison window's KS statistic
  (vs. the pre-fault baseline) is below `--ks-threshold` — i.e. the
  queueing behaviour has settled back to the low-load baseline by the end
  of the experiment.
- **Vulnerable**: goodput is fine, but the KS statistic is at or above
  threshold — the system handles the (high) offered load without its
  goodput collapsing, but its queueing behaviour never returns to the
  low-load baseline by the end of the run.

## Usage

```
python3 analyse_sweep.py --input-dir sweep_logs --output-dir results \
    [--ks-threshold 0.1] [--goodput-threshold 0.5] \
    [--pre-fault-baseline-window 10] [--post-fault-comparison-window 10]
```

## Line-by-line notes

- **Line 2**: module docstring kept minimal — `main`'s `argparse` uses a
  separate literal description string (line 650), not `__doc__`, so this
  isn't functionally load-bearing; kept short anyway for anyone doing
  `pydoc analyse_sweep`.
- **Lines 16–19**: `DEFAULT_PRE_FAULT_BASELINE_WINDOW`/
  `DEFAULT_POST_FAULT_COMPARISON_WINDOW` match `analyse_des.py`'s defaults
  exactly (10.0s each) — both scripts are meant to be driven by the same
  config values (`sweep.config.json`'s `classification` block).
- **Lines 22–56, `parse_wlgen_csv`**: converts `wlgen_proc`'s raw
  nanosecond `Start`/`Duration`/`IsError` columns into
  `(elapsed_s, completion_s, latency_ms, success)` arrays, normalized so
  `elapsed_s` starts at 0 for the earliest request in the file. Returns
  four empty arrays (not `None`) on any parse failure, so callers don't
  need special-case handling for a missing/malformed CSV.
- **Lines 58–71, `parse_queue_log`**: regex-extracts
  `elapsed=<float> queue_size=<int>` pairs from a `queue*.log` file (the
  format `lib/collect_queue_logs.sh` produces — see
  `docs/lib_collect_queue_logs.sh.md`), silently skipping lines that don't
  match rather than erroring.
- **Lines 78–86, `load_meta`**: a bare `KEY=VALUE` parser for `meta.env`
  (no quoting/escaping support needed since `sweep_real.sh` only ever
  writes simple numeric values there).
- **Lines 211–288, `classify_run`**: the core classification for one
  `(run, server)` pair.
  - **Lines 227–229**: baseline window guard — if
    `pre_fault_baseline_window` would extend past when the fault starts
    (`load_offset_s`), the run is skipped (returns `None`) rather than
    silently computing a baseline contaminated by fault-time data.
  - **Lines 231–233**: comparison window guard — symmetric check that the
    window doesn't start before the fault has actually ended.
  - **Line 246**: the single KS statistic — `ks_2samp` between the
    baseline queue-depth sample and the comparison-window sample.
  - **Lines 248–261**: goodput ratio over the comparison window. The
    `capacity` calculation (lines 256–259) blends `baseline_rps` and
    `spike_rps` by how much of the comparison window actually overlaps the
    fault-injection interval — in the typical case the comparison window
    sits well after the fault has ended, so `overlap` is 0 and capacity is
    just `window_duration_s * baseline_rps`.
  - **Lines 263–268**: the three-way label decision — metastable takes
    priority over stable/vulnerable, matching `analyse_des.py`'s ordering
    (see `docs/analyse_des.py.md`).
- **Lines 290–417, `_process_run`**: per-run worker (invoked in a
  subprocess by `load_sweep`, line 420). Loads `meta.env`, both wlgen CSVs,
  and every `queue*.log` file for the run, then calls `classify_run` once
  per queue log (i.e. once per server).
  - **Lines 307–313**: a missing `TOTAL_DURATION_S` in `meta.env` skips the
    run outright with an explanatory message, rather than guessing a
    fallback "end" time — see the "Trace capture" analog in
    `docs/sweep_real.sh.md` for why this field must always be present.
  - **Lines 343–350**: a sanity check (not a hard failure) — if the
    observed last request completion time differs substantially from the
    declared `TOTAL_DURATION_S`, this is logged as a warning, since it
    might indicate a run that didn't complete as expected, but the
    classification still proceeds using the declared value.
  - **Lines 356–359**: a run with zero `queue*.log` files is skipped with
    an explicit message — this is the primary failure mode if
    `lib/collect_queue_logs.sh` couldn't find/read the expected containers.
- **Lines 420–457, `load_sweep`**: fans `_process_run` out across a
  `ProcessPoolExecutor`, one task per run directory, and concatenates all
  the resulting per-`(run, server)` records into a single DataFrame. This
  is the function `compare_results.py` also imports and calls directly
  (see `docs/compare_results.py.md`).
- **Lines 457–595, `plot_vulnerability_analysis`**: renders one
  vulnerability-map PNG per `(server, timeout)` combination found in the
  data, using `scipy.interpolate.griddata` to turn the discrete
  `(baseline_rps, fault_duration_s) -> label` points into a filled contour
  region.
- **Lines 598–616, `build_window_debug_df`**: projects the classification
  DataFrame down to just the columns relevant for debugging one run's
  window placement and outcome — one row per `(run, server)`, not one row
  per window (there's only one comparison window now).
- **Lines 636–646, `_build_experiment_label`**: builds the
  human-readable title fragment and filename-safe slug (from
  queue/retries/timeout/thread-count) used in plot titles and filenames,
  so plots from different deploy configs don't overwrite each other.
- **Lines 649–750, `main`**: CLI entry point. `--debug-windows` (around
  line 700) triggers `print_window_debug`/`build_window_debug_df` output;
  everything else is threaded straight into `load_sweep`.
