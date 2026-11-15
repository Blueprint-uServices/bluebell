#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/load_config.sh
source "$SCRIPT_DIR/lib/load_config.sh"
# shellcheck source=lib/abstract_model.sh
source "$SCRIPT_DIR/lib/abstract_model.sh"

WIRING_DIR=""
RESULTS_DIR=""
MODEL_ARG=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        -s) WIRING_DIR="$2"; shift 2 ;;
        -r) RESULTS_DIR="$2"; shift 2 ;;
        --model) MODEL_ARG="$2"; shift 2 ;;
        -h|--help) echo "Usage: $0 -s WIRING_DIR -r RESULTS_DIR [--model des|ctmc]" >&2; exit 1 ;;
        *) echo "Unknown argument: $1" >&2; exit 1 ;;
    esac
done
[[ -z "$WIRING_DIR" || -z "$RESULTS_DIR" ]] && { echo "ERROR: -s WIRING_DIR and -r RESULTS_DIR are required" >&2; exit 1; }
if [[ ! -f "$WIRING_DIR/abstract/main.go" ]]; then
    echo "ERROR: main.go not found at $WIRING_DIR/abstract/main.go" >&2
    exit 1
fi

load_pipeline_config "$WIRING_DIR"
resolve_abstract_model "$MODEL_ARG"

ABSTRACT_DIR="$WIRING_DIR/abstract"
PTRACES_FILE="$ABSTRACT_DIR/ptraces.json"
if [[ ! -f "$PTRACES_FILE" ]]; then
    echo "ERROR: generated ptraces.json not found: $PTRACES_FILE" >&2
    echo "Run discover_peak.sh first -- it captures and processes a Jaeger trace" >&2
    echo "and places the generated ptraces.json beside abstract/main.go." >&2
    exit 1
fi

if [[ ! -f "$ABSTRACT_DIR/ptraces.service_time.json" ]]; then
    echo "WARNING: $ABSTRACT_DIR/ptraces.service_time.json not found; service rates fall back to observed throughput." >&2
fi

BUILD_DIR="$RESULTS_DIR/$ABS_BUILD_SUBDIR"

echo "Building ${ABSTRACT_MODEL^^} abstract model (spec=$SPEC) -> $BUILD_DIR" >&2
METAFOR_MODELS="$ABSTRACT_MODEL" go run -C "$WIRING_DIR/abstract" main.go -w "$SPEC" -o "$BUILD_DIR" --threads "$THREADS" \
        --queue "$QUEUE" \
        --retries "$RETRIES" \
        --timeout "$TIMEOUT">&2

SCRIPT=$(find "$BUILD_DIR" -maxdepth 3 -name "$ABS_ARTIFACT_GLOB" 2>/dev/null | head -n1)
if [[ -z "${SCRIPT:-}" ]]; then
    echo "ERROR: build succeeded but no $ABS_ARTIFACT_GLOB found under $BUILD_DIR" >&2
    echo "(Does abstract/main.go honour METAFOR_MODELS, i.e. call metafor.ModelKindsFromEnv? The CTMC model also needs a linear chain of services.)" >&2
    exit 1
fi

realpath "$SCRIPT"
