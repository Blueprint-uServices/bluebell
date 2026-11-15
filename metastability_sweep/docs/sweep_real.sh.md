# `sweep_real.sh`

## Purpose

Stage 3 of the metastability pipeline — this is `bluebell_run.sh`'s
"sweep.sh". Its data-collection mechanism (how load is applied, how
queue-depth data is captured, the `meta.env` schema, per-run container
restarts, and the final archiving/reporting) is taken directly from the
reference `sweep.sh` this pipeline was built against, adapted to run only
the specific `(rho, fault_duration)` candidates selected by stage 2 instead
of an exhaustive percent-based grid, and to pull every parameter from
`<WIRING_DIR>/sweep.config.json` instead of environment-variable defaults.

Deploys the actual (containerized) system once, then replays every
candidate config against it at the same **fixed** fault size (`rho_fault`)
used in the abstract sweep — both stages read `rho_fault` from the same
config file, so it can't drift between them — converting rho/rho_fault into
real request rates via the peak throughput discovered in stage 0:

```
baseline_rps = rho        * PEAK_THROUGHPUT
spike_rps    = RHO_FAULT  * PEAK_THROUGHPUT     (target TOTAL rate during the fault)
```

Per the reference script, the fault isn't a second, independent load
stream — it's **additive**: baseline traffic keeps running underneath it,
so only the incremental delta needs to be issued to reach `spike_rps`
total:

```
spike_delta = spike_rps - baseline_rps
```

(skipped, like the reference script, if `spike_delta <= 0` — i.e. if a
candidate's own baseline rate already meets or exceeds the fixed fault
target, there's no meaningful "spike" left to layer on).

### Per run

- baseline `wlgen_proc` runs in the background for `WARMUP+TAIL` seconds at
  `baseline_rps`, writing `baseline.csv`
- after `WARMUP` seconds, a second `wlgen_proc` runs in the background for
  `fault_duration` seconds at `spike_delta`, writing `spike.csv` — baseline
  and spike run concurrently, so total offered load during the fault
  window is `baseline_rps + spike_delta = spike_rps`
- after sleeping `TAIL` more seconds, each configured server's queue-depth
  log is collected via `docker logs <container> | grep LOG`
  (`lib/collect_queue_logs.sh`, see `docs/lib_collect_queue_logs.sh.md`) —
  servers already log this themselves, there's no live sampling to do
- the container stack is restarted (not rebuilt) before the next run, so
  runs don't inherit queue/connection state from the previous one
- `meta.env` records `TOTAL_DURATION_S = WARMUP + TAIL` — "the total time
  we run the baseline load for" — which `analyse_sweep.py` treats as the
  experiment's end time (the same role `sim_time` plays in
  `analyse_des.py`) when slicing its fixed post-fault comparison window

**All** parameters (deploy config, warmup/tail, `rho_fault`, classification
thresholds) come from `<WIRING_DIR>/sweep.config.json` — see
`docs/lib_load_config.sh.md`.

## Usage

```
sweep_real.sh -s WIRING_DIR -r RESULTS_DIR \
    --peak-throughput 4200 --configs candidate_configs.csv
```

## Line-by-line notes

