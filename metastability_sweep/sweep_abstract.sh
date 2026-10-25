#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/load_config.sh
source "$SCRIPT_DIR/lib/load_config.sh"
# shellcheck source=lib/ensure_venv.sh
source "$SCRIPT_DIR/lib/ensure_venv.sh"

WIRING_DIR=""
RESULTS_DIR=""
DES_SCRIPT_OVERRIDE=""

usage() {
    echo "Usage: $0 -s WIRING_DIR -r RESULTS_DIR [--des-script PATH]" >&2
    exit 1
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        -s) WIRING_DIR="$2"; shift 2 ;;
        -r) RESULTS_DIR="$2"; shift 2 ;;
        --des-script) DES_SCRIPT_OVERRIDE="$2"; shift 2 ;;
        -h|--help) usage ;;
        *) echo "Unknown argument: $1" >&2; usage ;;
    esac
done
[[ -z "$WIRING_DIR" ]] && { echo "ERROR: -s WIRING_DIR is required" >&2; usage; }
[[ -z "$RESULTS_DIR" ]] && { echo "ERROR: -r RESULTS_DIR is required" >&2; usage; }
if [[ ! -d "$WIRING_DIR" ]]; then
    echo "ERROR: wiring directory does not exist: $WIRING_DIR" >&2
    exit 1
fi

load_pipeline_config "$WIRING_DIR"

if [[ -n "$DES_SCRIPT_OVERRIDE" ]]; then
    SCRIPT_ABS="$(realpath "$DES_SCRIPT_OVERRIDE")"
else
    SCRIPT_ABS="$("$SCRIPT_DIR/build_abstract.sh" -s "$WIRING_DIR" -r "$RESULTS_DIR")"
fi
echo "Using DES script: $SCRIPT_ABS"

mkdir -p "$RESULTS_DIR/des_sweep" "$RESULTS_DIR/des_analysis"
SWEEP_DIR="$RESULTS_DIR/des_sweep"

read -r -a RHO_VALUES_ARR <<< "$RHO_VALUES"
read -r -a FAULT_DURATION_VALUES <<< "$FAULT_DURATIONS"

echo "Config: $CONFIG_FILE"
echo "  rho_values      = ${RHO_VALUES_ARR[*]}"
echo "  rho_fault       = $RHO_FAULT"
echo "  fault_durations = ${FAULT_DURATION_VALUES[*]}"
echo "  warmup/tail     = ${WARMUP}s / ${TAIL}s"

START_SECONDS=$SECONDS

for rho in "${RHO_VALUES_ARR[@]}"; do
    for fault_duration in "${FAULT_DURATION_VALUES[@]}"; do

        sim_time=$(python3 -c "print(${WARMUP} + ${fault_duration} + ${TAIL})")
        fault_time=$WARMUP
        fault_duration_pct=$(python3 -c "print(${fault_duration} / ${sim_time})")

        run_name="rho${rho}_rf${RHO_FAULT}_fd${fault_duration}"
        run_dir="${SWEEP_DIR}/${run_name}"
        mkdir -p "$run_dir"

        echo "=== rho=${rho}  rho_fault=${RHO_FAULT}  fault_duration=${fault_duration}s  sim_time=${sim_time}s -> ${run_dir} ==="

        cat > "${run_dir}/run_params.txt" <<EOF
rho=${rho}
rho_fault=${RHO_FAULT}
warmup_duration=${WARMUP}
fault_duration=${fault_duration}
tail_duration=${TAIL}
sim_time=${sim_time}
fault_time=${fault_time}
fault_duration_pct=${fault_duration_pct}
total_time=${TOTAL_TIME}
step_time=${STEP_TIME}
queue_type=${QUEUE_TYPE}
dist=${DIST}
EOF

        (
            cd "$run_dir"
            python3 "$SCRIPT_ABS" \
                --total_time "$TOTAL_TIME" \
                --rho "$rho" \
                --rho_fault "$RHO_FAULT" \
                --step_time "$STEP_TIME" \
                --sim_time "$sim_time" \
                --fault_time "$fault_time" \
                --fault_duration "$fault_duration" \
                --queue_type "$QUEUE_TYPE" \
                --dist "$DIST"
        )
    done
done

echo "=== Sweep complete. Classifying with analyse_des.py ==="
ensure_venv "$WIRING_DIR"
"$VENV_PYTHON" "$SCRIPT_DIR/analyse_des.py" \
    --ks-threshold "$KS_THRESHOLD" \
    --goodput-threshold "$GOODPUT_THRESHOLD" \
    --pre-fault-baseline-window "$PRE_FAULT_BASELINE_WINDOW" \
    --post-fault-comparison-window "$POST_FAULT_COMPARISON_WINDOW" \
    --input-dir "$SWEEP_DIR" \
    --output-dir "$RESULTS_DIR/des_analysis"

ELAPSED=$(( SECONDS - START_SECONDS )) 

echo "=== Abstract sweep + classification complete in ${ELAPSED}s ==="
echo "=== Abstract sweep + classification complete in ${ELAPSED}s ===" >elapsed.txt
echo "Results: $RESULTS_DIR/des_analysis/classification_results.csv"
