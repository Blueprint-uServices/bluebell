#!/usr/bin/env bash
#
# find_max_tput.sh
#
# Usage:
#   ./find_max_tput.sh [PEAK_THROUGHPUT]
#
# If PEAK_THROUGHPUT is given (a positive integer), skip throughput discovery
# and directly run sweep.sh with that peak value.
# Otherwise, run the full discovery process (deploy, exponential + binary search)
# and then call sweep.sh with the found peak.
#
# 1. Builds & deploys the stack (build, docker compose up, env sourcing).
# 2. Runs wlgen_proc in a loop: exponential ramp-up in throughput until a
#    burst with an error *and* high latency is seen. That gives a
#    [last_good_tput, failing_tput) bracket, which is then binary-searched
#    to pin down the exact throughput at which the system starts producing
#    high-latency errors.
# 3. Tears the stack down and invokes sweep.sh, exporting the found peak
#    throughput as PEAK_THROUGHPUT and the wlgen binary path as WGEN_BIN.
#
# Requires: go, docker, docker compose, curl, awk, grep, date (GNU/BSD).

set -uo pipefail

# ---- Throughput test Configuration ----------------------------------------------------
# The wlgen binary is built along with the stack and placed in build/wlgen/...
# but we also accept an environment variable to override.
if [ -z "${WGEN_BIN:-}" ]; then
    WGEN_BIN="./wlgen/wlgen_proc/wlgen_proc/wlgen_proc"   # fallback
fi
DURATION="4s"
OUTFILE_PREFIX="stats"
START_TPUT=50
MAX_TPUT_CAP=1000000
LOG_FILE="find_max_tput.log"
TRACES_OUT="traces_wlgen_proc.json"
PTRACES_OUT="ptraces.json"


# Globals set by run_burst()
LAST_TOTAL=0
LAST_SUCCESS=0
LAST_ERRORS=0
LAST_AVG_LATENCY=0
LAST_RUN_START_EPOCH=0
LAST_RUN_END_EPOCH=0

# deploy_stack globals
SPEC="${SPEC:-metafor}"
OUTPUT_DIR="${OUTPUT_DIR:-build}"
RETRIES="${RETRIES:-1}"
QUEUE="${QUEUE:-100}"
TIMEOUT="${TIMEOUT:-1}"
THREADS="${THREADS:-1}"

# Stats CSV (written by wlgen_proc via --outfile) has columns:
#   Start,Duration,IsError
# Start and Duration are both in nanoseconds.
# Max throughput is declared reached only when a single request row in the
# CSV has IsError=true AND Duration > this threshold (1 second).
TIMEOUT_US=$(($TIMEOUT*1000000)) #1 second
CURRENT_DIR="$(pwd)"


# ── Sweep parameters ──────────────────────────────────────────────────────────
BASE_DIR="$(pwd)"
SPEC="${SPEC:-metafor}"
OUTPUT_DIR="${OUTPUT_DIR:-build}"
FAULT_DURATIONS="${FAULT_DURATIONS:-10 20 30}" #seconds
RETRY_LIST="${RETRY_LIST:-1}"
QUEUE_LIST="${QUEUE_LIST:-100}"
TIMEOUT_LIST="${TIMEOUT_LIST:-1}" #seconds
KS_THRESHOLD=0.1
THREADS="${THREADS:-1}"
BASELINE_PERCENTS="${BASELINE_PERCENTS:-10 20 30 40 50}" #baseline loads (as percentage of max throughput) to sweep against
SPIKE_PERCENTS="${SPIKE_PERCENTS:-150}" #spike loads (as percentage of max throughput) to sweep against
BASELINE_WARMUP="${BASELINE_WARMUP:-60}"
BASELINE_TAIL="${BASELINE_TAIL:-50}"
TOTAL_DURATION=$(( BASELINE_WARMUP + BASELINE_TAIL ))
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
LOGS_DIR="${LOGS_DIR:-results/sweep_logs}"
PROCESSED_DIR="$BASE_DIR/results/processed_sweeps/${TIMESTAMP}"

ANALYSIS_SCRIPT="$BASE_DIR/scripts/analyse_sweep.py"
VENV_PYTHON="$BASE_DIR/.venv/bin/python3"

# Use wlgen binary supplied by find_max_tput.sh if available.
WLGEN="$BASE_DIR/$OUTPUT_DIR/wlgen/wlgen_proc/wlgen_proc/wlgen_proc"

# ─────────────────────────────────────────────────────────────────────────────

log() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') | $*" | tee -a "$LOG_FILE"
}

# ---- Deploy / teardown -----------------------------------------------------

