# `run_pipeline.sh`

## Purpose

End-to-end metastability pipeline for a Blueprint project: sweeps request
rate × fault duration (fixed fault size) in the abstract DES model first,
then replays only the configs it flagged vulnerable/metastable against the
real, deployed system, and reports whether each was confirmed.

**Everything** about the sweep — deploy params, the rho grid, `rho_fault`,
fault durations, warmup/tail, DES params, classification thresholds, even
the trace file the abstract model is built from — comes from **one file**:
`<WIRING_DIR>/sweep.config.json`. Copy `sweep.config.example.json` into
your wiring directory (next to `impl/`, `abstract/`, `specs/`) as
`sweep.config.json` and edit it there; nothing else in this pipeline needs
touching.

## Stages

| # | Script | What it does |
|---|---|---|
| 0 | `discover_peak.sh` | find the real system's peak throughput, and capture + process a Jaeger trace for stage 1 |
| 0b | `build_abstract.sh` | build the DES python script from the wiring dir |
| 1 | `sweep_abstract.sh` | 2D sweep in the abstract model + classify |
| 2 | `select_configs.py` | keep only vulnerable/metastable configs |
| 3 | `sweep_real.sh` | replay those configs on the real system + classify |
| 4 | `compare_results.py` | report which predictions the real system confirmed |

## Usage

```
run_pipeline.sh -s WIRING_DIR -r RESULTS_DIR [--peak-throughput N]
```

`--peak-throughput` skips stage 0 (e.g. if you already know it from a
previous run, or from `bluebell_run.sh`) and uses the given value directly.

## Line-by-line notes

- **Lines 29–31**: `WIRING_DIR`/`RESULTS_DIR` are resolved to absolute
  paths up front, so every stage script invoked below (each of which `cd`s
  around internally) gets a path that's valid regardless of its own
  working directory.
- **Lines 33–37**: fails immediately, with the exact fix, if
  `sweep.config.json` doesn't exist yet — every stage would otherwise fail
  this same check individually, later and less clearly.
- **Line 46, `section`**: a plain visual divider printed between stages;
  purely cosmetic, no behavioral role.
- **Lines 48–61 (Stage 0)**: `discover_peak.sh`'s stdout is captured via
  `tail -n1` per its documented output contract (see
  `docs/discover_peak.sh.md`). It places the processed trace at
  `<WIRING_DIR>/abstract/ptraces.json` itself (no path threaded through
  here) — if that file is missing afterward (lines 51–56), trace capture
  failed and a warning is printed, but the pipeline continues; stage 1
  will fail on its own if the file still isn't there by the time it runs.
- **Line 64 (Stage 1)**: no trace-file argument needed — `sweep_abstract.sh`
  (via `build_abstract.sh`) always reads from the fixed
  `<WIRING_DIR>/abstract/ptraces.json` path.
- **Lines 67–75 (Stage 2)**: `N_CANDIDATES` is derived by counting CSV
  lines minus the header row. Zero candidates is treated as a clean,
  successful exit (line 74) rather than an error — "every config was
  stable" is a legitimate pipeline outcome, not a failure.
- **Lines 77–79 (Stage 3)**: only reached if there's at least one
  candidate; passes the same `PEAK_THROUGHPUT` used (or discovered) in
  stage 0.
- **Lines 81–86 (Stage 4)**: `--wiring-dir` is passed so
  `compare_results.py` reads the same classification settings
  `sweep_real.sh` itself used — see `docs/compare_results.py.md`.
- **Lines 88–92**: final summary of every artifact the pipeline produced,
  printed once at the very end regardless of how many candidates existed.

## Peak throughput into stage 1

- **Lines 64–65**: stage 1 now receives `--peak-throughput`, so the abstract
  model is calibrated against the same peak rps that stage 3 uses to turn `rho`
  into a request rate.

## Model selection

- **Line 43**: `--model des|ctmc` is resolved once here, so stage 1, the candidate selection and the final summary all use
  the same model's directories.
- **Lines 63–65**: stage 1 receives the model.
- **Line 70**: `select_configs.py` reads `des_analysis/` or `ctmc_analysis/` accordingly; the CTMC analysis writes the same
  columns, so stages 2 to 4 are unchanged.
