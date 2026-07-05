#!/usr/bin/env bash
#
# find_max_tput.sh
#
# 1. Builds & deploys the stack (build, docker compose up, env sourcing).
# 2. Runs wlgen_proc in a loop: exponential ramp-up in throughput until a
#    burst with an error *and* high latency is seen. That gives a
#    [last_good_tput, failing_tput) bracket, which is then binary-searched
#    to pin down the exact throughput at which the system starts producing
#    high-latency errors.
# 3. Tears the stack down, redeploys it fresh, and runs a single workload
#    at that peak throughput. Since the stack is freshly deployed, every
#    trace Jaeger has belongs to this one run, so no run-window bookkeeping
#    is needed -- traces are simply captured for the run's own duration and
#    converted via traces/main.go.
#
# Requires: go, docker, docker compose, curl, awk, grep, date (GNU/BSD).

set -uo pipefail

# ---- Configuration ----------------------------------------------------
WLGEN_BIN="./wlgen/wlgen_proc/wlgen_proc/wlgen_proc"
DURATION="10s"
OUTFILE_PREFIX="stats"
START_TPUT=50
MAX_TPUT_CAP=1000000
LOG_FILE="find_max_tput.log"
TRACES_OUT="traces_wlgen_proc.json"
PTRACES_OUT="ptraces.json"

# Stats CSV (written by wlgen_proc via --outfile) has columns:
#   Start,Duration,IsError
# Start and Duration are both in nanoseconds.
# Max throughput is declared reached only when a single request row in the
# CSV has IsError=true AND Duration > this threshold (1 second). Average
# latency and overall error counts are ignored for this decision.
TIMEOUT_NS=1000000000
RETRY_COUNT=3
CURRENT_DIR="$(pwd)"

# Globals set by run_burst()
LAST_TOTAL=0
LAST_SUCCESS=0
LAST_ERRORS=0
LAST_AVG_LATENCY=0
LAST_RUN_START_EPOCH=0   # seconds, set right before launching wlgen_proc
LAST_RUN_END_EPOCH=0     # seconds, set right after wlgen_proc returns

log() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') | $*" | tee -a "$LOG_FILE"
}

# ---- Deploy / teardown -----------------------------------------------------

deploy_stack() {
    log "=== Deploying stack ==="
    rm -rf build
    go run main.go -o build -w metafor

    pushd build > /dev/null
    cp .local.env docker/.env
    pushd docker > /dev/null
    docker compose up -d
    sleep 2
    popd > /dev/null   # back to build/

    set -a
    . ./.local.env
    set +a
    popd > /dev/null   # back to original dir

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
        # Fallback: no docker-compose.yml on disk (e.g. build/ was removed).
        # Stop/remove any containers still running from a previous deploy.
        running_containers="$(docker ps -aq)"
        if [[ -n "$running_containers" ]]; then
            docker rm "$(docker stop $running_containers)"
        fi
    fi

    log "Stack torn down."
}

# ---- Stats CSV inspection --------------------------------------------------

