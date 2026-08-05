#!/usr/bin/env bash
set -euo pipefail

# ─────────────────────────────────────────────────────────────────────────────
# des.sh (sweep_des.sh)
#
# Runs the Metafor DES data‑generation script once per (rho, rho_fault,
# fault_duration) triple, each into its own uniquely‑named subdirectory of
# $SWEEP_DIR, then runs analyse_des.py over the whole sweep.
#
# Usage: des.sh [-s source_dir] [-r results_dir]
#
# -s source_dir : path to the Go source tree (contains main.go, build/, etc.)
# -r results_dir: where to store the DES sweep and plots (default: $BLUEBELL_ROOT/results)
#
# WHY PER‑COMBO SUBDIRECTORIES
# -----------------------------
# analyse_des.py's find_experiment_dirs() treats every directory that
# contains a `data/*_exp_results.csv` as one independent "experiment". The
# DES script writes its CSVs into a `data/` folder under whatever directory
# it's invoked from, so each (rho, rho_fault, fault_duration) run needs its
# own working directory or later runs would clobber earlier ones' output.
#
# NOTE ON PATHS: paths are resolved against this script's own location
# (SCRIPT_DIR), not the caller's working directory, so it can be placed at
# the root of the repo (e.g. ~/bluebell/des.sh) and invoked from anywhere.

# ── Resolve locations ─────────────────────────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BLUEBELL_ROOT="$SCRIPT_DIR"                   # where this script lives

# Defaults
SOURCE_DIR="$BLUEBELL_ROOT"
RESULTS_DIR="$BLUEBELL_ROOT/results"

# Parse optional arguments
while getopts "s:r:" opt; do
  case $opt in
    s) SOURCE_DIR="$OPTARG" ;;
    r) RESULTS_DIR="$OPTARG" ;;
    *) echo "Usage: $0 [-s source_dir] [-r results_dir]" >&2; exit 1 ;;
  esac
done
shift $((OPTIND-1))

# Validate source directory
if [ ! -d "$SOURCE_DIR" ]; then
    echo "ERROR: Source directory does not exist: $SOURCE_DIR" >&2
    exit 1
fi
# The DES Python script is built by the Go toolchain – it should exist already.
DES_SCRIPT="$SOURCE_DIR/build/des_exp/des_exp_metafor_des_dsl.py"
if [ ! -f "$DES_SCRIPT" ]; then
    echo "ERROR: DES simulation script not found at $DES_SCRIPT" >&2
    echo "Please build the project first (e.g. via bluebell_run.sh or go run main.go ...)" >&2
    exit 1
fi

# Create results subdirectories
mkdir -p "$RESULTS_DIR/des_sweep" "$RESULTS_DIR/plots"

export SOURCE_DIR RESULTS_DIR BLUEBELL_ROOT

# ── Paths (build artefacts live under the source tree) ───────────────────
SCRIPT="$SOURCE_DIR/build/des_exp/des_exp_metafor_des_dsl.py"
SWEEP_DIR="$RESULTS_DIR/des_sweep"                # output goes into results dir

# Resolve to absolute paths *before* we start cd'ing into per‑run directories.
SCRIPT_ABS="$(realpath "$SCRIPT")"

# ── Fixed simulation parameters ─────────────────────────────────────────────
TOTAL_TIME=1000000
STEP_TIME=0.5
KS_THRESHOLD=0.25
COMPARISON_WINDOW=5

# ── Timeline durations (seconds) ──────────────────────────────────────────────
WARMUP_DURATION=60    # time before the fault begins
TAIL_DURATION=60       
QUEUE_TYPE="fifo"
DIST="exp"

# ── Sweep grid: edit these to change what gets swept ─────────────────────────
RHO_VALUES=(0.1 0.2 0.3 0.4 0.5 0.6 0.7 0.8 0.9 0.95 0.99)
RHO_FAULT_VALUES=(2)
FAULT_DURATION_VALUES=(10 20 30)

# ── Prepare sweep directory ──────────────────────────────────────────────────
# rm -rf "$SWEEP_DIR"
# mkdir -p "$SWEEP_DIR"

# Record start time for elapsed‑time measurement
START_SECONDS=$SECONDS

