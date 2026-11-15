#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/load_config.sh
source "$SCRIPT_DIR/lib/load_config.sh"
# shellcheck source=lib/ensure_venv.sh
source "$SCRIPT_DIR/lib/ensure_venv.sh"
# shellcheck source=lib/abstract_model.sh
source "$SCRIPT_DIR/lib/abstract_model.sh"

WIRING_DIR=""
RESULTS_DIR=""
DES_SCRIPT_OVERRIDE=""
PEAK_THROUGHPUT=""
JOBS_ARG=""
MEM_PER_JOB_ARG=""
MODEL_ARG=""

usage() {
    echo "Usage: $0 -s WIRING_DIR -r RESULTS_DIR [--peak-throughput N] [--jobs N|auto] [--mem-per-job-mb N] [--model des|ctmc] [--script PATH]" >&2
    exit 1
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        -s) WIRING_DIR="$2"; shift 2 ;;
        -r) RESULTS_DIR="$2"; shift 2 ;;
        --des-script|--script) DES_SCRIPT_OVERRIDE="$2"; shift 2 ;;
        --model) MODEL_ARG="$2"; shift 2 ;;
        --peak-throughput) PEAK_THROUGHPUT="$2"; shift 2 ;;
        --jobs) JOBS_ARG="$2"; shift 2 ;;
        --mem-per-job-mb) MEM_PER_JOB_ARG="$2"; shift 2 ;;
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
RESULTS_DIR="$(mkdir -p "$RESULTS_DIR" && cd "$RESULTS_DIR" && pwd)"
WIRING_DIR="$(cd "$WIRING_DIR" && pwd)"

load_pipeline_config "$WIRING_DIR"
ensure_venv
resolve_abstract_model "$MODEL_ARG"

REQUIRED_KEYS=(DISCOVERY_THRESHOLD CALIB_ENABLED CALIB_SIM_TIME CALIB_TOLERANCE)
case "$ABSTRACT_MODEL" in
    des)  REQUIRED_KEYS+=(REQUEST_SCALE CALIB_OVERLOAD) ;;
    ctmc) REQUIRED_KEYS+=(CTMC_MAX_STATES CTMC_REQUEST_SCALE CTMC_STEP_TIME CTMC_BASELINE CTMC_CHAIN_MODEL CTMC_CONTROL CTMC_STRUCTURE) ;;
esac
for required in "${REQUIRED_KEYS[@]}"; do
    [[ -n "${!required:-}" ]] || { echo "ERROR: $CONFIG_FILE has no value for $required (see sweep.config.example.json)" >&2; exit 1; }
done

if [[ -z "$PEAK_THROUGHPUT" && -f "$RESULTS_DIR/peak_throughput.txt" ]]; then
    PEAK_THROUGHPUT="$(tr -d '[:space:]' < "$RESULTS_DIR/peak_throughput.txt")"
fi
[[ -z "$PEAK_THROUGHPUT" ]] && { echo "ERROR: peak throughput required (--peak-throughput N, or $RESULTS_DIR/peak_throughput.txt from stage 0)" >&2; usage; }

if [[ -n "$DES_SCRIPT_OVERRIDE" ]]; then
    SCRIPT_ABS="$(realpath "$DES_SCRIPT_OVERRIDE")"
else
    SCRIPT_ABS="$("$SCRIPT_DIR/build_abstract.sh" -s "$WIRING_DIR" -r "$RESULTS_DIR" --model "$ABSTRACT_MODEL")"
fi
echo "Using ${ABSTRACT_MODEL^^} script: $SCRIPT_ABS"

mkdir -p "$RESULTS_DIR/$ABS_SWEEP_SUBDIR" "$RESULTS_DIR/$ABS_ANALYSIS_SUBDIR"
SWEEP_DIR="$RESULTS_DIR/$ABS_SWEEP_SUBDIR"

read -r -a RHO_VALUES_ARR <<< "$RHO_VALUES"
read -r -a FAULT_DURATION_VALUES <<< "$FAULT_DURATIONS"

echo "Config: $CONFIG_FILE"
echo "  rho_values      = ${RHO_VALUES_ARR[*]}"
echo "  rho_fault       = $RHO_FAULT"
echo "  fault_durations = ${FAULT_DURATION_VALUES[*]}"
echo "  warmup/tail     = ${WARMUP}s / ${TAIL}s"
echo "  abstract model  = $ABSTRACT_MODEL"

