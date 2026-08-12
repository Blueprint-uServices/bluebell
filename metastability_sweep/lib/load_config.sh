#!/usr/bin/env bash
#
# lib/load_config.sh
#
# Single source of truth for pipeline configuration. Every stage script
# calls `load_pipeline_config "$WIRING_DIR"` (after parsing its own -w flag)
# to load <WIRING_DIR>/sweep.config.json into shell variables. No script in
# this pipeline hardcodes its own default rho grid, fault durations, deploy
# params, or thresholds -- they all come from that one file, so e.g.
# rho_fault can never drift between the abstract sweep and the real-system
# sweep the way it could if each stage took its own --rho-fault flag with
# its own separate default.
#
# Loaded variables (see sweep.config.example.json for the schema):
#   SPEC, THREADS, QUEUE, RETRIES, TIMEOUT, TRACE_FILE,
#   RHO_VALUES, RHO_FAULT, FAULT_DURATIONS, WARMUP, TAIL,
#   TOTAL_TIME, STEP_TIME, QUEUE_TYPE, DIST,
#   KS_THRESHOLD, GOODPUT_THRESHOLD, COMPARISON_WINDOW,
#   N_WINDOWS, SETTLING_WINDOW, CLASSIFICATION_WINDOW,
#   START_TPUT, MAX_TPUT_CAP, PROBE_DURATION
#
# RHO_VALUES and FAULT_DURATIONS load as space-separated strings; use
# `read -r -a ARR <<< "$RHO_VALUES"` etc. to get bash arrays.
#
# There's deliberately no SERVERS field: deployed container names are read
# directly from the build directory's docker/ subfolder structure (see
# lib/collect_queue_logs.sh) rather than a separately-maintained list here,
# so they can't go stale as services are added/removed/renamed.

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
