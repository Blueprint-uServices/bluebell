# Lib

This folder contains essential helper scripts.

## lib/collect_queue_logs.sh

It's a one-shot POST-RUN dump Queue-depth data collection, not a
live poller: each server container already logs queue-depth lines
(tagged "LOG", in the `elapsed=<seconds> queue_size=<int>` format
analyse_sweep.py expects) to its own stdout/stderr over the course of the
run, so collecting them after the run finishes is just:
  ```docker logs <container> 2>&1 | grep LOG > <run_dir>/queue_<container>.log```
Container names are read directly from the build output (from build/docker) rather than from
a separately-maintained list in sweep.config.json: Blueprint's generated
docker/ directory has one subfolder per deployed container, and the
folder name IS the container name, so this is a straight directory
listing.

```collect_queue_logs RUN_DIR BUILD_DIR```
For every subdirectory of "{BUILD_DIR}/docker", collects that container's
log into "{run_dir}/queue_{container}.log". Containers that produce no
"LOG"-tagged lines (e.g. non-server containers like a Jaeger or workload
generator sidecar that also happen to have a docker/ subfolder) just get
an empty log file -- harmless, since analyse_sweep.py's discover_queue_logs
skips files it can't parse any samples out of.


## lib/ensure_venv.sh
Bootstraps a python venv with the dependencies analyse_des.py /
analyse_sweep.py need (matplotlib, scipy, numpy, pandas), matching the
reference sweep.sh's dependency setup. Both sweep_abstract.sh and
sweep_real.sh source this and call ensure_venv once before invoking their
respective analysis script, rather than each assuming those packages are
already available in the caller's environment.
```ensure_venv WIRING_DIR```
Creates/reuses "{WIRING_DIR}/.venv" and sets VENV_PYTHON to its absolute
python3 path. Skips the (slow) pip install if the venv already has these
packages, so re-running a stage repeatedly doesn't reinstall every time.



## lib/load_config.sh
Single source of truth for pipeline configuration. Every stage script
calls `load_pipeline_config "$WIRING_DIR"` (after parsing its own -w flag)
to load <WIRING_DIR>/sweep.config.json into shell variables. No script in
this pipeline hardcodes its own default rho grid, fault durations, deploy
params, or thresholds -- they all come from that one file, so e.g.
rho_fault can never drift between the abstract sweep and the real-system
sweep the way it could if each stage took its own --rho-fault flag with
its own separate default.
Loaded variables (see sweep.config.example.json for the schema):
```
  SPEC, THREADS, QUEUE, RETRIES, TIMEOUT, TRACE_FILE,
  RHO_VALUES, RHO_FAULT, FAULT_DURATIONS, WARMUP, TAIL,
  TOTAL_TIME, STEP_TIME, QUEUE_TYPE, DIST,
  KS_THRESHOLD, GOODPUT_THRESHOLD, COMPARISON_WINDOW,
  N_WINDOWS, SETTLING_WINDOW, CLASSIFICATION_WINDOW,
  START_TPUT, MAX_TPUT_CAP, PROBE_DURATION
```
RHO_VALUES and FAULT_DURATIONS load as space-separated strings; use
`read -r -a ARR <<< "$RHO_VALUES"` etc. to get bash arrays.
deployed container names are read
directly from the build directory's docker/ subfolder structure (see
lib/collect_queue_logs.sh).


## print_config_env.py

Reads {wiring_dir}/sweep.config.json and prints shell-safe KEY=VALUE lines
(values shell-quoted via shlex.quote), one per config field, flattening
nested objects (e.g. deploy.threads -> THREADS) since every field name in
sweep.config.json is unique across sections. Lists print as space-separated
strings (e.g. RHO_VALUES="0.1 0.2 0.3"), ready for `read -a` on the bash
side.

This is the ONLY place that parses sweep.config.json -- every pipeline
script gets its configuration by sourcing lib/load_config.sh, which shells
out to this script and evals its output, rather than re-parsing JSON (or
worse, re-hardcoding defaults) itself.
