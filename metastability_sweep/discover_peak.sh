#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/load_config.sh
source "$SCRIPT_DIR/lib/load_config.sh"

WIRING_DIR=""
RESULTS_DIR=""
REPO_ROOT_OVERRIDE=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        -s) WIRING_DIR="$2"; shift 2 ;;
        -r) RESULTS_DIR="$2"; shift 2 ;;
        --repo-root) REPO_ROOT_OVERRIDE="$2"; shift 2 ;;
        -h|--help) echo "Usage: $0 -s WIRING_DIR -r RESULTS_DIR [--repo-root PATH]" >&2; exit 1 ;;
        *) echo "Unknown argument: $1" >&2; exit 1 ;;
    esac
done
[[ -z "$WIRING_DIR" || -z "$RESULTS_DIR" ]] && { echo "ERROR: -s WIRING_DIR and -r RESULTS_DIR are required" >&2; exit 1; }
if [[ ! -f "$WIRING_DIR/impl/main.go" ]]; then
    echo "ERROR: main.go not found at $WIRING_DIR/impl/main.go" >&2
    exit 1
fi
if [[ ! -f "$WIRING_DIR/abstract/main.go" ]]; then
    echo "ERROR: main.go not found at $WIRING_DIR/abstract/main.go" >&2
    exit 1
fi

load_pipeline_config "$WIRING_DIR"

if [[ -n "$REPO_ROOT_OVERRIDE" ]]; then
    REPO_ROOT="$REPO_ROOT_OVERRIDE"
else
    REPO_ROOT="$(git -C "$WIRING_DIR" rev-parse --show-toplevel 2>/dev/null || true)"
fi

BUILD_DIR="$RESULTS_DIR/build"
LOG_DIR="$RESULTS_DIR/throughput"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/find_max_tput.log"
OUTFILE_PREFIX="stats"
TRACES_OUT="$LOG_DIR/traces_wlgen_proc.json"
PTRACES_OUT="$LOG_DIR/ptraces.json"
WIRING_TRACE_FILE="$WIRING_DIR/abstract/ptraces.json"
TIMEOUT_US=$(( TIMEOUT * 1000000 ))

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') | $*" | tee -a "$LOG_FILE" >&2; }

deploy_stack() {
    log "=== Deploying stack (threads=$THREADS queue=$QUEUE retries=$RETRIES timeout=$TIMEOUT) ==="
    rm -rf "$BUILD_DIR"
    go run -C "$WIRING_DIR/impl" main.go -o "$BUILD_DIR" \
        -w "$SPEC" --threads "$THREADS" --queue "$QUEUE" \
        --retries "$RETRIES" --timeout "$TIMEOUT" \
        || { log "ERROR: go run failed"; exit 1; }

    WGEN_BIN="$BUILD_DIR/wlgen/wlgen_proc/wlgen_proc/wlgen_proc"
    [[ -x "$WGEN_BIN" ]] || { log "ERROR: wlgen binary not found at $WGEN_BIN"; exit 1; }

    pushd "$BUILD_DIR" > /dev/null || exit
    cp .local.env docker/.env
    pushd docker > /dev/null || exit
    docker compose up -d --build
    sleep 2
    popd > /dev/null || exit
    set -a; . ./.local.env; set +a
    popd > /dev/null || exit

    pkill wlgen_proc || true
    log "Stack deployed. JAEGER_UI_BIND_ADDR=${JAEGER_UI_BIND_ADDR:-<unset>}"
}

teardown_stack() {
    log "=== Tearing down stack ==="
    pkill wlgen_proc || true
    if [[ -d "$BUILD_DIR/docker" ]]; then
        pushd "$BUILD_DIR/docker" > /dev/null || exit
        docker compose down -v
        popd > /dev/null || exit
    fi
}
trap teardown_stack EXIT

check_burst_errors() {
    local csv_file="$1"
    local tput="$2"
    [[ ! -f "$csv_file" ]] && return 0
    local duration_secs="${PROBE_DURATION%s}"
    awk -F',' \
        -v tput="$tput" \
        -v duration="$duration_secs" \
        -v goodput_thresh="${DISCOVERY_THRESHOLD:-=0.98}" '
        NR == 1 { next }
        NF < 3  { next }
        {
            total++
            val = $3; gsub(/^[ \t\r]+|[ \t\r]+$/, "", val)
            if (tolower(val) == "false") completed++
        }
        END {
            expected = tput * duration
            if (expected <= 0) { exit 1 }
            goodput_ratio = completed / expected
            exit (goodput_ratio < goodput_thresh ? 0 : 1)
        }
    ' "$csv_file"
}