# # ── Run simulations ──────────────────────────────────────────────────────────
# for rho in "${RHO_VALUES[@]}"; do
#   for rho_fault in "${RHO_FAULT_VALUES[@]}"; do
#     for fault_duration in "${FAULT_DURATION_VALUES[@]}"; do

#       sim_time=$(python3 -c "print(${WARMUP_DURATION} + ${fault_duration} + ${TAIL_DURATION})")
#       fault_time=$WARMUP_DURATION
#       fault_duration_pct=$(python3 -c "print(${fault_duration} / ${sim_time})")
#       fault_start_ratio=$(python3 -c "print(${fault_time} / ${sim_time})")

#       run_name="rho${rho}_rf${rho_fault}_fd${fault_duration_pct}"
#       run_dir="${SWEEP_DIR}/${run_name}"
#       mkdir -p "$run_dir"

#       echo "=== rho=${rho}  rho_fault=${rho_fault}  warmup=${WARMUP_DURATION}s  fault_duration=${fault_duration}s  tail=${TAIL_DURATION}s  sim_time=${sim_time}s -> ${run_dir} ==="

#       cat > "${run_dir}/run_params.txt" <<EOF
# rho=${rho}
# rho_fault=${rho_fault}
# warmup_duration=${WARMUP_DURATION}
# fault_duration=${fault_duration}
# tail_duration=${TAIL_DURATION}
# sim_time=${sim_time}
# fault_time=${fault_time}
# fault_duration_pct=${fault_duration_pct}
# fault_start_ratio=${fault_start_ratio}
# total_time=${TOTAL_TIME}
# step_time=${STEP_TIME}
# queue_type=${QUEUE_TYPE}
# dist=${DIST}
# note=the "timeout" token in this directory's name encodes rho_fault, not an actual request timeout
# EOF

#       (
#         cd "$run_dir"
#         python3 "$SCRIPT_ABS" \
#             --total_time "$TOTAL_TIME" \
#             --rho "$rho" \
#             --rho_fault "$rho_fault" \
#             --step_time "$STEP_TIME" \
#             --sim_time "$sim_time" \
#             --fault_time "$fault_time" \
#             --fault_duration "$fault_duration" \
#             --queue_type "$QUEUE_TYPE" \
#             --dist "$DIST" \
#             # --measure_mixing_time
#       )
#     done
#   done
# done

# ── Analysis ─────────────────────────────────────────────────────────────────
echo "=== Sweep complete. Running analysis ==="
python3 analyse_des.py --ks-threshold "$KS_THRESHOLD" --goodput-threshold 0.9 --comparison-window "$COMPARISON_WINDOW" --input-dir "$SWEEP_DIR" --output-dir "$RESULTS_DIR/des_analysis" 

# ── Timing ───────────────────────────────────────────────────────────────────
ELAPSED=$(( SECONDS - START_SECONDS ))
echo "=== Total elapsed time: $ELAPSED seconds ==="

# Save a copy of all parameters to the sweep directory for reproducibility
CONFIG_FILE="$SWEEP_DIR/sweep_config.txt"
{
    echo "# Sweep configuration generated on $(date)"
    echo "# Command: $0 $@"
    echo ""
    echo "# ── Sweep parameters ──"
    echo "RHO_VALUES=(${RHO_VALUES[@]})"
    echo "RHO_FAULT_VALUES=(${RHO_FAULT_VALUES[@]})"
    echo "FAULT_DURATION_VALUES=(${FAULT_DURATION_VALUES[@]})"
    echo ""
    echo "# ── Fixed timeline ──"
    echo "WARMUP_DURATION=$WARMUP_DURATION"
    echo "TAIL_DURATION=$TAIL_DURATION"
    echo "TOTAL_TIME=$TOTAL_TIME"
    echo "STEP_TIME=$STEP_TIME"
    echo "QUEUE_TYPE=$QUEUE_TYPE"
    echo "DIST=$DIST"
    echo ""
    echo "# ── Analysis parameters ──"
    echo "KS_THRESHOLD=$KS_THRESHOLD"
    echo "COMPARISON_WINDOW=$COMPARISON_WINDOW"
    echo "ELAPSED TIME=$ELAPSED"
} > "$CONFIG_FILE"

echo "Sweep configuration saved to $CONFIG_FILE"