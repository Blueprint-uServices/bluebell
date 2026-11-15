#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/load_config.sh
source "$SCRIPT_DIR/lib/load_config.sh"
# shellcheck source=lib/collect_queue_logs.sh
source "$SCRIPT_DIR/lib/collect_queue_logs.sh"
# shellcheck source=lib/ensure_venv.sh
source "$SCRIPT_DIR/lib/ensure_venv.sh"

WIRING_DIR=""
RESULTS_DIR=""
PEAK_THROUGHPUT=""
CONFIGS_CSV=""

usage() {
    echo "Usage: $0 -s WIRING_DIR -r RESULTS_DIR --peak-throughput N --configs candidate_configs.csv" >&2
    exit 1
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        -s) WIRING_DIR="$2"; shift 2 ;;
        -r) RESULTS_DIR="$2"; shift 2 ;;
        --peak-throughput) PEAK_THROUGHPUT="$2"; shift 2 ;;
        --configs) CONFIGS_CSV="$2"; shift 2 ;;
        -h|--help) usage ;;
        *) echo "Unknown argument: $1" >&2; usage ;;
    esac
done
for req_name in WIRING_DIR RESULTS_DIR PEAK_THROUGHPUT CONFIGS_CSV; do
    if [[ -z "${!req_name}" ]]; then
        echo "ERROR: ${req_name} is required" >&2
        usage
    fi
done
if [[ ! -f "$WIRING_DIR/impl/main.go" ]]; then
    echo "ERROR: main.go not found at $WIRING_DIR/impl/main.go" >&2
    exit 1
fi
if [[ ! -f "$CONFIGS_CSV" ]]; then
    echo "ERROR: configs file not found: $CONFIGS_CSV" >&2
    exit 1
fi

load_pipeline_config "$WIRING_DIR"

STOP_ON_FIRST_METASTABLE="${STOP_ON_FIRST_METASTABLE:-False}"
case "${STOP_ON_FIRST_METASTABLE,,}" in
    true|false) ;;
    *) echo "ERROR: stop_on_first_metastable must be true or false, got '$STOP_ON_FIRST_METASTABLE'" >&2; exit 1 ;;
esac

for fd in $FAULT_DURATIONS; do
    if (( fd > TAIL )); then
        echo "WARNING: fault_duration=${fd}s exceeds tail=${TAIL}s in sweep.config.json." \
             "As in the reference sweep.sh, this run's spike process may still be in" \
             "flight when logs are collected and the stack is restarted." >&2
    fi
done

echo "Config: $CONFIG_FILE"
echo "  deploy: threads=$THREADS queue=$QUEUE retries=$RETRIES timeout=$TIMEOUT"
echo "  rho_fault (fault size, fixed): $RHO_FAULT"
echo "  stop_on_first_metastable: ${STOP_ON_FIRST_METASTABLE,,}"
echo "  warmup/tail: ${WARMUP}s / ${TAIL}s"
echo "  peak_throughput: $PEAK_THROUGHPUT"

TIMESTAMP=$(date +%Y%m%d_%H%M%S)
SWEEP_LOGS_DIR="$RESULTS_DIR/sweep_logs"
BUILD_DIR="$RESULTS_DIR/build"
PROCESSED_DIR="$RESULTS_DIR/processed_sweeps/${TIMESTAMP}"
mkdir -p "$SWEEP_LOGS_DIR"

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') | $*"; }

