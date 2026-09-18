# `lib/load_config.sh`

## Purpose (lines 3–25, function `load_pipeline_config`)

Single source of truth for pipeline configuration. Every stage script calls
`load_pipeline_config "$WIRING_DIR"` (after parsing its own `-s` flag) to
load `<WIRING_DIR>/sweep.config.json` into shell variables. No script in
this pipeline hardcodes its own default rho grid, fault durations, deploy
params, or thresholds — they all come from that one file, so e.g.
`rho_fault` can never drift between the abstract sweep and the real-system
sweep the way it could if each stage took its own `--rho-fault` flag with
its own separate default.

## Loaded variables

See `sweep.config.example.json` for the schema. After calling
`load_pipeline_config`, the caller's shell has:

```
SPEC, THREADS, QUEUE, RETRIES, TIMEOUT,
RHO_VALUES, RHO_FAULT, FAULT_DURATIONS, WARMUP, TAIL,
TOTAL_TIME, STEP_TIME, QUEUE_TYPE, DIST,
KS_THRESHOLD, GOODPUT_THRESHOLD,
PRE_FAULT_BASELINE_WINDOW, POST_FAULT_COMPARISON_WINDOW,
START_TPUT, MAX_TPUT_CAP, PROBE_DURATION
```

`PRE_FAULT_BASELINE_WINDOW`/`POST_FAULT_COMPARISON_WINDOW` are shared
verbatim by `sweep_abstract.sh` (→ `analyse_des.py`) and `sweep_real.sh`
(→ `analyse_sweep.py`) — both use the exact same window-comparison logic
(fixed pre-fault baseline window starting at t=0, fixed post-fault
comparison window ending at the experiment's end time), so this is one set
of values, not two.

`RHO_VALUES` and `FAULT_DURATIONS` load as space-separated strings; use
`read -r -a ARR <<< "$RHO_VALUES"` etc. to get bash arrays.

There's deliberately no `SERVERS` field: deployed container names are read
directly from the build directory's `docker/` subfolder structure (see
`lib/collect_queue_logs.sh`) rather than a separately-maintained list here,
so they can't go stale as services are added/removed/renamed.

There's also no `TRACE_FILE` field: the trace file the abstract model is
built from lives at a fixed, convention-based location,
`<WIRING_DIR>/abstract/ptraces.json` — `discover_peak.sh` places it there
automatically after capturing and processing a Jaeger trace (see
`docs/discover_peak.sh.md`), so `build_abstract.sh` (see
`docs/build_abstract.sh.md`) never needs a path passed to it at all.

## Line-by-line notes

- **Line 6**: `lib_dir` is resolved relative to this file's own location
  (not the caller's `cwd`), so `load_config.sh` can be sourced from any
  stage script regardless of where that script was invoked from.
- **Lines 9–17**: if `sweep.config.json` doesn't exist yet in the wiring
  directory, this fails loudly with instructions rather than silently
  falling back to hardcoded defaults — a first-run/misconfiguration
  footgun this pipeline deliberately doesn't allow.
- **Line 20**: the actual JSON parsing lives entirely in
  `lib/print_config_env.py` (see `docs/lib_print_config_env.py.md`); this
  function's only job is to invoke it and `eval` the result into the
  caller's shell.
- **Line 23**: `CONFIG_FILE` is set but never read within this file itself
  — it's consumed by every caller after sourcing this file (e.g. printed in
  each stage's startup banner), which is why shellcheck would otherwise
  flag it as unused (`SC2034`) without the disable directive on line 23.
