# Metastability sweep pipeline (Refactor of misc_scripts using Claude)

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
retries / timeout), the rho grid, the fixed fault size (rho_fault), fault
durations, warmup/tail, DES simulation params, and classification
thresholds/window sizes -- comes from **one file**:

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

There's also no `trace_file` field: the trace file the abstract model is
built from lives at a fixed path, `<WIRING_DIR>/abstract/ptraces.json` --
`discover_peak.sh` (stage 0) places it there automatically, so
`build_abstract.sh` never takes a path as an argument either (see "Trace
capture" below).

```jsonc
{
  "spec": "metafor",                    // -w flag passed to impl/abstract main.go
  "stop_on_first_metastable": false,  // true = stop the real-system sweep at the first run that is metastable there
  "abstract_model": "des",              // "des" or "ctmc": the abstract model stage 1 sweeps (--model overrides)
  "deploy": {                            // --threads/--queue/--retries/--timeout
    "threads": 1, "queue": 100, "retries": 1, "timeout": 1
  },
  "sweep": {
    "rho_values": [0.1, 0.2, ..., 0.99], // request-rate grid (dimension 1)
    "rho_fault": 2,                       // FIXED fault size, held constant
    "fault_durations": [10, 20, 30],      // fault-duration grid (dimension 2)
    "warmup": 60, "tail": 60              // seconds before/after the fault window
  },
  "des": {                                // passed straight to the DES python script
    "total_time": 1000000, "step_time": 0.5, "queue_type": "fifo", "dist": "exp",
    "request_scale": 1,                   // abstract model carries 1/N of the real request volume
    "parallel_jobs": "auto",              // abstract grid runs at once: "auto" = all usable cores (capped by memory), or N
    "parallel_mem_per_job_mb": "auto"     // per-run memory used for that cap: "auto" = estimate from the workload, or MB
  },
  "calibration": {                        // see "Abstract-model calibration" below
    "calib_enabled": true,                // false = skip calibration (raw, uncalibrated service rates)
    "calib_sim_time": 200,                // simulated seconds per calibration run (raised automatically for low rates)
    "calib_tolerance": 0.02,              // allowed relative error of goodput at the peak
    "calib_overload": 2                   // offered load (x peak) used to saturate the model
  },
  "ctmc": {                               // used when abstract_model is "ctmc"; see "The CTMC model" below
    "ctmc_max_states": 3000,              // state budget: the request scale is raised until the model fits
    "ctmc_request_scale": "auto",         // "auto" or an integer: one modelled job stands for N requests
    "ctmc_step_time": 0.5,                // seconds between recorded points (calibration uses at least 1)
    "ctmc_baseline": "window",            // "window" = pre-fault window (as the DES analysis), "stationary"
    "ctmc_chain_model": "fixed",          // multi-server model: "fixed" or the stock "original" (see below)
    "ctmc_control": true,                 // also run the same schedule without the fault
    "ctmc_structure": false               // also compute stationary goodput and the relaxation time
  },
  "classification": {
    "ks_threshold": 0.1, "goodput_threshold": 0.5, //Only parameter that matters, the rest are used to determine vulnerable states.

    "pre_fault_baseline_window": 10,      // SHARED, identical value used by both
    "post_fault_comparison_window": 10    // analyse_des.py and analyse_sweep.py --
                                          // see "comparison window logic" below
  },
  "throughput_discovery": {               // stage 0's exponential+binary search
    "discovery_threshold": 0.9,           // a rate "passes" while goodput/offered >= this; also the
                                          // abstract model's calibration target (see below)
    "start_tput": 50, "max_tput_cap": 1000000, "probe_duration": "4s",
    "calib_duration": "60s"               // wlgen duration of the peak workload used for trace capture
  }
}
```

`lib/load_config.sh` is the only thing that parses this file (via
`lib/print_config_env.py`); every stage sources it and calls
`load_pipeline_config "$WIRING_DIR"`.

### Comparison window logic (shared by both analysis scripts)

`analyse_des.py` and `analyse_sweep.py` both use the *exact same*
classification logic, driven by the *exact same* two config values --
there's no separate window model per script anymore:

- **Pre-fault baseline window**: always `[0, pre_fault_baseline_window)`,
  in seconds from the start of the run/simulation.
- **Post-fault comparison window**: always
  `[end - post_fault_comparison_window, end)` -- it always *ends* at the
  experiment's end time, regardless of when the fault itself occurred.
  - In `analyse_des.py`, `end` = `sim_time` (already a parameter passed to
    the DES simulator).
  - In `analyse_sweep.py`, `end` = `total_duration_s`, read from each run's
    `meta.env` (`TOTAL_DURATION_S`, written by `sweep_real.sh` as
    `WARMUP + TAIL` -- "the total time we run the baseline load for").
- A **single KS statistic** (comparison window vs. baseline window) and a
  **single goodput ratio** (over the comparison window) drive the label --
  no sub-windowing, no window count, no settling/lookback parameters. Both
  scripts skip (rather than misclassify) a run/experiment if either window
  would overlap the fault itself.

Both `sweep_abstract.sh` and `sweep_real.sh` read the identical
`pre_fault_baseline_window`/`post_fault_comparison_window` values straight
from `sweep.config.json` and pass them as
`--pre-fault-baseline-window`/`--post-fault-comparison-window` to their
respective analysis script -- so, like `rho_fault`, these can't drift
between the abstract and real-system stages.

## Pipeline stages

```
run_pipeline.sh -s WIRING_DIR -r RESULTS_DIR
```

runs all of these in order:

| Stage | Script               | What it does                                                                                                                                                                                                                                                                                                                                |
| ----- | -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 0     | `discover_peak.sh`   | Deploys the real system, finds its peak throughput (exponential + binary search, same algorithm as `bluebell_run.sh`), then runs a peak-throughput workload and captures + processes a Jaeger trace (also from `bluebell_run.sh`), placing it at `<WIRING_DIR>/abstract/ptraces.json` together with its `ptraces.service_time.json` sidecar |
| 0b    | `build_abstract.sh`  | Builds the `*_metafor_des_dsl.py` (or, for `--model ctmc`, `*_metafor_dsl.py`) abstract-model script from the wiring dir's spec and the trace file at `<WIRING_DIR>/abstract/ptraces.json` (called automatically by stage 1)                                                                                                                                                             |
| 1     | `sweep_abstract.sh`  | Calibrates the abstract model once against the discovered peak, then runs the 2D sweep (rho x fault_duration, fixed rho_fault) in it, with the grid points simulated in parallel across the available cores; classifies every point with `analyse_des.py` -> `classification_results.csv`                                                   |
| 2     | `select_configs.py`  | Filters to `label in {vulnerable, metastable}` -> `candidate_configs.csv`                                                                                                                                                                                                                                                                   |
| 3     | `sweep_real.sh`      | Deploys the real system once; replays only the selected configs against it; classifies with `analyse_sweep.py`. With `stop_on_first_metastable` it classifies each run as it finishes and stops at the first real-system `metastable` verdict                                                                                               |
| 4     | `compare_results.py` | Joins the abstract prediction and the real-system result for each candidate config; reports which were confirmed                                                                                                                                                                                                                            |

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

**Trace capture** (stage 0, also taken from `bluebell_run.sh`): after
finding the peak throughput, `discover_peak.sh` redeploys the stack, runs
one more workload burst at that peak, fetches every Jaeger trace for it,
and processes them via `$REPO_ROOT/cmd/process_traces` (repo root
auto-detected via `git rev-parse --show-toplevel` from `WIRING_DIR`,
overridable with `--repo-root`), placing the result directly at
`<WIRING_DIR>/abstract/ptraces.json` -- the exact, fixed path
`build_abstract.sh` reads from, with no path passed between stages at all.
If Jaeger isn't reachable or `cmd/process_traces` doesn't exist, this step
warns and continues rather than failing the whole pipeline -- the
discovered peak throughput is still valid either way, but you'll need to
place a processed trace file at that path yourself before stage 1 can run.

Each stage is also runnable standalone (see `-h`/header comments in each
file) if you want to e.g. re-run just the real-system sweep after tweaking
`sweep.config.json`'s `deploy` block, without re-running the abstract sweep.

Final output: `$RESULTS_DIR/confirmed_metastability_report.csv`, with one
row per candidate config: `rho`, `fault_duration`, `abstract_label`,
`real_label`, `confirmed` (bool), plus everything `analyse_des.py` and
`analyse_sweep.py` produce along the way (plots, per-run CSVs, etc.) under
`$RESULTS_DIR/des_analysis/` and `$RESULTS_DIR/real_analysis/`.

## Abstract-model calibration

`rho` means the same thing in both models: the offered load as a fraction of the
discovered peak `P` (`peak_throughput.txt`). For that to be a fair comparison the
abstract model has to *behave like the real system at `P`*, so stage 1 calibrates
it before sweeping.

**Target.** Stage 0 defines `P` as the highest offered rps whose goodput stayed at
or above `throughput_discovery.discovery_threshold`. The abstract model is
therefore calibrated so that, offered exactly `P`, it completes
`discovery_threshold x P` requests per second (within `calibration.calib_tolerance`).
There is no separate target field: the threshold is the single source of truth.

**Procedure** (`metafor.simulator.calibrate.calibrate_at_peak`, run once via
`--calib_only`, result in `$RESULTS_DIR/calibration/calibration.json`):

1. Relative per-server service rates come from the trace: the mean *exclusive*
   handler time of each method (`ptraces.service_time.json`, written by
   `process_traces` and copied next to `ptraces.json` by stage 0). Throughput
   alone cannot give them, because in the simulator a thread stays busy while it
   waits for its downstream call, so path capacity is `threads / sum of service
   times along the path`, not `threads x rate`.
2. One global factor `k` scales all service rates. The first estimate matches the
   *saturation* throughput (driven at `calib_overload x P`) to the target.
3. `k` is then refined at the real operating point (offered `P`) until the
   measured goodput is within tolerance. The measurement window is lengthened
   automatically so it holds about 5000 completions at low rates.

Every grid run then receives `--calib_scale k`, so all points simulate the same
system and the search is not repeated per point.

**Related settings**

- `des.request_scale = N` simulates 1/N of the real request volume: peak rps,
  thread pools and queue sizes are divided by N while per-thread service rates and
  timeouts stay unchanged. It reproduces overload behaviour well and runs much
  faster, but it needs thread pools and queues that are large compared with N;
  smaller ones are clamped to 1 (a `[scale]` warning says so). Leave it at 1 for
  small deployments (e.g. `threads: 1`, `queue: 100`).
- `throughput_discovery.calib_duration` is a `wlgen_proc` duration string (the
  trace-capture workload at `P`); `calibration.calib_sim_time` is simulated
  seconds for the calibration runs. They are unrelated.

**Limits.** Calibration matches the raw completion rate with timeouts and retries
disabled, so it reproduces the *capacity* the real system showed at `P`, not any
retry amplification. It assumes the discovery bursts actually reached
`discovery_threshold` at `P` (a benchmark that never loaded the system only gives
a lower bound). If the sidecar is missing the model falls back to observed
throughput as the service rate, and a warning is printed.

## The CTMC model

`abstract_model: "ctmc"` (or `run_pipeline.sh --model ctmc`) replaces the discrete-event simulator in stage 1 by an
exact Markov-chain analysis. Everything else, including the config, the classification thresholds and stages 2 to 4,
is shared. Run the two models in separate results directories.

**What runs.** The generated `*_metafor_dsl.py` builds the CTMC from the trace-derived configuration and exposes the
same command line as the DES script (`--rho`, `--rho_fault`, `--sim_time`, `--fault_time`, `--fault_duration`,
`--peak_rps`, `--calib_only`, `--calib_scale`, ...). A run starts empty, runs `warmup` seconds at `rho x peak`, the
fault at `rho_fault x peak`, then the tail, by applying matrix exponentials to the probability vector: no sampling
noise, and about 4 s per run at 2500 states. `--visualize` keeps the old equilibrium plots.

**Classification** is the DES rule (`analyse_ctmc.py`): worst-server goodput in the comparison window below the
threshold means metastable; otherwise KS below its threshold means stable, else vulnerable. Goodput here is
`1 - lost / offered` from the chain's own transition rates, and KS compares queue-length distributions. Per run it
also reports `recovery_time`, a no-fault `control_label`, and `trigger_attributable`, which separates a collapse the
fault caused from one that happens anyway.

**Calibration** works as for the DES: the service rates come from the trace and one global factor is found so that,
offered the discovered peak from an empty start, the worst-server goodput equals `discovery_threshold`
(`calib_sim_time` is the horizon; `calib_tolerance` applies).

**Limits that matter**

- Only a single server or a *serial chain* is supported. The plugin rejects fan-out topologies when generating the
  artifact rather than modelling part of them.
- The state space is the product of `queue x orbit` over servers (orbit is half the queue), so realistic sizes do
  not fit. `ctmc_request_scale` shrinks queues, orbits, arrival and service rates by N (one modelled job stands for N
  requests). Utilisation and queueing delay are kept, but the model gets noisier, so **severity is understated at high
  N**: in a test the KS distance fell from 0.77 to 0.28 between N=1 and N=10 while the label stayed the same. Check a
  result at a smaller N when it matters, and do not compare KS values across different N.
- The stock multi-server CTMC has two problems that make chains misbehave, so `ctmc_chain_model: "fixed"` (the
  default) corrects them: a downstream server with an empty queue made every upstream request count as timed out
  (so even 0.5 req/s showed heavy retries), and a downstream server received only `lambda x P(parent busy)` of the
  flow its parent completed. `"original"` restores the stock behaviour. The correction is in the metafor module, not
  in the repo's CTMC classes.
- `Program.build()` is not used for chains (it gives the downstream server the root's service rate and adds it as an
  external arrival rate); each server uses its own rate and the retry policy of the call that reaches it.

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
- `bash` >= 4.3 (`wait -n`, associative arrays, `<<<`, `read -a`)

## Files

```
sweep.config.example.json   -- config schema (incl. calibration); copy into your wiring dir as sweep.config.json
discover_peak.sh              -- stage 0
build_abstract.sh             -- stage 0b
sweep_abstract.sh              -- stage 1
select_configs.py              -- stage 2
sweep_real.sh                    -- stage 3
compare_results.py               -- stage 4
run_pipeline.sh                   -- orchestrates all of the above
analyse_ctmc.py                    -- the CTMC counterpart of analyse_des.py (same rule, same outputs)
analyse_des.py, analyse_sweep.py  -- both use the shared two-window
                                       classification logic described above
                                       (pre_fault_baseline_window /
                                       post_fault_comparison_window), a single
                                       KS + goodput check, no sub-windowing
reference_sweep.sh                 -- the sweep.sh bluebell_run.sh alluded to; the
                                       template stage 3's data-collection mechanism
                                       (queue logs, additive spike, meta.env schema,
                                       archiving) is taken from, kept for reference
lib/load_config.sh                 -- sources sweep.config.json into shell vars
lib/abstract_model.sh               -- maps the chosen abstract model (des/ctmc) to its directories and artifact name
lib/print_config_env.py             -- JSON -> KEY=VALUE flattener used by load_config.sh
lib/collect_queue_logs.sh            -- docker-logs-based queue-depth collection
lib/ensure_venv.sh                    -- shared analysis-dependency venv bootstrap
docs/                                  -- one <name>.md per source file above (except
                                          reference_sweep.sh), with the explanatory
                                          comments moved out of the code and into
                                          line-number-referenced notes -- the source
                                          files themselves carry no prose comments
```