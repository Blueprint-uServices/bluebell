# Metastability sweep pipeline

Sweeps **request rate x fault duration** at a **fixed fault size**, first in
the Metafor abstract (DES) model, then replays only the
vulnerable/metastable configurations the abstract model found against the
**real, deployed system**, and reports which were confirmed.

This is `des.sh` generalized from a 3D sweep (rho x rho_fault x
fault_duration) to a 2D one (rho x fault_duration, rho_fault fixed), plus
the "sweep.sh" stage `bluebell_run.sh`'s own header comment refers to
("...and then call sweep.sh with the found peak") but never actually
included -- built here as `sweep_real.sh`.

## Single source of truth

**Every** parameter this pipeline uses -- deploy config (threads / queue /
retries / timeout), the trace file the abstract model is built from, the
rho grid, the fixed fault size (rho_fault), fault durations, warmup/tail,
DES simulation params, and classification thresholds/window sizes -- comes
from **one file**:

```
<WIRING_DIR>/sweep.config.json
```

living inside the project's wiring directory, next to `impl/`, `abstract/`,
and `specs/`. Copy `sweep.config.example.json` there and edit it; no script
in this pipeline hardcodes a default for anything that file covers, and no
script takes its own copy of a value another stage also needs (rho_fault in
particular is read once and shared, so the abstract sweep and the
real-system sweep can never test a different fault size than each other by
accident).

There's deliberately no `servers` field: deployed container names are read
directly off the `docker/` subfolder structure inside the build output (see
"Queue-depth data collection" below), rather than a separately-maintained
list that could go stale as services are added, removed, or renamed.

```jsonc
{
  "spec": "metafor",                    // -w flag passed to impl/abstract main.go
  "deploy": {                            // --threads/--queue/--retries/--timeout
    "threads": 1, "queue": 100, "retries": 1, "timeout": 1
  },
  "trace_file": "trace.json",            // -t flag for abstract/main.go; relative to WIRING_DIR
  "sweep": {
    "rho_values": [0.1, 0.2, ..., 0.99], // request-rate grid (dimension 1)
    "rho_fault": 2,                       // FIXED fault size, held constant
    "fault_durations": [10, 20, 30],      // fault-duration grid (dimension 2)
    "warmup": 60, "tail": 60              // seconds before/after the fault window
  },
  "des": {                                // passed straight to the DES python script
    "total_time": 1000000, "step_time": 0.5, "queue_type": "fifo", "dist": "exp"
  },
  "classification": {
    "ks_threshold": 0.1, "goodput_threshold": 0.5,

    "comparison_window": 5,              // analyse_des.py ONLY -- window length in
                                          // SECONDS (baseline + each of its 3 fixed
                                          // post-fault windows)

    "n_windows": 20,                     // analyse_sweep.py ONLY -- window COUNT,
    "settling_window": 3,                // not a duration; window length is derived
    "classification_window": 3           // as (post-load period) / n_windows. See
                                          // "comparison_window vs analyse_sweep.py's
                                          // window params" below.
  },
  "throughput_discovery": {               // stage 0's exponential+binary search
    "start_tput": 50, "max_tput_cap": 1000000, "probe_duration": "4s"
  }
}
```

`lib/load_config.sh` is the only thing that parses this file (via
`lib/print_config_env.py`); every stage sources it and calls
`load_pipeline_config "$WIRING_DIR"`.

### `comparison_window` vs `analyse_sweep.py`'s window params

These are **not the same concept**, despite living in the same
`classification` config block:

- `comparison_window` (`analyse_des.py` only) is a **duration in seconds**.
  It sets the length of the pre-fault baseline window (`[0, comparison_window)`)
  and of each of `analyse_des.py`'s 3 fixed post-fault comparison windows.
- `n_windows` (`analyse_sweep.py` only) is a **window count**, not a
  duration -- each window's length is derived as
  `(post-load period length) / n_windows`, so it automatically scales with
  how long a given run actually is.
- `settling_window` and `classification_window` (`analyse_sweep.py` only)
  are both window *counts* too: `classification_window` is how many of the
  most-recent `n_windows` windows the stable/vulnerable/metastable label
  itself is based on (the analog of `analyse_des.py`'s hardcoded
  `NUM_LOAD_WINDOWS = 3`); `settling_window` feeds only a diagnostic
  tail-slope metric and never affects the label. These used to be hardcoded
  module constants in `analyse_sweep.py` (and, in `classification_window`'s
  case, an inline literal `3` distinct from `settling_window` even though
  both defaulted to 3) -- they're now real CLI flags
  (`--n-windows`/`--settling-window`/`--classification-window`), threaded
  through from this config file, with defaults that reproduce the exact
  original hardcoded behavior.

## Pipeline stages

```
run_pipeline.sh -s WIRING_DIR -r RESULTS_DIR
```

runs all of these in order:

