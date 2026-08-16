# `lib/collect_queue_logs.sh`

## Purpose (function `collect_queue_logs`, lines 3–33)

Queue-depth data collection, taken directly from the reference `sweep.sh`
this pipeline was built against. It's a one-shot **post-run dump**, not a
live poller: each server container already logs queue-depth lines (tagged
`LOG`, in the `elapsed=<seconds> queue_size=<int>` format `analyse_sweep.py`
expects) to its own stdout/stderr over the course of the run, so collecting
them after the run finishes is just:

```
docker logs <container> 2>&1 | grep LOG > <run_dir>/queue_<container>.log
```

(see line 26).

Container names are read directly from the build output rather than from a
separately-maintained list in `sweep.config.json`: Blueprint's generated
`docker/` directory has one subfolder per deployed container, and the
folder name *is* the container name, so this is a straight directory
listing (line 27) rather than a `servers` field that could go stale as
services are added/removed/renamed. This is why `sweep.config.json` has no
`servers` field — the build directory itself is the single source of truth
for which containers exist.

## Signature

```
collect_queue_logs RUN_DIR BUILD_DIR
```

For every subdirectory of `<BUILD_DIR>/docker`, collects that container's
log into `<run_dir>/queue_<container>.log`. Containers that produce no
`LOG`-tagged lines (e.g. a non-server sidecar container like Jaeger or the
workload generator, which also happens to have its own `docker/`
subfolder) just get an empty log file — harmless, since
`analyse_sweep.py`'s `discover_queue_logs` skips files it can't parse any
samples out of.

## Line-by-line notes

- **Lines 8–12**: if the build directory has no `docker/` subfolder at all
  (e.g. the build failed, or `BUILD_DIR` is wrong), warns and returns
  early rather than silently collecting nothing with no explanation.
- **Line 20**: `docker inspect` checks whether a container with that exact
  name is actually running before attempting to read its logs — a folder
  existing under `docker/` doesn't guarantee the corresponding container is
  currently up (e.g. it crashed, or was never started).
- **Line 26**: the actual collection. `|| true` ensures a `grep` that
  matches nothing (exit code 1) doesn't propagate a failure under `set -e`
  in the calling script.
- **Lines 29–32**: warns if the `docker/` directory existed but had zero
  subdirectories — a different failure mode than "directory doesn't exist"
  (lines 8–12), worth distinguishing since it usually indicates a build
  layout that changed underneath this script.
