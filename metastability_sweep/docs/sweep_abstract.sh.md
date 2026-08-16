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
sweep_abstract.sh -s WIRING_DIR -r RESULTS_DIR [--des-script PATH]
```

- `-s WIRING_DIR`: project wiring directory (contains `impl/`, `abstract/`,
  `specs/`, and `sweep.config.json`)
- `-r RESULTS_DIR`: where to write the sweep + classification output
- `--des-script PATH`: skip `build_abstract.sh` and use an already-built
  `*_metafor_des_dsl.py` script instead

## Output

```
$RESULTS_DIR/des_sweep/<run dirs>/                    -- one dir per (rho, fault_duration)
$RESULTS_DIR/des_analysis/classification_results.csv  -- label per config
$RESULTS_DIR/des_analysis/*.png                        -- diagnostic plots
```

`classification_results.csv` is what `select_configs.py` (stage 2) reads.

## Line-by-line notes

- **Line 35**: pulls every config value used below (`RHO_VALUES`,
  `RHO_FAULT`, `FAULT_DURATIONS`, `WARMUP`, `TAIL`, `TOTAL_TIME`,
  `STEP_TIME`, `QUEUE_TYPE`, `DIST`, `KS_THRESHOLD`, `GOODPUT_THRESHOLD`,
  `PRE_FAULT_BASELINE_WINDOW`, `POST_FAULT_COMPARISON_WINDOW`) from
  `sweep.config.json`.
- **Lines 37–41**: builds the DES script via `build_abstract.sh` (which
  always reads the trace file from its own fixed path — see
  `docs/build_abstract.sh.md`) unless `--des-script` was used to skip that
  entirely and point at an already-built script.
- **Lines 47–48**: the config's space-separated `RHO_VALUES`/
  `FAULT_DURATIONS` strings become bash arrays here for the nested loop
  below.
- **Lines 58–100**: the actual 2D sweep. For each `(rho, fault_duration)`
  pair:
  - **Lines 61–63**: `sim_time = warmup + fault_duration + tail`;
    `fault_time = warmup` (the fault always starts right after warmup
    ends); `fault_duration_pct` is just for the run's own metadata/logging.
  - **Line 65**: run directory naming convention —
    `rho<rho>_rf<rho_fault>_fd<fault_duration>` — this exact pattern is
    also used by `sweep_real.sh` (see `docs/sweep_real.sh.md`) and relied
    on by `compare_results.py` to match abstract candidates to real runs.
  - **Lines 71–84**: `run_params.txt` records every parameter this run was
    generated with — this is what `analyse_des.py`'s `load_run_params`
    reads back per experiment.
  - **Lines 86–98**: runs the actual DES python script inside a
    subshell (so the `cd` on line 87 doesn't affect the outer loop),
    passing all the swept + fixed parameters as CLI flags.
- **Lines 102–110**: after the whole grid is generated, classifies
  everything at once with `analyse_des.py`, reading the shared
  `PRE_FAULT_BASELINE_WINDOW`/`POST_FAULT_COMPARISON_WINDOW` values (lines
  107–108) — see `docs/analyse_des.py.md` for what those control.