build_common_args() {
    case "$ABSTRACT_MODEL" in
        des)
            MODEL_COMMON_ARGS=(--peak_rps "$PEAK_THROUGHPUT" --target_goodput "$DISCOVERY_THRESHOLD" --request_scale "$1")
            ;;
        ctmc)
            MODEL_COMMON_ARGS=(--peak_rps "$PEAK_THROUGHPUT" --target_goodput "$DISCOVERY_THRESHOLD" --request_scale "$1" \
                --max_states "$CTMC_MAX_STATES" --chain_model "$CTMC_CHAIN_MODEL")
            ;;
    esac
}

case "$ABSTRACT_MODEL" in
    des)
        CONFIGURED_SCALE="$REQUEST_SCALE"
        CALIB_EXTRA_ARGS=(--calib_overload "$CALIB_OVERLOAD")
        ;;
    ctmc)
        CONFIGURED_SCALE="$CTMC_REQUEST_SCALE"
        CALIB_EXTRA_ARGS=(--step_time "$CTMC_STEP_TIME")
        ;;
esac
RESOLVED_SCALE=""
build_common_args "$CONFIGURED_SCALE"
echo "  peak_rps        = $PEAK_THROUGHPUT  (target goodput ${DISCOVERY_THRESHOLD}, request_scale ${CONFIGURED_SCALE})"

if [[ "${CALIB_ENABLED,,}" == "true" ]]; then
    CALIB_DIR="$RESULTS_DIR/calibration"
    mkdir -p "$CALIB_DIR"
    echo "=== Calibrating the abstract model once for the whole sweep ==="
    (
        cd "$CALIB_DIR"
        python3 "$SCRIPT_ABS" "${MODEL_COMMON_ARGS[@]}" \
            --calib_only --calib_out "$CALIB_DIR/calibration.json" \
            --calib_sim_time "$CALIB_SIM_TIME" \
            --calib_tolerance "$CALIB_TOLERANCE" \
            "${CALIB_EXTRA_ARGS[@]}" \
            --verbose
    )
    CALIB_SCALE="$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['scale'])" "$CALIB_DIR/calibration.json")"
    RESOLVED_SCALE="$(python3 -c "import json,sys; print(json.load(open(sys.argv[1])).get('request_scale', ''))" "$CALIB_DIR/calibration.json")"
    [[ -n "$RESOLVED_SCALE" ]] && build_common_args "$RESOLVED_SCALE"
    MODEL_COMMON_ARGS+=(--calib_scale "$CALIB_SCALE")
else
    CALIB_SCALE="none"
    MODEL_COMMON_ARGS+=(--no_calibrate)
fi

GRID=()
for rho in "${RHO_VALUES_ARR[@]}"; do
    for fault_duration in "${FAULT_DURATION_VALUES[@]}"; do
        GRID+=("$rho $fault_duration")
    done
done
TOTAL_RUNS=${#GRID[@]}

CORES="$(python3 -c 'import os; print(len(os.sched_getaffinity(0)))')"
JOBS_REQUEST="${JOBS_ARG:-${PARALLEL_JOBS:-auto}}"
MEM_REQUEST="${MEM_PER_JOB_ARG:-${PARALLEL_MEM_PER_JOB_MB:-auto}}"

if [[ "$MEM_REQUEST" == "auto" && "$ABSTRACT_MODEL" == "ctmc" ]]; then
    MEM_PER_JOB_MB=$(( 250 + 3 * 8 * CTMC_MAX_STATES * CTMC_MAX_STATES / 1000000 ))
elif [[ "$MEM_REQUEST" == "auto" ]]; then
    MEM_PER_JOB_MB="$(python3 - "$PEAK_THROUGHPUT" "$REQUEST_SCALE" "$WARMUP" "$TAIL" "$RHO_FAULT" "${FAULT_DURATION_VALUES[*]}" "${RHO_VALUES_ARR[*]}" <<'EOF'
import sys
peak, scale, warmup, tail, rho_fault = (float(x) for x in sys.argv[1:6])
fault_durations = [float(x) for x in sys.argv[6].split()]
rhos = [float(x) for x in sys.argv[7].split()]
arrivals = peak / scale * max(rhos + [rho_fault]) * (warmup + max(fault_durations) + tail)
print(int(150 + arrivals * 0.0022))
EOF
)"
elif [[ "$MEM_REQUEST" =~ ^[1-9][0-9]*$ ]]; then
    MEM_PER_JOB_MB="$MEM_REQUEST"