| Stage | Script | What it does |
|---|---|---|
| 0 | `discover_peak.sh` | Deploys the real system, finds its peak throughput (exponential + binary search, same algorithm as `bluebell_run.sh`) |
| 0b | `build_abstract.sh` | Builds the `*_metafor_des_dsl.py` abstract-model script from the wiring dir's spec + trace file (called automatically by stage 1) |
| 1 | `sweep_abstract.sh` | 2D sweep (rho x fault_duration, fixed rho_fault) in the abstract model; classifies every point with `analyse_des.py` -> `classification_results.csv` |
| 2 | `select_configs.py` | Filters to `label in {vulnerable, metastable}` -> `candidate_configs.csv` |
| 3 | `sweep_real.sh` | Deploys the real system once; replays only the selected configs against it; classifies with `analyse_sweep.py` |
| 4 | `compare_results.py` | Joins the abstract prediction and the real-system result for each candidate config; reports which were confirmed |

**How stage 3 applies load**, taken from the reference `sweep.sh`: the
fault isn't a second, independent load stream -- baseline traffic keeps
running underneath it, so only the *incremental* delta needs to be issued
to reach the fixed fault target:

```
baseline_rps = rho        * peak_throughput
spike_rps    = rho_fault  * peak_throughput     (target TOTAL rate during the fault)
spike_delta  = spike_rps - baseline_rps          (what's actually issued as the "spike")
```

If `spike_delta <= 0` for a given candidate (baseline already at/above the
fixed fault target), that run is skipped, matching the reference script.

Each stage is also runnable standalone (see `-h`/header comments in each
file) if you want to e.g. re-run just the real-system sweep after tweaking
`sweep.config.json`'s `deploy` block, without re-running the abstract sweep.

Final output: `$RESULTS_DIR/confirmed_metastability_report.csv`, with one
row per candidate config: `rho`, `fault_duration`, `abstract_label`,
`real_label`, `confirmed` (bool), plus everything `analyse_des.py` and
`analyse_sweep.py` produce along the way (plots, per-run CSVs, etc.) under
`$RESULTS_DIR/des_analysis/` and `$RESULTS_DIR/real_analysis/`.

## Queue-depth data collection

`analyse_sweep.py` classifies real-system runs by comparing each server's
**queue-length distribution** during/after the fault against its own
pre-fault baseline. This is a one-shot post-run collection, not a live
poller, taken directly from the reference `sweep.sh` this pipeline was
built against: each server already logs queue-depth lines (tagged `LOG`,
in the `elapsed=<seconds> queue_size=<int>` format `analyse_sweep.py`
expects) to its own stdout/stderr over the course of a run, so after each
run finishes, `lib/collect_queue_logs.sh` just does

```
docker logs <container> 2>&1 | grep LOG > queue_<container>.log
```

Container names are read directly from the build directory: Blueprint's
generated `<BUILD_DIR>/docker/` has one subfolder per deployed container,
and the folder name **is** the container name, so this is a plain
`find <BUILD_DIR>/docker -mindepth 1 -maxdepth 1 -type d` rather than a
`sweep.config.json` field to keep in sync as services change. Containers
that produce no `LOG`-tagged output (e.g. a Jaeger or workload-generator
sidecar that also has its own `docker/` subfolder) just end up with an
empty queue log, which `analyse_sweep.py` skips harmlessly.

## Requirements

- `go`, `docker` + `docker compose` (same as `bluebell_run.sh`)
- `python3` with `pandas`, `numpy`, `scipy`, `matplotlib` (same as
  `analyse_des.py` / `analyse_sweep.py`)
- `bash` >= 4 (uses `mapfile`, associative-free but relies on `<<<` and
  `read -a`)

## Files

```
sweep.config.example.json   -- config schema; copy into your wiring dir as sweep.config.json
discover_peak.sh              -- stage 0
build_abstract.sh             -- stage 0b
sweep_abstract.sh              -- stage 1
select_configs.py              -- stage 2
sweep_real.sh                    -- stage 3
compare_results.py               -- stage 4
run_pipeline.sh                   -- orchestrates all of the above
analyse_des.py, analyse_sweep.py  -- analyse_des.py is unmodified, as provided;
                                       analyse_sweep.py's N_WINDOWS/SETTLING_WINDOW/
                                       classification lookback are now CLI flags
                                       instead of hardcoded constants (see above)
reference_sweep.sh                 -- the sweep.sh bluebell_run.sh alluded to; the
                                       template stage 3's data-collection mechanism
                                       (queue logs, additive spike, meta.env schema,
                                       archiving) is taken from, kept for reference
lib/load_config.sh                 -- sources sweep.config.json into shell vars
lib/print_config_env.py             -- JSON -> KEY=VALUE flattener used by load_config.sh
lib/collect_queue_logs.sh            -- docker-logs-based queue-depth collection
lib/ensure_venv.sh                    -- shared analysis-dependency venv bootstrap
```
