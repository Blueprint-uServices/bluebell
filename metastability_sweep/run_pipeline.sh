#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

WIRING_DIR=""
RESULTS_DIR=""
PEAK_THROUGHPUT=""
MODEL_ARG=""

usage() {
    echo "Usage: $0 -s WIRING_DIR -r RESULTS_DIR [--peak-throughput N] [--model des|ctmc]" >&2
    exit 1
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        -s) WIRING_DIR="$2"; shift 2 ;;
        -r) RESULTS_DIR="$2"; shift 2 ;;
        --peak-throughput) PEAK_THROUGHPUT="$2"; shift 2 ;;
        --model) MODEL_ARG="$2"; shift 2 ;;
        -h|--help) usage ;;
        *) echo "Unknown argument: $1" >&2; usage ;;
    esac
done
[[ -z "$WIRING_DIR" ]] && { echo "ERROR: -s WIRING_DIR is required" >&2; usage; }
[[ -z "$RESULTS_DIR" ]] && { echo "ERROR: -r RESULTS_DIR is required" >&2; usage; }

WIRING_DIR="$(cd "$WIRING_DIR" && pwd)"
mkdir -p "$RESULTS_DIR"
RESULTS_DIR="$(cd "$RESULTS_DIR" && pwd)"

if [[ ! -f "$WIRING_DIR/sweep.config.json" ]]; then
    echo "ERROR: no sweep.config.json in $WIRING_DIR" >&2
    echo "Copy $SCRIPT_DIR/sweep.config.example.json there and edit it first." >&2
    exit 1
fi

source "$SCRIPT_DIR/lib/load_config.sh"
# shellcheck source=lib/abstract_model.sh
source "$SCRIPT_DIR/lib/abstract_model.sh"
load_pipeline_config "$WIRING_DIR"
resolve_abstract_model "$MODEL_ARG"
echo "Abstract model: $ABSTRACT_MODEL"

section() { echo; echo "########################################################"; echo "# $*"; echo "########################################################"; }

if [[ -z "$PEAK_THROUGHPUT" ]]; then
    section "Stage 0: discovering peak throughput"
    PEAK_THROUGHPUT="$("$SCRIPT_DIR/discover_peak.sh" -s "$WIRING_DIR" -r "$RESULTS_DIR" | tail -n1)"
    if [[ ! -f "$WIRING_DIR/abstract/ptraces.json" ]]; then
        echo "WARNING: discover_peak.sh did not produce a processed trace file" \
             "(Jaeger unreachable, or cmd/process_traces not found)." >&2
        echo "Place a processed trace file at $WIRING_DIR/abstract/ptraces.json before" \
             "stage 1 runs, or it will fail." >&2
    fi
else
    section "Stage 0: skipped (--peak-throughput $PEAK_THROUGHPUT given)"
    echo "No fresh trace file will be captured; $WIRING_DIR/abstract/ptraces.json must already exist."
fi
echo "Peak throughput: $PEAK_THROUGHPUT"

section "Stage 1: abstract-model sweep (${ABSTRACT_MODEL^^})"
"$SCRIPT_DIR/sweep_abstract.sh" -s "$WIRING_DIR" -r "$RESULTS_DIR" \
    --peak-throughput "$PEAK_THROUGHPUT" --model "$ABSTRACT_MODEL"

section "Stage 2: selecting vulnerable/metastable configs"
CANDIDATES_CSV="$RESULTS_DIR/candidate_configs.csv"
python3 "$SCRIPT_DIR/select_configs.py" \
    --input "$RESULTS_DIR/$ABS_ANALYSIS_SUBDIR/classification_results.csv" \
    --output "$CANDIDATES_CSV" --include $INCLUDE
N_CANDIDATES=$(($(wc -l < "$CANDIDATES_CSV") - 1))
if [[ "$N_CANDIDATES" -le 0 ]]; then
    section "No vulnerable/metastable configs found -- pipeline complete"
    echo "The abstract model found every swept config stable; nothing to confirm on the real system."
    exit 0
fi

section "Stage 3: real-system sweep ($N_CANDIDATES config(s))"
"$SCRIPT_DIR/sweep_real.sh" -s "$WIRING_DIR" -r "$RESULTS_DIR" \
    --peak-throughput "$PEAK_THROUGHPUT" --configs "$CANDIDATES_CSV"

section "Stage 4: comparing abstract predictions to real-system results"
python3 "$SCRIPT_DIR/compare_results.py" \
    --wiring-dir "$WIRING_DIR" \
    --candidates "$CANDIDATES_CSV" \
    --real-sweep-dir "$RESULTS_DIR/sweep_logs" \
    --output "$RESULTS_DIR/confirmed_metastability_report.csv"

section "Pipeline complete"
echo "Abstract classification : $RESULTS_DIR/$ABS_ANALYSIS_SUBDIR/classification_results.csv"
echo "Candidate configs        : $CANDIDATES_CSV"
echo "Real-system runs         : $RESULTS_DIR/sweep_logs/"
echo "Final report              : $RESULTS_DIR/confirmed_metastability_report.csv"