else
    echo "ERROR: memory per job must be a positive integer (MB) or auto, got '$MEM_REQUEST'" >&2
    exit 1
fi

MEM_AVAIL_MB="$(awk '/^MemAvailable:/ {print int($2 / 1024)}' /proc/meminfo 2>/dev/null || true)"
if [[ "$JOBS_REQUEST" == "auto" || "$JOBS_REQUEST" == "0" ]]; then
    JOBS=$CORES
    JOBS_LIMIT="cores"
    if [[ -n "$MEM_AVAIL_MB" ]]; then
        mem_jobs=$(( MEM_AVAIL_MB * 8 / 10 / MEM_PER_JOB_MB ))
        (( mem_jobs < 1 )) && mem_jobs=1
        if (( mem_jobs < JOBS )); then
            JOBS=$mem_jobs
            JOBS_LIMIT="available memory"
        fi
    fi
elif [[ "$JOBS_REQUEST" =~ ^[1-9][0-9]*$ ]]; then
    JOBS=$JOBS_REQUEST
    JOBS_LIMIT="--jobs / parallel_jobs"
    if [[ -n "$MEM_AVAIL_MB" ]] && (( JOBS * MEM_PER_JOB_MB > MEM_AVAIL_MB )); then
        echo "WARNING: ${JOBS} jobs x ~${MEM_PER_JOB_MB}MB exceeds the ${MEM_AVAIL_MB}MB currently available" >&2
    fi
else
    echo "ERROR: jobs must be a positive integer or auto, got '$JOBS_REQUEST'" >&2
    exit 1
fi
if (( JOBS > TOTAL_RUNS )); then
    JOBS=$TOTAL_RUNS
    JOBS_LIMIT="number of runs"
fi
echo "  parallel jobs   = ${JOBS} of ${TOTAL_RUNS} runs (limited by ${JOBS_LIMIT}; ${CORES} cores, ~${MEM_PER_JOB_MB}MB per job, ${MEM_AVAIL_MB:-unknown}MB available)"

run_point() {
    local rho="$1" fault_duration="$2" run_dir="$3"
    local sim_time fault_time fault_duration_pct rc=0

    sim_time=$(python3 -c "print(${WARMUP} + ${fault_duration} + ${TAIL})")
    fault_time=$WARMUP
    fault_duration_pct=$(python3 -c "print(${fault_duration} / ${sim_time})")

    local model_args=()
    case "$ABSTRACT_MODEL" in
        des)
            mkdir -p "$run_dir/data" "$run_dir/results"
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
peak_rps=${PEAK_THROUGHPUT}
target_goodput=${DISCOVERY_THRESHOLD}
request_scale=${REQUEST_SCALE}
calib_scale=${CALIB_SCALE}
EOF
            model_args=(
                --total_time "$TOTAL_TIME"
                --rho "$rho"
                --rho_fault "$RHO_FAULT"
                --step_time "$STEP_TIME"
                --sim_time "$sim_time"
                --fault_time "$fault_time"
                --fault_duration "$fault_duration"
                --queue_type "$QUEUE_TYPE"
                --dist "$DIST"
            )
            ;;
        ctmc)
            mkdir -p "$run_dir"
            cat > "${run_dir}/run_params.txt" <<EOF
model=ctmc
rho=${rho}
rho_fault=${RHO_FAULT}
warmup_duration=${WARMUP}
fault_duration=${fault_duration}
tail_duration=${TAIL}
sim_time=${sim_time}
fault_time=${fault_time}
fault_duration_pct=${fault_duration_pct}
step_time=${CTMC_STEP_TIME}
baseline=${CTMC_BASELINE}
chain_model=${CTMC_CHAIN_MODEL}
peak_rps=${PEAK_THROUGHPUT}
target_goodput=${DISCOVERY_THRESHOLD}
request_scale=${RESOLVED_SCALE:-$CTMC_REQUEST_SCALE}
calib_scale=${CALIB_SCALE}
EOF
            model_args=(
                --rho "$rho"
                --rho_fault "$RHO_FAULT"
                --step_time "$CTMC_STEP_TIME"
                --sim_time "$sim_time"
                --fault_time "$fault_time"
                --fault_duration "$fault_duration"
                --baseline "$CTMC_BASELINE"
                --pre_window "$PRE_FAULT_BASELINE_WINDOW"
                --post_window "$POST_FAULT_COMPARISON_WINDOW"
                --ks_threshold "$KS_THRESHOLD"
                --goodput_threshold "$GOODPUT_THRESHOLD"
                --out_dir ctmc_data
            )
            [[ "${CTMC_CONTROL,,}" == "true" ]] || model_args+=(--no_control)
            [[ "${CTMC_STRUCTURE,,}" == "true" ]] && model_args+=(--structure)
            ;;
    esac

    (
        cd "$run_dir"
        export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
        exec python3 "$SCRIPT_ABS" "${model_args[@]}" "${MODEL_COMMON_ARGS[@]}"
    ) > "$run_dir/run.log" 2>&1 || rc=$?

    echo "$rc" > "$run_dir/.exit_status"
    return "$rc"
}