run_burst() {
    local tput="$1"
    local outfile="$LOG_DIR/${OUTFILE_PREFIX}_${tput}.csv"
    log "Running burst at tput=${tput}"
    local output
    output="$("$WGEN_BIN" --outfile "$outfile" --duration "$PROBE_DURATION" --tput "$tput" 2>&1)"
    local rc=$?
    if [[ $rc -ne 0 ]]; then
        log "wlgen_proc exited with non-zero status ($rc) at tput=${tput}"
        return 1
    fi
    echo "$output" >> "$LOG_FILE"
    if check_burst_errors "$outfile" "$tput"; then
        log "Max throughput condition detected at tput=${tput} (goodput below ${DISCOVERY_THRESHOLD:-0.98})"
        return 1
    fi
    return 0
}

exponential_search() {
    log "=== Phase 1: Exponential search starting at tput=${START_TPUT} ==="
    last_good_tput=0
    current_tput="$START_TPUT"
    while [[ "$current_tput" -le "$MAX_TPUT_CAP" ]]; do
        if run_burst "$current_tput"; then
            last_good_tput="$current_tput"
            current_tput=$(( current_tput * 2 ))
        else
            break
        fi
    done
    if [[ "$last_good_tput" -eq 0 ]]; then
        log "Even the starting throughput (${START_TPUT}) triggered the max throughput condition."
        exit 1
    fi
    failing_tput=$(( current_tput * 2 ))
    log "Exponential phase complete. last_good=${last_good_tput} failing=${failing_tput}"
}

binary_search() {
    log "=== Phase 2: Binary search in (${last_good_tput}, ${failing_tput}) ==="
    local lower="$last_good_tput" upper="$failing_tput"
    while [[ $(( upper - lower )) -gt 1 ]]; do
        local mid=$(( lower + (upper - lower) / 2 ))
        if run_burst "$mid"; then lower="$mid"; else upper="$mid"; fi
    done
    last_good_tput="$lower"
    log "Binary search complete. Exact max acceptable tput=${last_good_tput}"
}

run_peak_workload() {
    local tput="$1"
    local outfile="$LOG_DIR/${OUTFILE_PREFIX}_peak_${tput}.csv"
    log "=== Phase 3: Running peak-throughput workload at tput=${tput} for trace capture ==="
    "$WGEN_BIN" --outfile "$outfile" --duration "$PROBE_DURATION" --tput "$tput" >> "$LOG_FILE" 2>&1
    log "Peak-throughput workload complete."
}

fetch_all_traces() {
    if [[ -z "${JAEGER_UI_BIND_ADDR:-}" ]]; then
        log "JAEGER_UI_BIND_ADDR is not set; skipping trace fetch."
        return 1
    fi
    if [[ -z "$REPO_ROOT" ]]; then
        log "Could not determine the git repo root for $WIRING_DIR" \
            "(pass --repo-root explicitly); skipping trace fetch/processing."
        return 1
    fi
    if [[ ! -d "$REPO_ROOT/cmd/process_traces" ]]; then
        log "No cmd/process_traces under $REPO_ROOT; skipping trace fetch/processing." \
            "You'll need to place a processed trace file at $WIRING_TRACE_FILE manually."
        return 1
    fi

    log "Fetching all Jaeger traces for service unknown_service:wlgen_proc"
    curl -sS -G "${JAEGER_UI_BIND_ADDR}/api/traces" \
        --data-urlencode "service=unknown_service:wlgen_proc" \
        --data-urlencode "lookback=1h" \
        --data-urlencode "limit=0" \
        > "$TRACES_OUT"
    log "Traces saved to ${TRACES_OUT}"

    go run -C "$REPO_ROOT/cmd/process_traces" process_traces.go -f "$TRACES_OUT" -o "$PTRACES_OUT" \
        || { log "WARNING: trace processing failed; ptraces.json was not produced."; return 1; }
    log "Processed traces saved to ${PTRACES_OUT}"

    cp "$PTRACES_OUT" "$WIRING_TRACE_FILE"
    log "Trace file placed at ${WIRING_TRACE_FILE}"
}

deploy_stack
exponential_search
binary_search
teardown_stack

deploy_stack
run_peak_workload "$last_good_tput"
fetch_all_traces || log "Continuing without a freshly-captured trace file."
teardown_stack
trap - EXIT

rm -f "$LOG_DIR/${OUTFILE_PREFIX}_"*.csv

echo "$last_good_tput" > "$RESULTS_DIR/peak_throughput.txt"
log "Peak throughput = ${last_good_tput} (written to $RESULTS_DIR/peak_throughput.txt)"
if [[ -f "$WIRING_TRACE_FILE" ]]; then
    log "Trace file: $WIRING_TRACE_FILE"
fi
echo "$last_good_tput"
