#!/usr/bin/env bash
set -euo pipefail

# ─────────────────────────────────────────────────────────────────────────────
# sweep_des.sh
#
# Runs the Metafor DES data-generation script once per (rho, rho_fault) pair,
# each into its own uniquely-named subdirectory of $SWEEP_DIR, then runs
# analyse_des.py over the whole sweep.
#
# WHY PER-COMBO SUBDIRECTORIES
# -----------------------------
# analyse_des.py's find_experiment_dirs() treats every directory that
# contains a `data/*_exp_results.csv` as one independent "experiment". The
# DES script writes its CSVs into a `data/` folder under whatever directory
# it's invoked from, so each (rho, rho_fault) run needs its own working
# directory or later runs would clobber earlier ones' output.
#
# HOW rho / rho_fault GET ENCODED
# --------------------------------
# analyse_des.py's parse_dir_name() only recognizes these tokens in a
# directory's basename: rho, fault_duration_pct (or fd), retry, queue,
# timeout. rho_fault isn't one of them -- so besides embedding it in the
# name for human readability (rf<value>), we ALSO stash it in the "timeout"
# slot. That has nothing to do with an actual request timeout; it's purely
# so that plot_vulnerability_analysis's existing "one figure per distinct
# timeout value" grouping gives us one vulnerability map per rho_fault
# value instead of collapsing every rho_fault at a given rho onto the same
# (rho, fault_duration_pct) point. A plain-text params file is also written
# into each run directory so the true parameters are never ambiguous.
#
# FAULT_START_RATIO CAVEAT
# --------------------------
# The DES script hard-codes fault_start = [0.45 * sim_time, sim_time]. The
# --fault-start-ratio passed to analyse_des.py MUST match that (0.45), not
# the 0.3 shown in some example invocations, or the pre/post-fault windows
# analyse_des.py computes will be wrong.
# ─────────────────────────────────────────────────────────────────────────────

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
SIM_TIME=120

# fault_duration is held fixed across the sweep, expressed as a fraction of
# sim_time (fault_duration_pct) since that's what analyse_des.py needs to
# window the post-fault period.
FAULT_DURATION_PCT=0.10
FAULT_DURATION=$(python3 -c "print(${SIM_TIME} * ${FAULT_DURATION_PCT})")

# Must match the DES script's hard-coded fault_start = 0.45 * sim_time.
FAULT_START_RATIO=0.45

QUEUE_TYPE="fifo"
DIST="exp"

# ── Sweep grid: edit these to change what gets swept ─────────────────────────
RHO_VALUES=(0.1 0.2 0.3 0.4 0.5)
RHO_FAULT_VALUES=(2)

# Start from a clean sweep directory each time (comment out to keep old runs).
rm -rf "$SWEEP_DIR"
mkdir -p "$SWEEP_DIR"

for rho in "${RHO_VALUES[@]}"; do
  for rho_fault in "${RHO_FAULT_VALUES[@]}"; do

    run_name="rho${rho}_rf${rho_fault}_fd${FAULT_DURATION_PCT}_timeout${rho_fault}"
    run_dir="${SWEEP_DIR}/${run_name}"
    mkdir -p "$run_dir"

    echo "=== rho=${rho}  rho_fault=${rho_fault}  fault_duration=${FAULT_DURATION}s -> ${run_dir} ==="

    # Human-readable record of the true parameters (the dir name's
    # "timeout" token is a parse_dir_name() trick, not a real timeout).
    cat > "${run_dir}/run_params.txt" <<EOF
rho=${rho}
rho_fault=${rho_fault}
fault_duration=${FAULT_DURATION}
fault_duration_pct=${FAULT_DURATION_PCT}
sim_time=${SIM_TIME}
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
          --sim_time "$SIM_TIME" \
          --fault_duration "$FAULT_DURATION" \
          --queue_type "$QUEUE_TYPE" \
          --dist "$DIST"
    )
  done
done

echo "=== Sweep complete. Running analysis ==="

python3 "$SCRIPT_ANALYSIS_ABS" "$SWEEP_DIR" \
    --ks-threshold 0.1 \
    --sim-time "$SIM_TIME" \
    --fault-start-ratio "$FAULT_START_RATIO" \
    --n-windows 20 \
    --settling-window 3 \
    --goodput-threshold 0.5 \
    --save-dir ./plots