declare -A STARTED=() REPORTED=()
LAUNCHED=()
FAILED=()
DONE=0

report_finished() {
    local name dir rc
    for name in ${LAUNCHED[@]+"${LAUNCHED[@]}"}; do
        [[ -n "${REPORTED[$name]:-}" ]] && continue
        dir="$SWEEP_DIR/$name"
        [[ -f "$dir/.exit_status" ]] || continue
        rc="$(cat "$dir/.exit_status")"
        REPORTED[$name]=1
        DONE=$(( DONE + 1 ))
        if [[ "$rc" == "0" ]]; then
            echo "[$DONE/$TOTAL_RUNS] done   $name ($(( SECONDS - STARTED[$name] ))s)"
        else
            FAILED+=("$name")
            echo "[$DONE/$TOTAL_RUNS] FAILED $name (exit $rc); last lines of $dir/run.log:" >&2
            tail -n 8 "$dir/run.log" | sed 's/^/    /' >&2
        fi
    done
}

stop_running_jobs() {
    trap - INT TERM
    echo "Interrupted: stopping the running simulations ..." >&2
    local pid
    for pid in $(jobs -rp); do
        kill -TERM -- "-$pid" 2>/dev/null || true
    done
    wait 2>/dev/null || true
    exit 130
}

START_SECONDS=$SECONDS
set -m
trap stop_running_jobs INT TERM

for point in "${GRID[@]}"; do
    read -r rho fault_duration <<< "$point"

    while (( $(jobs -rp | wc -l) >= JOBS )); do
        wait -n 2>/dev/null || true
        report_finished
    done
    (( ${#FAILED[@]} > 0 )) && break

    run_name="rho${rho}_rf${RHO_FAULT}_fd${fault_duration}"
    run_dir="${SWEEP_DIR}/${run_name}"
    mkdir -p "$run_dir"
    rm -f "$run_dir/.exit_status"
    STARTED[$run_name]=$SECONDS
    LAUNCHED+=("$run_name")
    echo "[start] $run_name  (log: $run_dir/run.log)"
    run_point "$rho" "$fault_duration" "$run_dir" &
done

while (( $(jobs -rp | wc -l) > 0 )); do
    wait -n 2>/dev/null || true
    report_finished
done
report_finished

trap - INT TERM
set +m

if (( ${#FAILED[@]} > 0 )); then
    echo "ERROR: ${#FAILED[@]} run(s) failed, so the sweep was stopped and not classified: ${FAILED[*]}" >&2
    exit 1
fi

ANALYSE_SCRIPT="analyse_${ABSTRACT_MODEL}.py"
echo "=== Sweep complete. Classifying with $ANALYSE_SCRIPT ==="
python3 "$SCRIPT_DIR/$ANALYSE_SCRIPT" \
    --ks-threshold "$KS_THRESHOLD" \
    --goodput-threshold "$GOODPUT_THRESHOLD" \
    --pre-fault-baseline-window "$PRE_FAULT_BASELINE_WINDOW" \
    --post-fault-comparison-window "$POST_FAULT_COMPARISON_WINDOW" \
    --input-dir "$SWEEP_DIR" \
    --output-dir "$RESULTS_DIR/$ABS_ANALYSIS_SUBDIR"

ELAPSED=$(( SECONDS - START_SECONDS )) 

echo "=== Abstract sweep + classification complete in ${ELAPSED}s (${TOTAL_RUNS} runs, ${JOBS} parallel) ==="
echo "=== Abstract sweep + classification complete in ${ELAPSED}s (${TOTAL_RUNS} runs, ${JOBS} parallel) ===" > "$RESULTS_DIR/elapsed_abs.txt"
echo "Results: $RESULTS_DIR/$ABS_ANALYSIS_SUBDIR/classification_results.csv"