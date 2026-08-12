#!/usr/bin/env bash
set -euo pipefail

# ─────────────────────────────────────────────────────────────────────────────
# build_abstract.sh
#
# Stage 0b of the metastability pipeline. Builds the Metafor DES abstract
# model artifact (the *_metafor_des_dsl.py script sweep_abstract.sh drives)
# from the project's wiring directory, using the spec name and trace file
# recorded in <WIRING_DIR>/sweep.config.json -- so which trace file backs
# the abstract model is itself part of the single source of truth, not a
# path the caller has to remember to pass around.
#
# Usage:
#   build_abstract.sh -s WIRING_DIR -r RESULTS_DIR
#
# Prints the path to the built *_metafor_des_dsl.py script on stdout.
# ─────────────────────────────────────────────────────────────────────────────

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/load_config.sh
source "$SCRIPT_DIR/lib/load_config.sh"

WIRING_DIR=""
RESULTS_DIR=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        -s) WIRING_DIR="$2"; shift 2 ;;
        -r) RESULTS_DIR="$2"; shift 2 ;;
        -h|--help) echo "Usage: $0 -s WIRING_DIR -r RESULTS_DIR" >&2; exit 1 ;;
        *) echo "Unknown argument: $1" >&2; exit 1 ;;
    esac
done
[[ -z "$WIRING_DIR" || -z "$RESULTS_DIR" ]] && { echo "ERROR: -s WIRING_DIR and -r RESULTS_DIR are required" >&2; exit 1; }
if [[ ! -f "$WIRING_DIR/abstract/main.go" ]]; then
    echo "ERROR: main.go not found at $WIRING_DIR/abstract/main.go" >&2
    exit 1
fi

load_pipeline_config "$WIRING_DIR"

TRACE_FILE_PATH="$TRACE_FILE"
if [[ "$TRACE_FILE_PATH" != /* ]]; then
    # Relative trace_file paths in sweep.config.json are resolved against
    # the wiring directory itself, so the config stays portable across
    # machines/checkouts.
    TRACE_FILE_PATH="$WIRING_DIR/$TRACE_FILE_PATH"
fi
if [[ ! -f "$TRACE_FILE_PATH" ]]; then
    echo "ERROR: trace_file from sweep.config.json not found: $TRACE_FILE_PATH" >&2
    exit 1
fi

BUILD_DIR="$RESULTS_DIR/abstract_build"
mkdir -p "$BUILD_DIR"

echo "Building abstract model (spec=$SPEC, trace=$TRACE_FILE_PATH) -> $BUILD_DIR" >&2
go run -C "$WIRING_DIR" abstract/main.go -w "$SPEC" -o "$BUILD_DIR" -t "$TRACE_FILE_PATH"

SCRIPT=$(find "$BUILD_DIR" -maxdepth 3 -name '*_metafor_des_dsl.py' 2>/dev/null | head -n1)
if [[ -z "${SCRIPT:-}" ]]; then
    echo "ERROR: build succeeded but no *_metafor_des_dsl.py found under $BUILD_DIR" >&2
    echo "(Is DES in the ModelKind list this spec passes to NewServiceTopologyPass?)" >&2
    exit 1
fi

realpath "$SCRIPT"
