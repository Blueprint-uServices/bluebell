#!/usr/bin/env bash
set -euo pipefail

# ─────────────────────────────────────────────────────────────────────────────
# run_pipeline.sh
#
# End-to-end metastability pipeline for a Blueprint project: sweeps request
# rate x fault duration (fixed fault size) in the abstract DES model first,
# then replays only the configs it flagged vulnerable/metastable against
# the real, deployed system, and reports whether each was confirmed.
#
# EVERYTHING about the sweep -- deploy params, servers, the rho grid,
# rho_fault, fault durations, warmup/tail, DES params, classification
# thresholds, even the trace file the abstract model is built from -- comes
# from ONE file: <WIRING_DIR>/sweep.config.json. Copy
# sweep.config.example.json into your wiring directory (next to impl/,
# abstract/, specs/) as sweep.config.json and edit it there; nothing else
# in this pipeline needs touching.
#
# Stages:
#   0.  discover_peak.sh   -- find the real system's peak throughput
#   0b. build_abstract.sh  -- build the DES python script from the wiring dir
#   1.  sweep_abstract.sh  -- 2D sweep in the abstract model + classify
#   2.  select_configs.py  -- keep only vulnerable/metastable configs
#   3.  sweep_real.sh      -- replay those configs on the real system + classify
#   4.  compare_results.py -- report which predictions the real system confirmed
#
# Usage:
#   run_pipeline.sh -s WIRING_DIR -r RESULTS_DIR [--peak-throughput N]
#
# --peak-throughput skips stage 0 (e.g. if you already know it from a
# previous run, or from bluebell_run.sh) and uses the given value directly.
# ─────────────────────────────────────────────────────────────────────────────

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

WIRING_DIR=""
RESULTS_DIR=""
PEAK_THROUGHPUT=""

usage() {
    echo "Usage: $0 -s WIRING_DIR -r RESULTS_DIR [--peak-throughput N]" >&2
    exit 1
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        -s) WIRING_DIR="$2"; shift 2 ;;
        -r) RESULTS_DIR="$2"; shift 2 ;;
        --peak-throughput) PEAK_THROUGHPUT="$2"; shift 2 ;;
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

section() { echo; echo "########################################################"; echo "# $*"; echo "########################################################"; }

# ── Stage 0: peak-throughput discovery ────────────────────────────────────────
if [[ -z "$PEAK_THROUGHPUT" ]]; then
    section "Stage 0: discovering peak throughput"
    PEAK_THROUGHPUT="$("$SCRIPT_DIR/discover_peak.sh" -s "$WIRING_DIR" -r "$RESULTS_DIR" | tail -n1)"
else
    section "Stage 0: skipped (--peak-throughput $PEAK_THROUGHPUT given)"
fi
echo "Peak throughput: $PEAK_THROUGHPUT"

# ── Stage 1: abstract-model 2D sweep + classification ─────────────────────────
section "Stage 1: abstract-model sweep"
"$SCRIPT_DIR/sweep_abstract.sh" -s "$WIRING_DIR" -r "$RESULTS_DIR"

# ── Stage 2: select vulnerable/metastable configs ─────────────────────────────
section "Stage 2: selecting vulnerable/metastable configs"
CANDIDATES_CSV="$RESULTS_DIR/candidate_configs.csv"
python3 "$SCRIPT_DIR/select_configs.py" \
    --input "$RESULTS_DIR/des_analysis/classification_results.csv" \
    --output "$CANDIDATES_CSV"

N_CANDIDATES=$(($(wc -l < "$CANDIDATES_CSV") - 1))
if [[ "$N_CANDIDATES" -le 0 ]]; then
    section "No vulnerable/metastable configs found -- pipeline complete"
    echo "The abstract model found every swept config stable; nothing to confirm on the real system."
    exit 0
fi

# ── Stage 3: real-system sweep of just those configs ──────────────────────────
section "Stage 3: real-system sweep ($N_CANDIDATES config(s))"
"$SCRIPT_DIR/sweep_real.sh" -s "$WIRING_DIR" -r "$RESULTS_DIR" \
    --peak-throughput "$PEAK_THROUGHPUT" --configs "$CANDIDATES_CSV"

# ── Stage 4: compare abstract predictions to real-system results ──────────────
section "Stage 4: comparing abstract predictions to real-system results"
python3 "$SCRIPT_DIR/compare_results.py" \
    --wiring-dir "$WIRING_DIR" \
    --candidates "$CANDIDATES_CSV" \
    --real-sweep-dir "$RESULTS_DIR/sweep_logs" \
    --output "$RESULTS_DIR/confirmed_metastability_report.csv"

section "Pipeline complete"
echo "Abstract classification : $RESULTS_DIR/des_analysis/classification_results.csv"
echo "Candidate configs        : $CANDIDATES_CSV"
echo "Real-system runs         : $RESULTS_DIR/sweep_logs/"
echo "Final report              : $RESULTS_DIR/confirmed_metastability_report.csv"