build_stack() {
    log "=== Building stack (threads=$THREADS queue=$QUEUE retries=$RETRIES timeout=$TIMEOUT) ==="
    rm -rf "$BUILD_DIR"
    go run -C "$WIRING_DIR/impl" main.go -o "$BUILD_DIR" \
        -w "$SPEC" --threads "$THREADS" --queue "$QUEUE" \
        --retries "$RETRIES" --timeout "$TIMEOUT" || { log "ERROR: go run failed"; exit 1; }

    WGEN_BIN="$BUILD_DIR/wlgen/wlgen_proc/wlgen_proc/wlgen_proc"
    if [[ ! -x "$WGEN_BIN" ]]; then
        log "ERROR: wlgen binary not found at $WGEN_BIN after build"
        exit 1
    fi
    cp "$BUILD_DIR/.local.env" "$BUILD_DIR/docker/.env"
    docker compose -f "$BUILD_DIR/docker/docker-compose.yml" build

}
reclaim_memory() {
    # 1. Tear down the previous run completely (-v also removes the anonymous Mongo volumes)
    docker compose -f "$BUILD_DIR/docker/docker-compose.yml" down -v --remove-orphans 2>/dev/null || true
    docker ps -aq | xargs -r docker rm -f -v 2>/dev/null || true
    docker volume prune -f  >/dev/null
    docker network prune -f >/dev/null

    # 2. Flush dirty pages, drop page cache/dentries/inodes, defragment free memory
    sync
    echo 3 | sudo tee /proc/sys/vm/drop_caches    >/dev/null
    echo 1 | sudo tee /proc/sys/vm/compact_memory >/dev/null

    sleep 2
}
restart_stack() {
    docker ps -aq | xargs -r docker stop 2>/dev/null | xargs -r docker rm 2>/dev/null || true
    docker compose -f "$BUILD_DIR/docker/docker-compose.yml" up -d
    sleep 5
    set -a
    . "$BUILD_DIR/.local.env"
    set +a
    pkill wlgen_proc || true
}

teardown_stack() {
    log "=== Tearing down stack ==="
    pkill wlgen_proc || true
    docker ps -aq | xargs -r docker stop 2>/dev/null | xargs -r docker rm 2>/dev/null || true
}
trap teardown_stack EXIT

build_stack
mapfile -t CONFIG_LINES < <(python3 - "$CONFIGS_CSV" <<'PYEOF'
import csv, sys
with open(sys.argv[1]) as f:
    for row in csv.DictReader(f):
        print(f"{row['rho']},{row['fault_duration']}")
PYEOF
)

