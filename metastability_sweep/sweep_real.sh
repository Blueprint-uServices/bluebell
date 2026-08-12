#!/usr/bin/env bash
set -euo pipefail

# ─────────────────────────────────────────────────────────────────────────────
# sweep_real.sh
#
# Stage 3 of the metastability pipeline -- this is bluebell_run.sh's
# "sweep.sh". Its data-collection mechanism (how load is applied, how
# queue-depth data is captured, the meta.env schema, per-run container
# restarts, and the final archiving/reporting) is taken directly from the
# reference sweep.sh this pipeline was built against, adapted to run only
# the specific (rho, fault_duration) candidates selected by stage 2 instead
# of an exhaustive percent-based grid, and to pull every parameter from
# <WIRING_DIR>/sweep.config.json instead of environment-variable defaults.
#
# Deploys the actual (containerized) system once, then replays every
# candidate config against it at the SAME fixed fault size (rho_fault) used
# in the abstract sweep -- both stages read rho_fault from the same config
# file, so it can't drift between them -- converting rho/rho_fault into
# real request rates via the peak throughput discovered in stage 0:
#
#   baseline_rps = rho        * PEAK_THROUGHPUT
#   spike_rps    = RHO_FAULT  * PEAK_THROUGHPUT     (target TOTAL rate during the fault)
#
# Per the reference script, the fault isn't a second, independent load
# stream -- it's additive: baseline traffic keeps running underneath it, so
# only the incremental delta needs to be issued to reach spike_rps total:
#
#   spike_delta = spike_rps - baseline_rps
#
# (skipped, like the reference script, if spike_delta <= 0 -- i.e. if a
# candidate's own baseline rate already meets or exceeds the fixed fault
# target, there's no meaningful "spike" left to layer on).
#
# Per run:
#   - baseline wlgen_proc runs in the background for WARMUP+TAIL seconds
#     at baseline_rps, writing baseline.csv
#   - after WARMUP seconds, a second wlgen_proc runs in the background for
#     fault_duration seconds at spike_delta, writing spike.csv -- baseline
#     and spike run concurrently, so total offered load during the fault
#     window is baseline_rps + spike_delta = spike_rps
#   - after sleeping TAIL more seconds, each configured server's queue-depth
#     log is collected via `docker logs <container> | grep LOG`
#     (lib/collect_queue_logs.sh) -- servers already log this themselves,
#     there's no live sampling to do
#   - the container stack is restarted (not rebuilt) before the next run,
#     so runs don't inherit queue/connection state from the previous one
#
# ALL parameters (deploy config, servers, warmup/tail, rho_fault,
# classification thresholds) come from <WIRING_DIR>/sweep.config.json --
# see lib/load_config.sh.
#
# Usage:
#   sweep_real.sh -s WIRING_DIR -r RESULTS_DIR \
#       --peak-throughput 4200 --configs candidate_configs.csv
# ─────────────────────────────────────────────────────────────────────────────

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
echo "  warmup/tail: ${WARMUP}s / ${TAIL}s"
echo "  peak_throughput: $PEAK_THROUGHPUT"

TIMESTAMP=$(date +%Y%m%d_%H%M%S)
SWEEP_LOGS_DIR="$RESULTS_DIR/sweep_logs"
BUILD_DIR="$RESULTS_DIR/build"
PROCESSED_DIR="$RESULTS_DIR/processed_sweeps/${TIMESTAMP}"
mkdir -p "$SWEEP_LOGS_DIR"

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') | $*"; }

# ── Build once, restart (not rebuild) between runs -- matches the reference
#    sweep.sh's per-run docker compose down/up cycle, so state (queues, open
#    connections) from one run doesn't leak into the next. ──────────────────
build_stack() {
    log "=== Building stack (threads=$THREADS queue=$QUEUE retries=$RETRIES timeout=$TIMEOUT) ==="
    rm -rf "$BUILD_DIR"
    go run -C "$WIRING_DIR" impl/main.go -o "$BUILD_DIR" \
        -w "$SPEC" --threads "$THREADS" --queue "$QUEUE" \
        --retries "$RETRIES" --timeout "$TIMEOUT" || { log "ERROR: go run failed"; exit 1; }

    WGEN_BIN="$BUILD_DIR/wlgen/wlgen_proc/wlgen_proc/wlgen_proc"
    if [[ ! -x "$WGEN_BIN" ]]; then
        log "ERROR: wlgen binary not found at $WGEN_BIN after build"
        exit 1
    fi
    cp "$BUILD_DIR/.local.env" "$BUILD_DIR/docker/.env"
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

# ── Read candidate configs (rho,fault_duration) ──────────────────────────────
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
    log "=== Run ${run_name}: baseline_rps=${baseline_rps} spike_rps=${spike_rps} spike_delta=${spike_delta}" \
        "warmup=${WARMUP}s fault_duration=${fault_duration}s tail=${TAIL}s ==="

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
EOF

    log "Run ${run_name} complete -> ${run_dir}"
done

docker ps -aq | xargs -r docker stop 2>/dev/null | xargs -r docker rm 2>/dev/null || true

ELAPSED=$(( SECONDS - START_SECONDS ))
log "=== Real-system sweep complete in ${ELAPSED}s (${#CONFIG_LINES[@]} candidate(s) attempted) ==="

teardown_stack
trap - EXIT

# ── Archive this sweep's logs, matching the reference script's convention ────
mkdir -p "$PROCESSED_DIR/logs"
cp -r "$SWEEP_LOGS_DIR/." "$PROCESSED_DIR/logs/"

# ── Analysis ──────────────────────────────────────────────────────────────────
log "=== Classifying real-system runs with analyse_sweep.py ==="
ensure_venv "$WIRING_DIR"
"$VENV_PYTHON" "$SCRIPT_DIR/analyse_sweep.py" \
    --input-dir "$PROCESSED_DIR/logs" \
    --output-dir "$PROCESSED_DIR/analysis" \
    --ks-threshold "$KS_THRESHOLD" \
    --goodput-threshold "$GOODPUT_THRESHOLD" \
    --n-windows "$N_WINDOWS" \
    --settling-window "$SETTLING_WINDOW" \
    --classification-window "$CLASSIFICATION_WINDOW" \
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
KS threshold                  : $KS_THRESHOLD
Goodput threshold               : $GOODPUT_THRESHOLD
EOF

log "Done. Real-system results: $PROCESSED_DIR/analysis/"
echo ""
echo "✔ Results saved to $PROCESSED_DIR/"
echo "  $(find "$PROCESSED_DIR" -name "*.png" | wc -l) plots | $N_RUNS runs"
cat "$PROCESSED_DIR/sweep_params.txt"

# Also symlink the most recent processed sweep to a stable path so
# compare_results.py (stage 4) doesn't need to know the timestamp.
ln -sfn "$PROCESSED_DIR" "$RESULTS_DIR/real_analysis_latest"
