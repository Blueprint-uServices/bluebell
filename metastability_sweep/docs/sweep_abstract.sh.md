# `sweep_abstract.sh`

## Purpose

Stage 1 of the metastability pipeline. Runs the Metafor DES abstract-model
script over a 2D grid — request rate (rho) × fault duration — at a single,
**fixed** fault size (`rho_fault`), then classifies every point with
`analyse_des.py`.

This is `des.sh` generalized: `des.sh` swept rho × rho_fault × fault_duration
(3D); here `rho_fault` is one fixed value (the "fault size" the caller
wants to hold constant while varying the other two dimensions).

**All** parameters — the rho grid, `rho_fault`, fault durations,
warmup/tail, DES script params, classification thresholds (including
`pre_fault_baseline_window`/`post_fault_comparison_window`, shared verbatim
with `sweep_real.sh`'s call into `analyse_sweep.py` — see the "comparison
window logic" note in `README.md`) — come from `<WIRING_DIR>/sweep.config.json`
(see `docs/lib_load_config.sh.md` and `sweep.config.example.json`). Nothing
here is hardcoded or taken from a flag, so this stage and `sweep_real.sh`
(stage 3) can never sweep a different `rho_fault` — or use different
baseline/comparison window lengths — than each other by accident. The
trace file the abstract model is built from is likewise not a flag or
config field here; `build_abstract.sh` (see `docs/build_abstract.sh.md`)
always reads it from the fixed path `<WIRING_DIR>/abstract/ptraces.json`.

## Usage

```
sweep_abstract.sh -s WIRING_DIR -r RESULTS_DIR [--peak-throughput N] [--jobs N|auto]
                  [--mem-per-job-mb N] [--des-script PATH]
```

- `-s WIRING_DIR`: project wiring directory (contains `impl/`, `abstract/`,
  `specs/`, and `sweep.config.json`)
- `-r RESULTS_DIR`: where to write the sweep + classification output
- `--peak-throughput N`: the peak offered rps from stage 0; if omitted it is
  read from `$RESULTS_DIR/peak_throughput.txt`. Required: the abstract model
  is calibrated against it (see below)
- `--jobs N|auto`: how many runs to simulate at once (default `auto` = all available
  cores, reduced if memory would not fit; `parallel_jobs` in the config sets the same thing)
- `--mem-per-job-mb N`: memory one run needs, used to cap `auto` (default: an estimate from
  the workload; `parallel_mem_per_job_mb` in the config)
- `--des-script PATH`: skip `build_abstract.sh` and use an already-built
  `*_metafor_des_dsl.py` script instead

## Output

```
$RESULTS_DIR/calibration/calibration.json             -- scale + achieved goodput at the peak
$RESULTS_DIR/des_sweep/<run dirs>/                    -- one dir per (rho, fault_duration); run.log holds that run's output
$RESULTS_DIR/des_analysis/classification_results.csv  -- label per config
$RESULTS_DIR/des_analysis/*.png                        -- diagnostic plots
```

`classification_results.csv` is what `select_configs.py` (stage 2) reads.

## Line-by-line notes

- **Line 47**: pulls every config value used below (`RHO_VALUES`,
  `RHO_FAULT`, `FAULT_DURATIONS`, `WARMUP`, `TAIL`, `TOTAL_TIME`,
  `STEP_TIME`, `QUEUE_TYPE`, `DIST`, `KS_THRESHOLD`, `GOODPUT_THRESHOLD`,
  `PRE_FAULT_BASELINE_WINDOW`, `POST_FAULT_COMPARISON_WINDOW`) from
  `sweep.config.json`.
- **Lines 64–68**: builds the DES script via `build_abstract.sh` (which
  always reads the trace file from its own fixed path — see
  `docs/build_abstract.sh.md`) unless `--des-script` was used to skip that
  entirely and point at an already-built script.
- **Lines 74–75**: the config's space-separated `RHO_VALUES`/
  `FAULT_DURATIONS` strings become bash arrays here for the nested loop
  below.
- **Lines 132–352**: the actual sweep, run in parallel (see "Parallel
  execution" below). The `(rho, fault_duration)` pairs become a flat `GRID`, a
  job count is chosen, and a small scheduler keeps that many runs in flight.
  Per pair, `run_point` (**lines 191–280**) does the work:
  - **Line 195**: `sim_time = warmup + fault_duration + tail`;
    `fault_time = warmup` (the fault always starts right after warmup ends);
    `fault_duration_pct` is just for the run's own metadata/logging.
  - **Line 330**: run directory naming convention —
    `rho<rho>_rf<rho_fault>_fd<fault_duration>` — this exact pattern is also used
    by `sweep_real.sh` (see `docs/sweep_real.sh.md`) and relied on by
    `compare_results.py` to match abstract candidates to real runs.
  - **Lines 200–220**: `run_params.txt` records every parameter this run was
    generated with — this is what `analyse_des.py`'s `load_run_params` reads back
    per experiment.
  - **Lines 275–276**: runs the DES python script in the run directory (a
    subshell, so the `cd` does not leak), with all swept + fixed parameters as CLI
    flags, writing everything it prints to `<run_dir>/run.log`.
- **Lines 353–362**: after the whole grid is generated, classifies
  everything at once with `analyse_des.py`, reading the shared
  `PRE_FAULT_BASELINE_WINDOW`/`POST_FAULT_COMPARISON_WINDOW` values (lines 359–360) — see `docs/analyse_des.py.md` for what those control.

## Calibration notes

The DES script is calibrated once, before the grid, so every grid point
simulates the same system. Calibration inputs are all config-driven:
`throughput_discovery.discovery_threshold` (target goodput fraction),
`des.request_scale`, and the `calibration` block (`calib_enabled`,
`calib_sim_time`, `calib_tolerance`, `calib_overload`). See `README.md`,
"Abstract-model calibration".

- **Lines 50–57**: fails early, naming the missing key, if the config
  predates the calibration keys.
- **Lines 59–62**: the peak is taken from `--peak-throughput`, else from
  `peak_throughput.txt`.
- **Line 84**: the arguments shared by the calibration run and every grid run:
  `--peak_rps` (the discovered peak, offered rps), `--target_goodput`
  (= `discovery_threshold`) and `--request_scale`. Passing the discovered peak
  overrides the DES script's own default, which is the entry API's *processed*
  rate from the trace and is not the offered peak.
- **Lines 85–130**: one `--calib_only` invocation of the DES script writes
  `calibration.json`; the scale is read back and passed to every grid run as
  `--calib_scale`, which skips the search. With `calib_enabled` false the grid
  runs with `--no_calibrate` (uncalibrated service rates).
- **Line 199**: the simulator writes `results/*.pdf` relative to the run directory and raises if the
  directory is missing; `data/` is created for the same reason.
- **Lines 200–220**: the calibration inputs are recorded in each run's
  `run_params.txt`, and so end up in `classification_results.csv`.

## Parallel execution

After the single calibration, the grid points are independent: each runs in its own
directory with its own `data/` and `results/`, and shares nothing but the read-only
calibration scale. They are therefore run concurrently.

- **Lines 140–189**: the job count. `auto` is the number of CPUs this process may use
  (`os.sched_getaffinity`, so it respects `taskset` and cgroup/WSL CPU limits; plain `nproc`
  would honour `OMP_NUM_THREADS` instead), capped by the number of runs. An explicit
  `--jobs` / `parallel_jobs` is used as given, with a warning if the memory estimate says it will not fit.
- **Memory cap**: with `auto`, jobs are also capped at 80% of `MemAvailable` divided by the
  per-job estimate. The estimate is `150 MB + 2.2 KB x requests`, where `requests` is the largest
  offered load times the longest simulation. It comes from one measurement (about 580 MB for
  1357 req/s x 150 s) with a safety margin, so treat it as a rough guide and set
  `parallel_mem_per_job_mb` if you know better. This matters under WSL, where `MemAvailable`
  is bounded by the VM's memory cap.
- **Lines 321–338**: the scheduler. It starts a run whenever fewer than `JOBS` are running and
  uses `wait -n` to learn when one has finished (so bash >= 4.3). Each run writes an exit-status
  file that `report_finished` (**line 287**) turns into a `[k/N] done` or `FAILED` line.
  `set -m` gives every run its own process group.
- **Failures** (**line 328**): the first failed run stops new launches; runs already in flight finish,
  then the script reports every failure with the tail of its `run.log` (**lines 340–351**) and exits
  non-zero without classifying a partial grid. This matches the old behaviour, where one failing run
  aborted the whole stage.
- **Interrupts** (**line 306**): on SIGINT/SIGTERM every run's process group is killed. The simulator
  starts a child process of its own, so killing just the python process would leave it running.
- Each run is pinned to one BLAS/OpenMP thread so the jobs do not oversubscribe the cores.
  `run_point` itself uses about one core per run (a measured 0.93).
- Calibration still runs once and serially before the grid, and classification once after it.

## Abstract models: DES and CTMC

`--model des|ctmc` (or `abstract_model` in the config) selects the abstract model. The scheduler, the
calibration-once structure, the parallel runs and the failure handling are shared; only what differs is
model-specific. `--des-script` is kept as an alias of `--script` and works for both.

- **Lines 51–55**: the keys a model needs. DES additionally needs `request_scale` and `calib_overload`; CTMC needs the
  `ctmc_*` keys. A missing key stops the script with its name.
- **Lines 85–94**: the arguments shared by the calibration run and every grid run. For the CTMC they include
  `--max_states` and `--chain_model`.
- **Lines 107–109**: the configured request scale. For the CTMC it is usually `auto`, which the calibration run resolves
  from the state budget.
- **Line 125**: after the single `--calib_only` run, the resolved `request_scale` is read back from `calibration.json`
  and passed to every grid run, so all runs use the same model size. (The DES calibration file has no such field.)
- **Line 146**: memory per CTMC job: `250 MB + 3 dense matrices of max_states squared`. Measured at 3000 states: 196 MB
  peak, so the estimate is conservative by about 2x.
- **Lines 200–271**: the per-run parameters file and command. A CTMC run writes only into `ctmc_data/`; it takes the shared
  classification thresholds and windows as arguments, so the label in its own `meta.json` and the one
  `analyse_ctmc.py` computes use the same values.
- **Line 355**: classification runs `analyse_des.py` or `analyse_ctmc.py`, writing into `des_analysis/` or `ctmc_analysis/`.

Run the DES and CTMC pipelines in separate results directories (see `docs/lib_abstract_model.sh.md`).
