#!/usr/bin/env bash

load_pipeline_config() {
    local wiring_dir="$1"
    local lib_dir
    lib_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    local config_file="${wiring_dir}/sweep.config.json"

    if [[ ! -f "$config_file" ]]; then
        echo "ERROR: no config file at $config_file" >&2
        echo "" >&2
        echo "Every stage of this pipeline reads its configuration from" >&2
        echo "<wiring_dir>/sweep.config.json -- copy sweep.config.example.json" >&2
        echo "into your project's wiring directory (next to impl/, abstract/," >&2
        echo "specs/) as sweep.config.json and edit it there." >&2
        exit 1
    fi

    local out
    out="$(python3 "${lib_dir}/print_config_env.py" "$config_file")" || exit 1
    eval "$out"

    # shellcheck disable=SC2034  # consumed by every caller after sourcing this file, not by load_config.sh itself
    CONFIG_FILE="$config_file"
}