# Reads a stats CSV (Start,Duration,IsError; Duration in ns) and checks
# whether any single row has IsError=true AND Duration > TIMEOUT_NS.
#
# Returns 0 (true) if such a row is found -> burst counts as a failure.
# Returns 1 (false) if no such row is found -> burst counts as success,
# regardless of how many (fast) errors or how high the average latency is.
check_burst_errors() {
    local csv_file="$1"

    if [[ ! -f "$csv_file" ]]; then
        log "Stats file ${csv_file} not found; treating burst as failed"
        return 0
    fi

    awk -F',' -v thresh="$TIMEOUT_NS" '
        NR == 1 { next }              # skip header row
        NF < 3  { next }              # skip malformed/blank lines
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

# Runs wlgen_proc at a given throughput for DURATION, records the wall-clock
# window it ran in, parses summary counts for logging, and then inspects
# the per-request stats CSV to decide success/failure.
#
# Returns 0 (success / keep ramping) unless the CSV contains at least one
# request row with IsError=true AND Duration > TIMEOUT_NS,
# in which case it returns 1, signalling max throughput has been reached.
run_burst() {
    local tput="$1"
    local outfile="${CURRENT_DIR}/${OUTFILE_PREFIX}_${tput}.csv"

    log "Running burst at tput=${tput} (outfile=${outfile})"

    LAST_RUN_START_EPOCH=$(date +%s)
    local output
    output="$("$WLGEN_BIN" --outfile "$outfile" --duration "$DURATION" --tput "$tput" 2>&1)"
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

    # Parsed purely for logging/context; the pass/fail decision below is
    # based solely on individual rows in the stats CSV.
    LAST_TOTAL=$(echo "$output"   | grep -i "Total Number of Requests" | awk -F: '{gsub(/ /,"",$2); print $2}')
    LAST_SUCCESS=$(echo "$output" | grep -i "Successful Requests"      | awk -F: '{gsub(/ /,"",$2); print $2}')
    LAST_ERRORS=$(echo "$output"  | grep -i "Error Responses"          | awk -F: '{gsub(/ /,"",$2); print $2}')
    LAST_AVG_LATENCY=$(echo "$output" | grep -i "Average Latency"      | awk -F: '{gsub(/ /,"",$2); print $2}')

    if [[ -z "$LAST_TOTAL" ]]; then
        log "Could not parse wlgen_proc summary output at tput=${tput} (continuing; decision is CSV-based)"
    fi

    log "tput=${tput} total=${LAST_TOTAL} success=${LAST_SUCCESS} errors=${LAST_ERRORS} avg_latency=${LAST_AVG_LATENCY} window=[${LAST_RUN_START_EPOCH},${LAST_RUN_END_EPOCH}]"

    if check_burst_errors "$outfile"; then
        log "tput=${tput}: found a request with IsError=true and Duration > ${TIMEOUT_NS}ns in ${outfile}. Treating this as max throughput reached."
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
            log "Max throughput condition (request with error and Duration > ${TIMEOUT_NS}ns) observed at tput=${current_tput}. Breaking out of exponential phase."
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

# Binary-searches the integer range (last_good_tput, failing_tput) to find
# the exact throughput at which the system starts producing errors with
# high latency. last_good_tput is a known-good lower bound, failing_tput is
# a known-bad upper bound (both established by exponential_search). Narrows
# the bracket until they're adjacent integers, at which point last_good_tput
# is the precise answer.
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
#the only run whose traces we care about, and it happens right after a
# fresh redeploy, so every trace Jaeger has belongs to it.
run_peak_workload() {
    local tput="$1"
    local outfile="${CURRENT_DIR}/${OUTFILE_PREFIX}_peak_${tput}.csv"

    log "=== Phase 3: Running peak-throughput workload at tput=${tput} for trace capture (outfile=${outfile}) ==="

    "$WLGEN_BIN" --outfile "$outfile" --duration "$DURATION" --tput "$tput" 2>&1 | tee -a "$LOG_FILE"

    log "Peak-throughput workload complete."
}

# Fetches every trace Jaeger has recorded, since the stack was just
# redeployed and the peak-throughput run is the only traffic it has seen.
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
    deploy_stack

    cd "$CURRENT_DIR/build"
    exponential_search
    binary_search
    cd "$CURRENT_DIR"

    log "=== RESULT ==="
    log "Maximum sustainable throughput (no request with error+Duration>${TIMEOUT_NS}ns): ${last_good_tput}"

    # Tear down and redeploy fresh so the only traffic Jaeger sees is the
    # peak-throughput run below.
    teardown_stack
    deploy_stack

    cd "$CURRENT_DIR/build"
    run_peak_workload "$last_good_tput"
   
    cd "$CURRENT_DIR"
    fetch_all_traces

    echo
    echo "Max throughput (no request with error+Duration>${TIMEOUT_NS}ns): ${last_good_tput}"
    echo "Details logged to ${LOG_FILE}"
    
}

main "$@"