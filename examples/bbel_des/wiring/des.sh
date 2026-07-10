#!/usr/bin/env bash
set -euo pipefail

# ─────────────────────────────────────────────────────────────────────────────
# sweep_des.sh
#
# Runs the Metafor DES data-generation script once per (rho, rho_fault,
# fault_duration) triple, each into its own uniquely-named subdirectory of
# $SWEEP_DIR, then runs analyse_des.py over the whole sweep.
#
# WHY PER-COMBO SUBDIRECTORIES
# -----------------------------
# analyse_des.py's find_experiment_dirs() treats every directory that
# contains a `data/*_exp_results.csv` as one independent "experiment". The
# DES script writes its CSVs into a `data/` folder under whatever directory
# it's invoked from, so each (rho, rho_fault, fault_duration) run needs its
# own working directory or later runs would clobber earlier ones' output.

# ── Paths (adjust if your build layout differs) ──────────────────────────────
SCRIPT="build/des_exp/des_exp_metafor_des_dsl.py"
SWEEP_DIR="des_sweep"
SCRIPT_ANALYSIS="scripts/analyse_des.py"

# Resolve to absolute paths *before* we start cd'ing into per-run directories.
SCRIPT_ABS="$(realpath "$SCRIPT")"
SCRIPT_ANALYSIS_ABS="$(realpath "$SCRIPT_ANALYSIS")"

# ── Fixed simulation parameters ───────────────────────────────────────────────
TOTAL_TIME=1000000
STEP_TIME=0.5
KS_THRESHOLD=0.2
COMPARISON_WINDOW=40

# ── Timeline durations (seconds) ──────────────────────────────────────────────
WARMUP_DURATION=60    # time before the fault begins
TAIL_DURATION=60       
QUEUE_TYPE="fifo"
DIST="exp"

# ── Sweep grid: edit these to change what gets swept ─────────────────────────
RHO_VALUES=(0.1 0.2 0.3 0.4 0.5)
RHO_FAULT_VALUES=(2)
FAULT_DURATION_VALUES=(10 20 30)

# ── Prepare sweep directory ──────────────────────────────────────────────────
rm -rf "$SWEEP_DIR"
mkdir -p "$SWEEP_DIR"

# Record start time for elapsed-time measurement
START_SECONDS=$SECONDS


# ── Run simulations ──────────────────────────────────────────────────────────
for rho in "${RHO_VALUES[@]}"; do
  for rho_fault in "${RHO_FAULT_VALUES[@]}"; do
    for fault_duration in "${FAULT_DURATION_VALUES[@]}"; do

      sim_time=$(python3 -c "print(${WARMUP_DURATION} + ${fault_duration} + ${TAIL_DURATION})")
      fault_time=$WARMUP_DURATION
      fault_duration_pct=$(python3 -c "print(${fault_duration} / ${sim_time})")
      fault_start_ratio=$(python3 -c "print(${fault_time} / ${sim_time})")

      run_name="rho${rho}_rf${rho_fault}_fd${fault_duration_pct}"
      run_dir="${SWEEP_DIR}/${run_name}"
      mkdir -p "$run_dir"

      echo "=== rho=${rho}  rho_fault=${rho_fault}  warmup=${WARMUP_DURATION}s  fault_duration=${fault_duration}s  tail=${TAIL_DURATION}s  sim_time=${sim_time}s -> ${run_dir} ==="

      cat > "${run_dir}/run_params.txt" <<EOF
rho=${rho}
rho_fault=${rho_fault}
warmup_duration=${WARMUP_DURATION}
fault_duration=${fault_duration}
tail_duration=${TAIL_DURATION}
sim_time=${sim_time}
fault_time=${fault_time}
fault_duration_pct=${fault_duration_pct}
fault_start_ratio=${fault_start_ratio}
total_time=${TOTAL_TIME}
step_time=${STEP_TIME}
queue_type=${QUEUE_TYPE}
dist=${DIST}
note=the "timeout" token in this directory's name encodes rho_fault, not an actual request timeout
EOF

      (
        cd "$run_dir"
        python3 "$SCRIPT_ABS" \
            --total_time "$TOTAL_TIME" \
            --rho "$rho" \
            --rho_fault "$rho_fault" \
            --step_time "$STEP_TIME" \
            --sim_time "$sim_time" \
            --fault_time "$fault_time" \
            --fault_duration "$fault_duration" \
            --queue_type "$QUEUE_TYPE" \
            --dist "$DIST"
      )
    done
  done
done

# ── Analysis ─────────────────────────────────────────────────────────────────
echo "=== Sweep complete. Running analysis ==="
python3 "$SCRIPT_ANALYSIS_ABS" "$SWEEP_DIR" \
    --ks-threshold "$KS_THRESHOLD" \
    --comparison-window "$COMPARISON_WINDOW" \
    --save-dir ./plots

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