if [[ ${#CONFIG_LINES[@]} -eq 0 ]]; then
    log "No candidate configs in $CONFIGS_CSV -- nothing to run on the real system."
    teardown_stack
    trap - EXIT
    exit 0
fi
log "Loaded ${#CONFIG_LINES[@]} candidate config(s) from $CONFIGS_CSV"

START_SECONDS=$SECONDS
ATTEMPTED=0
STOPPED_AT=""
if [[ "${STOP_ON_FIRST_METASTABLE,,}" == "true" ]]; then
    ensure_venv
fi

for line in "${CONFIG_LINES[@]}"; do
    IFS=',' read -r rho fault_duration <<< "$line"

    baseline_rps=$(python3 -c "print(round(${rho} * ${PEAK_THROUGHPUT}))")
    spike_rps=$(python3 -c "print(round(${RHO_FAULT} * ${PEAK_THROUGHPUT}))")
    spike_delta=$(( spike_rps - baseline_rps ))

    run_name="rho${rho}_rf${RHO_FAULT}_fd${fault_duration}"
    run_dir="${SWEEP_LOGS_DIR}/${run_name}"

    if (( spike_delta <= 0 )); then
        log "Skipping ${run_name}: baseline_rps=${baseline_rps} already >= spike_rps=${spike_rps} (delta <= 0)"
        continue
    fi

    mkdir -p "$run_dir"
    ATTEMPTED=$(( ATTEMPTED + 1 ))
    log "=== Run ${run_name}: baseline_rps=${baseline_rps} spike_rps=${spike_rps} spike_delta=${spike_delta}" \
        "warmup=${WARMUP}s fault_duration=${fault_duration}s tail=${TAIL}s ==="
    reclaim_memory
    restart_stack

    BASELINE_DR=$(( WARMUP + TAIL ))
    BASELINE_START=$(date +%s%3N)
    "$WGEN_BIN" \
        --outfile "$run_dir/baseline.csv" \
        --duration "${BASELINE_DR}s" \
        --tput "$baseline_rps" \
        > "$run_dir/baseline.log" 2>&1 &

    sleep "$WARMUP"

    LOAD_START=$(date +%s%3N)
    "$WGEN_BIN" \
        --outfile "$run_dir/spike.csv" \
        --duration "${fault_duration}s" \
        --tput "$spike_delta" \
        > "$run_dir/spike.log" 2>&1 &

    sleep "$TAIL"

    collect_queue_logs "$run_dir" "$BUILD_DIR"

    cat > "$run_dir/meta.env" <<EOF
RHO=${rho}
BASELINE_RPS=${baseline_rps}
SPIKE_RPS=${spike_rps}
SPIKE_DELTA=${spike_delta}
FAULT_DURATION_S=${fault_duration}
RETRIES=${RETRIES}
QUEUE=${QUEUE}
TIMEOUT=${TIMEOUT}
THREADS=${THREADS}
PEAK_THROUGHPUT=${PEAK_THROUGHPUT}
RHO_FAULT=${RHO_FAULT}
LOAD_OFFSET_MS=$(( LOAD_START - BASELINE_START ))
TOTAL_DURATION_S=${BASELINE_DR}
EOF

    log "Run ${run_name} complete -> ${run_dir}"

    if [[ "${STOP_ON_FIRST_METASTABLE,,}" == "true" ]]; then
        verdict="$(python3 "$SCRIPT_DIR/lib/classify_run.py" \
            --run-dir "$run_dir" \
            --ks-threshold "$KS_THRESHOLD" \
            --goodput-threshold "$GOODPUT_THRESHOLD" \
            --pre-fault-baseline-window "$PRE_FAULT_BASELINE_WINDOW" \
            --post-fault-comparison-window "$POST_FAULT_COMPARISON_WINDOW")" || verdict="error"
        log "Run ${run_name} verdict: ${verdict}"
        if [[ "$verdict" == "metastable" ]]; then
            STOPPED_AT="$run_name"
            log "stop_on_first_metastable: ${run_name} is metastable on the real system; skipping the remaining candidates"
            break
        fi
    fi
done

docker ps -aq | xargs -r docker stop 2>/dev/null | xargs -r docker rm 2>/dev/null || true

ELAPSED=$(( SECONDS - START_SECONDS ))
SUMMARY="Real-system sweep complete in ${ELAPSED}s (${ATTEMPTED} of ${#CONFIG_LINES[@]} candidate(s) attempted${STOPPED_AT:+, stopped early after metastable run $STOPPED_AT})"
log "=== ${SUMMARY} ==="

echo "=== ${SUMMARY} ===" >"$RESULTS_DIR/elapsed_real.txt"

teardown_stack
trap - EXIT

mkdir -p "$PROCESSED_DIR/logs"
cp -r "$SWEEP_LOGS_DIR/." "$PROCESSED_DIR/logs/"

log "=== Classifying real-system runs with analyse_sweep.py ==="
ensure_venv
#Do not mark any states as vulnerable if performing a real system analysis 
python3 "$SCRIPT_DIR/analyse_sweep.py" \
    --input-dir "$PROCESSED_DIR/logs" \
    --output-dir "$PROCESSED_DIR/analysis" \
    --ks-threshold "2" \
    --goodput-threshold "$GOODPUT_THRESHOLD" \
    --pre-fault-baseline-window "$PRE_FAULT_BASELINE_WINDOW" \
    --post-fault-comparison-window "$POST_FAULT_COMPARISON_WINDOW" \
    --queue-size "$QUEUE" --retries "$RETRIES" --timeout "$TIMEOUT" --thread-count "$THREADS"

N_RUNS=$(find "$PROCESSED_DIR/logs" -name "meta.env" | wc -l)
cat > "$PROCESSED_DIR/sweep_params.txt" <<EOF
Real-system sweep run: $TIMESTAMP
═══════════════════════════════════════════
Config file            : $CONFIG_FILE
Candidates file         : $CONFIGS_CSV
Peak throughput          : $PEAK_THROUGHPUT
rho_fault (fixed)         : $RHO_FAULT
Deploy: threads=$THREADS queue=$QUEUE retries=$RETRIES timeout=$TIMEOUT
Warmup/tail (s)             : $WARMUP / $TAIL
Total runs                   : $N_RUNS
Stop on first metastable      : ${STOP_ON_FIRST_METASTABLE,,}
Stopped early after            : ${STOPPED_AT:-no}
KS threshold                  : $KS_THRESHOLD
Goodput threshold               : $GOODPUT_THRESHOLD
Pre-fault baseline window         : ${PRE_FAULT_BASELINE_WINDOW}s
Post-fault comparison window       : ${POST_FAULT_COMPARISON_WINDOW}s
EOF

log "Done. Real-system results: $PROCESSED_DIR/analysis/"
echo ""
echo "✔ Results saved to $PROCESSED_DIR/"
echo "  $(find "$PROCESSED_DIR" -name "*.png" | wc -l) plots | $N_RUNS runs"
cat "$PROCESSED_DIR/sweep_params.txt"

ln -sfn "$PROCESSED_DIR" "$RESULTS_DIR/real_analysis_latest"