deploy_stack() {
    log "=== Deploying stack ==="
    rm -rf build
    go run main.go -o "$OUTPUT_DIR" \
        -w "$SPEC" \
        --threads "$THREADS" \
        --queue   "$QUEUE" \
        --retries "$RETRIES" \
        --timeout "$TIMEOUT"

    # Update WGEN_BIN to point to the freshly built binary
    WGEN_BIN="$CURRENT_DIR/build/wlgen/wlgen_proc/wlgen_proc/wlgen_proc"
    export WGEN_BIN

    pushd build > /dev/null
    cp .local.env docker/.env
    pushd docker > /dev/null
    docker compose up -d
    sleep 2
    popd > /dev/null

    set -a
    . ./.local.env
    set +a
    popd > /dev/null

    pkill wlgen_proc || true

    log "Stack deployed. JAEGER_UI_BIND_ADDR=${JAEGER_UI_BIND_ADDR:-<unset>}"
}

teardown_stack() {
    log "=== Tearing down stack ==="
    pkill wlgen_proc || true

    if [[ -d "${CURRENT_DIR}/build/docker" ]]; then
        pushd "${CURRENT_DIR}/build/docker" > /dev/null
        docker compose down -v
        popd > /dev/null
    else
        running_containers="$(docker ps -aq)"
        if [[ -n "$running_containers" ]]; then
            docker rm "$(docker stop $running_containers)"
        fi
    fi

    log "Stack torn down."
}

# ---- Stats CSV inspection --------------------------------------------------

check_burst_errors() {
    local csv_file="$1"

    if [[ ! -f "$csv_file" ]]; then
        log "Stats file ${csv_file} not found; treating burst as failed"
        return 0
    fi

    awk -F',' -v thresh="$TIMEOUT_US" '
        NR == 1 { next }
        NF < 3  { next }
        {
            val = $3
            gsub(/^[ \t\r]+|[ \t\r]+$/, "", val)
            dur = $2 + 0
            if (tolower(val) == "true" && dur >= thresh) {
                found = 1
                exit
            }
        }
        END { exit (found ? 0 : 1) }
    ' "$csv_file"
}

# ---- wlgen_proc runner ---------------------------------------------------

run_burst() {
    local tput="$1"
    local outfile="${CURRENT_DIR}/${OUTFILE_PREFIX}_${tput}.csv"

    log "Running burst at tput=${tput} (outfile=${outfile})"

    LAST_RUN_START_EPOCH=$(date +%s)
    local output
    output="$("$WGEN_BIN" --outfile "$outfile" --duration "$DURATION" --tput "$tput" 2>&1)"
    local rc=$?
    LAST_RUN_END_EPOCH=$(date +%s)

    if [[ $rc -ne 0 ]]; then
        log "wlgen_proc exited with non-zero status ($rc) at tput=${tput}"
        log "$output"
        LAST_TOTAL=0
        LAST_SUCCESS=0
        LAST_ERRORS=-1
        LAST_AVG_LATENCY=0
        return 1
    fi

    echo "$output" >> "$LOG_FILE"

    LAST_TOTAL=$(echo "$output"   | grep -i "Total Number of Requests" | awk -F: '{gsub(/ /,"",$2); print $2}')
    LAST_SUCCESS=$(echo "$output" | grep -i "Successful Requests"      | awk -F: '{gsub(/ /,"",$2); print $2}')
    LAST_ERRORS=$(echo "$output"  | grep -i "Error Responses"          | awk -F: '{gsub(/ /,"",$2); print $2}')
    LAST_AVG_LATENCY=$(echo "$output" | grep -i "Average Latency"      | awk -F: '{gsub(/ /,"",$2); print $2}')

    if [[ -z "$LAST_TOTAL" ]]; then
        log "Could not parse wlgen_proc summary output at tput=${tput} (continuing; decision is CSV-based)"
    fi

    log "tput=${tput} total=${LAST_TOTAL} success=${LAST_SUCCESS} errors=${LAST_ERRORS} avg_latency=${LAST_AVG_LATENCY} window=[${LAST_RUN_START_EPOCH},${LAST_RUN_END_EPOCH}]"

    if check_burst_errors "$outfile"; then
        log "tput=${tput}: found a request with IsError=true and Duration > ${TIMEOUT_US}ns in ${outfile}. Treating this as max throughput reached."
        return 1
    fi

    return 0
}

# ---- Phase 1: Exponential search ---------------------------------------

