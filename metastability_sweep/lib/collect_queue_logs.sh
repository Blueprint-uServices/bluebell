#!/usr/bin/env bash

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
