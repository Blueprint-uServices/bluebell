#!/usr/bin/env bash
#
# lib/collect_queue_logs.sh
#
# Queue-depth data collection, taken directly from the reference sweep.sh
# this pipeline was built against. It's a one-shot POST-RUN dump, not a
# live poller: each server container already logs queue-depth lines
# (tagged "LOG", in the `elapsed=<seconds> queue_size=<int>` format
# analyse_sweep.py expects) to its own stdout/stderr over the course of the
# run, so collecting them after the run finishes is just:
#
#   docker logs <container> 2>&1 | grep LOG > <run_dir>/queue_<container>.log
#
# Container names are read directly from the build output rather than from
# a separately-maintained list in sweep.config.json: Blueprint's generated
# docker/ directory has one subfolder per deployed container, and the
# folder name IS the container name, so this is a straight directory
# listing rather than a "servers" field that could go stale as services are
# added/removed/renamed. This is why sweep.config.json has no `servers`
# field -- the build directory itself is the single source of truth for
# which containers exist.
#
# collect_queue_logs RUN_DIR BUILD_DIR
#
# For every subdirectory of "<BUILD_DIR>/docker", collects that container's
# log into "<run_dir>/queue_<container>.log". Containers that produce no
# "LOG"-tagged lines (e.g. non-server containers like a Jaeger or workload
# generator sidecar that also happen to have a docker/ subfolder) just get
# an empty log file -- harmless, since analyse_sweep.py's discover_queue_logs
# skips files it can't parse any samples out of.
collect_queue_logs() {
    local run_dir="$1"
    local build_dir="$2"
    local docker_dir="${build_dir}/docker"

    if [[ ! -d "$docker_dir" ]]; then
        echo "WARNING: no docker/ directory at ${docker_dir} -- cannot derive" \
             "container names, no queue logs collected for $(basename "$run_dir")" >&2
        return
    fi

    local found_any=0
    while IFS= read -r ctr_dir; do
        local ctr
        ctr="$(basename "$ctr_dir")"
        found_any=1

        if ! docker inspect "$ctr" > /dev/null 2>&1; then
            echo "WARNING: no running container named '$ctr' (from ${docker_dir}/${ctr})" \
                 "-- no queue log collected for it in $(basename "$run_dir")" >&2
            continue
        fi

        docker logs "$ctr" 2>&1 | grep LOG > "${run_dir}/queue_${ctr}.log" || true
    done < <(find "$docker_dir" -mindepth 1 -maxdepth 1 -type d)

    if [[ "$found_any" -eq 0 ]]; then
        echo "WARNING: no container subfolders found under ${docker_dir}" \
             "-- no queue logs collected for $(basename "$run_dir")" >&2
    fi
}