exponential_search() {
    log "=== Phase 1: Exponential search starting at tput=${START_TPUT} ==="

    last_good_tput=0
    current_tput="$START_TPUT"

    while [[ "$current_tput" -le "$MAX_TPUT_CAP" ]]; do
        if run_burst "$current_tput"; then
            last_good_tput="$current_tput"
            current_tput=$(( current_tput * 2 ))
        else
            log "Max throughput condition observed at tput=${current_tput}. Breaking out."
            break
        fi
    done

    if [[ "$last_good_tput" -eq 0 ]]; then
        log "Even the starting throughput (${START_TPUT}) triggered the max throughput condition. Cannot determine a safe baseline."
        exit 1
    fi

    failing_tput="$current_tput"
    log "Exponential phase complete. Last acceptable tput=${last_good_tput}; first failing tput=${failing_tput}"
}

# ---- Phase 2: Binary search -----------------------------------------------

binary_search() {
    log "=== Phase 2: Binary search in (${last_good_tput}, ${failing_tput}) ==="

    local lower="$last_good_tput"
    local upper="$failing_tput"

    while [[ $(( upper - lower )) -gt 1 ]]; do
        local mid=$(( lower + (upper - lower) / 2 ))

        if run_burst "$mid"; then
            log "tput=${mid} acceptable; raising lower bound."
            lower="$mid"
        else
            log "tput=${mid} triggered max throughput condition; lowering upper bound."
            upper="$mid"
        fi
    done

    last_good_tput="$lower"
    failing_tput="$upper"
    log "Binary search complete. Exact max acceptable tput=${last_good_tput} (first failing tput=${failing_tput})"
}

# ---- Phase 3: Peak-throughput run + trace capture --------------------------

run_peak_workload() {
    local tput="$1"
    local outfile="${CURRENT_DIR}/${OUTFILE_PREFIX}_peak_${tput}.csv"

    log "=== Phase 3: Running peak-throughput workload at tput=${tput} for trace capture (outfile=${outfile}) ==="

    "$WGEN_BIN" --outfile "$outfile" --duration "$DURATION" --tput "$tput" 2>&1 | tee -a "$LOG_FILE"

    log "Peak-throughput workload complete."
}

fetch_all_traces() {
    if [[ -z "${JAEGER_UI_BIND_ADDR:-}" ]]; then
        log "JAEGER_UI_BIND_ADDR is not set; skipping trace fetch."
        return 1
    fi

    log "Fetching all Jaeger traces for service unknown_service:wlgen_proc"

    curl -sS -G "${JAEGER_UI_BIND_ADDR}/api/traces" \
        --data-urlencode "service=unknown_service:wlgen_proc" \
        --data-urlencode "lookback=1h" \
        --data-urlencode "limit=0" \
        > "$TRACES_OUT"

    echo "Traces saved to ${TRACES_OUT}"

    go run traces/main.go -f "$TRACES_OUT" -o "$PTRACES_OUT"
}

# ---- Main -----------------------------------------------------------------

main() {
    export BASE_DIR
    export SPEC
    export OUTPUT_DIR
    export FAULT_DURATIONS
    export RETRY_LIST
    export QUEUE_LIST
    export TIMEOUT_LIST
    export KS_THRESHOLD
    export THREADS
    export BASELINE_WARMUP
    export BASELINE_TAIL
    export TOTAL_DURATION 
    export TIMESTAMP
    export LOGS_DIR
    export PROCESSED_DIR
    export ANALYSIS_SCRIPT
    export VENV_PYTHON
    export WLGEN
    export BASELINE_PERCENTS
    export SPIKE_PERCENTS

    # If a peak throughput is supplied manually, skip discovery
    if [[ $# -gt 0 && "$1" =~ ^[0-9]+$ ]]; then
        PEAK_THROUGHPUT="$1"
        log "Using manually specified peak throughput: ${PEAK_THROUGHPUT}"
        export PEAK_THROUGHPUT
        log "Calling sweep.sh"
        bash scripts/sweep.sh
        exit 0
    fi

    # Full discovery
    deploy_stack

    cd "$CURRENT_DIR/build"
    exponential_search
    binary_search

    cd "$CURRENT_DIR"
    # Tear down and redeploy fresh so the only traffic Jaeger sees is the peak run
    teardown_stack
    deploy_stack

    cd "$CURRENT_DIR/build"
    run_peak_workload "$last_good_tput"

    cd "$CURRENT_DIR"
    fetch_all_traces

    # Clean up temporary files from discovery
    rm -f stats_*.csv
    rm -f find_max_tput.log

    log "=== RESULT ==="
    log "Maximum sustainable throughput (no request with error+Duration>${TIMEOUT_US}us): ${last_good_tput}"

    export PEAK_THROUGHPUT="$last_good_tput"

    log "Calling sweep.sh with PEAK_THROUGHPUT=$PEAK_THROUGHPUT and WGEN_BIN=$WGEN_BIN"

    teardown_stack

    cd "$CURRENT_DIR"
    bash scripts/sweep.sh
}

main "$@"