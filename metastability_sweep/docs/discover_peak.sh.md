# `discover_peak.sh`

## Purpose

Stage 0 of the metastability pipeline. This is `bluebell_run.sh`'s full
discovery phase — exponential-search + binary-search for peak throughput,
then a peak-throughput workload run with Jaeger trace capture and
processing — factored out on its own and made config-driven, so
`sweep_real.sh` doesn't have to duplicate it, `PEAK_THROUGHPUT` can flow
straight into stage 3 via `run_pipeline.sh`, and the captured trace lands
exactly where stage 1 (`build_abstract.sh`) expects to find it — at
`<WIRING_DIR>/abstract/ptraces.json` — with no path passed between stages
at all.

All deploy parameters (threads/queue/retries/timeout/spec) and the search
parameters (start_tput/max_tput_cap/probe_duration) come from
`<WIRING_DIR>/sweep.config.json` — see `docs/lib_load_config.sh.md`.

## Usage

```
discover_peak.sh -s WIRING_DIR -r RESULTS_DIR [--repo-root PATH]
```

`--repo-root` overrides where `cmd/process_traces` is looked for (default:
the git root containing `WIRING_DIR`, matching `bluebell_run.sh`'s own
`REPO_ROOT = git rev-parse --show-toplevel`).

## Output contract

Prints the discovered peak throughput to stdout (**last line only**, an
integer) and writes it to `$RESULTS_DIR/peak_throughput.txt`. Trace capture
writes the raw Jaeger export to `$RESULTS_DIR/throughput/traces_wlgen_proc.json`
and the processed trace to both `$RESULTS_DIR/throughput/ptraces.json`
(archival copy) and `<WIRING_DIR>/abstract/ptraces.json` (the copy
`build_abstract.sh` actually consumes — see `docs/build_abstract.sh.md`).
If trace capture/processing isn't possible (Jaeger not reachable, or
`cmd/process_traces` not found), this script warns and continues rather
than failing outright — the discovered `PEAK_THROUGHPUT` is still valid and
usable even if trace capture didn't work, matching `bluebell_run.sh`'s own
non-fatal handling of that case; the caller then needs to place a processed
trace file at `<WIRING_DIR>/abstract/ptraces.json` manually before stage 1
can run.

## Line-by-line notes

- **Lines 4–6**: `SCRIPT_DIR` is resolved relative to this file's own
  location so it can be invoked from anywhere; `lib/load_config.sh` (see
  `docs/lib_load_config.sh.md`) is sourced immediately after.
- **Lines 22–29**: both `impl/main.go` and `abstract/main.go` are checked
  up front — the latter because this script writes into
  `<WIRING_DIR>/abstract/` (line 46), so a missing `abstract/` directory
  should fail clearly here rather than as a confusing `cp` error later.
- **Line 31**: everything from here on (`SPEC`, `THREADS`, `START_TPUT`,
  `PROBE_DURATION`, etc.) comes from `sweep.config.json` via
  `load_pipeline_config`, not from any flag or hardcoded default.
- **Lines 33–37**: `REPO_ROOT` is auto-detected as
  `git -C "$WIRING_DIR" rev-parse --show-toplevel`, overridable with
  `--repo-root` for cases where `WIRING_DIR` isn't inside a git checkout
  (or the caller wants trace tooling from elsewhere).
- **Line 46, `WIRING_TRACE_FILE`**: the fixed destination —
  `<WIRING_DIR>/abstract/ptraces.json` — that `build_abstract.sh` always
  reads from.
- **Lines 53–75, `deploy_stack`**: builds the app via
  `go run impl/main.go`, brings up the Docker stack, and sources
  `.local.env` (line 70) to pick up `JAEGER_UI_BIND_ADDR` and other
  runtime-assigned values into the current shell — this is what
  `fetch_all_traces` later depends on.
- **Lines 77–85, `teardown_stack`**: registered via `trap teardown_stack
  EXIT` immediately after its definition (line 86) so the stack always
  gets torn down on any exit path (including errors), until explicitly
  disabled at line 209 once cleanup has already happened manually.
- **Lines 88–101, `check_burst_errors`**: an `awk` scan over a `wlgen_proc`
  CSV looking for any request that both errored (`IsError=true`) and took
  at least `TIMEOUT_US` — that's the "max throughput condition" the search
  below is looking for.
- **Lines 103–120, `run_burst`**: fires one `wlgen_proc` burst at a given
  throughput and reports pass/fail based on `check_burst_errors`.
- **Lines 122–140, `exponential_search`**: doubles the throughput each
  round until a burst fails, establishing a `(last_good, failing)` bracket
  for the binary search that follows.
- **Lines 142–151, `binary_search`**: standard bisection within that
  bracket down to a 1-unit-wide window, leaving `last_good_tput` as the
  final answer.
- **Lines 153–159, `run_peak_workload`**: "Phase 3" — one more burst at the
  discovered peak, specifically to generate the traffic that the trace
  fetch below will capture from Jaeger.
- **Lines 161–191, `fetch_all_traces`**: three early-return guards (no
  `JAEGER_UI_BIND_ADDR`, no resolvable `REPO_ROOT`, no
  `cmd/process_traces` directory) before actually curling Jaeger's
  `/api/traces` endpoint and running `cmd/process_traces` to turn the raw
  trace JSON into the processed `ptraces.json`. Lines 189–190 are the final
  step: copying that processed trace into `<WIRING_DIR>/abstract/` so
  `build_abstract.sh` finds it with no further wiring needed. Each guard
  logs why it's skipping rather than failing silently.
- **Lines 200–209 (main sequence)**: `deploy_stack` → search → `teardown_stack`
  → `deploy_stack` again → `run_peak_workload` → `fetch_all_traces` →
  `teardown_stack` → `trap - EXIT`. The redeploy between search and the
  peak-workload run is deliberate: the burst-search stack may have
  accumulated load/error state from testing near-failure throughputs, so a
  fresh deploy avoids skewing the trace capture. `trap - EXIT` on line 209
  disables the earlier trap since cleanup has already happened manually at
  line 208 — without this, the trap would fire a redundant `teardown_stack`
  when the script naturally exits.
- **Lines 211–218**: cleans up temporary per-burst CSVs, persists
  `peak_throughput.txt`, and echoes the discovered value as the final
  stdout line — `run_pipeline.sh` captures this via `tail -n1`.

## Service-time sidecar (calibration input)

`cmd/process_traces` writes, next to `ptraces.json`, a sidecar
`ptraces.service_time.json` holding each method's mean *exclusive* handler time
(span duration minus the time spent in downstream calls). The abstract model
turns these into relative service rates, which stage 1 then calibrates against
the peak found here.

- **Lines 47–48**: the sidecar's archival path and its destination
  beside `abstract/ptraces.json`. The destination name is fixed because
  `ServiceTopologyPass` derives it from the trace file's name (`ptraces.json` ->
  `ptraces.service_time.json`).
- **Lines 192–198**: a stale sidecar from an earlier run is
  removed first, then the fresh one is copied. If the trace processor did not
  produce one, the script warns and the abstract model falls back to observed
  throughput as the service rate (uncalibrated service times).
- `throughput_discovery.calib_duration` (a `wlgen_proc` duration string such as
  `60s`) is the length of the peak-throughput trace-capture workload (line
  158). It is unrelated to `calibration.calib_sim_time`, which is simulated
  seconds for the DES calibration.
- The peak this script reports is the highest offered rps whose goodput stayed at
  or above `discovery_threshold` (`check_burst_errors`), which is why that
  threshold is also the abstract model's calibration target.