- **Lines 55–61**: warns (doesn't fail) if any configured `fault_duration`
  exceeds `TAIL` — in that case, matching the reference script, the spike
  process may still be running when logs get collected and the stack
  restarts.
- **Lines 78–91, `build_stack`**: the one-time `go run impl/main.go` build
  (unlike `discover_peak.sh`, this only happens once per whole sweep, not
  per candidate — see `restart_stack` below for what happens between
  individual runs).
- **Lines 93–101, `restart_stack`**: called before every candidate run.
  Stops/removes all containers, brings the compose stack back up from the
  *existing* build (no rebuild), and re-sources `.local.env` to pick up any
  runtime-assigned values. This is what prevents queue backlog or open
  connections from one run leaking into the next.
- **Line 94 and 99, `docker ps -aq | xargs -r docker stop | xargs -r docker rm`**:
  deliberately *not* `docker rm $(docker stop $(docker ps -aq))` (the
  reference script's own form) — that version breaks for more than one
  container, since a quoted multi-line command substitution becomes one
  argument containing embedded newlines rather than several separate
  container-ID arguments. The `xargs -r` form is correct for any number of
  containers and a no-op when there are none.
- **Lines 112–118**: reads `rho,fault_duration` pairs out of the
  candidates CSV via an inline Python one-liner (simpler than a bash CSV
  parser for handling quoting/headers correctly).
- **Line 137**: run directory naming convention —
  `rho<rho>_rf<rho_fault>_fd<fault_duration>` — identical to
  `sweep_abstract.sh`'s (see `docs/sweep_abstract.sh.md`), and relied on by
  `compare_results.py` to match abstract candidates to real runs.
- **Lines 156–162**: the baseline `wlgen_proc` process's own `--duration`
  is `WARMUP+TAIL` — note this does **not** include `fault_duration`; the
  spike process (lines 167–172) runs concurrently within that same window
  rather than extending it.
- **Line 176**: the actual queue-log collection call — see
  `docs/lib_collect_queue_logs.sh.md` for what it does.
- **Lines 178–192**: `meta.env` schema. `LOAD_OFFSET_MS` (line 190) is
  measured via wall-clock timestamps (`date +%s%3N` at lines 157 and 154)
  rather than assumed from `WARMUP * 1000`, for accuracy against real
  scheduling jitter. `TOTAL_DURATION_S` (line 191) is what
  `analyse_sweep.py` treats as the experiment's end time — see "Per run"
  above.
- **Lines 205–206**: archives the raw `sweep_logs/` into a
  timestamped `processed_sweeps/<TIMESTAMP>/logs/` directory, matching the
  reference script's archiving convention — `sweep_logs/` itself is left
  intact too (not moved), so it always reflects the most recent sweep's raw
  output.
- **Lines 225–233**: the classification call, using the config-shared
  `PRE_FAULT_BASELINE_WINDOW`/`POST_FAULT_COMPARISON_WINDOW` (lines 231–232) — see `docs/analyse_sweep.py.md`.
- **Line 258**: symlinks the just-produced `processed_sweeps/<TIMESTAMP>/`
  to a stable `real_analysis_latest` path, so `compare_results.py` (stage
  4) doesn't need to know the timestamp.

## `stop_on_first_metastable`

Top-level config key (`true` / `false`). When `true`, the sweep ends as soon as one run is classified `metastable`
**on the real system**, instead of replaying every remaining candidate.

- **Lines 49–53**: reads the flag. If the key is absent it is treated as `false`, so configs written before the
  option was implemented keep their behaviour. Anything other than `true`/`false` is an error, raised before anything is built.
- **Lines 143–147**: the attempted-run counter and the name of the run that stopped the sweep. With the flag on,
  `ensure_venv` runs up front so a missing Python dependency fails before the first (slow) run, not after it.
- **Line 165**: a run counts as attempted once its directory exists, so candidates skipped for a non-positive spike are not counted.
- **Lines 210–222**: after every run, `lib/classify_run.py` classifies that one run directory and prints
  `stable`, `vulnerable`, `metastable` or `unclassified`. `metastable` ends the loop. Every other verdict,
  and a classifier failure (logged as `error`, e.g. a run directory that is missing), lets the sweep continue.
- The verdict comes from the same code as the final report (`analyse_sweep._process_run` and
  `compare_results.worst_case_label`) and the same shared thresholds and windows, so the early-stop decision and
  `analyse_sweep.py`'s label cannot disagree.
- Candidates arrive from `select_configs.py` sorted by label, then `rho`, then `fault_duration`. Candidates the
  abstract model called metastable therefore run first, in increasing `rho`, and the stop point is the lowest-`rho`
  abstract candidate that is also metastable on the real system.
- Stopping skips only the candidates after it. The stack is torn down as usual and `analyse_sweep.py` still runs on the
  runs that were executed. **Line 229** puts the attempted count and the stopping run into `elapsed_real.txt`, and
  `sweep_params.txt` records both.