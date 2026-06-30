#!/usr/bin/env bash
#
# find_max_tput.sh
#
# 1. Builds & deploys the stack (build, docker compose up, env sourcing).
# 2. Runs wlgen_proc in a loop: exponential ramp-up in throughput until a
#    burst with dropped/errored requests is seen, then linear step-up from
#    the last fully successful throughput to pin down the max.
# 3. Pulls the Jaeger traces for *only* the time window of the last fully
#    successful wlgen_proc run, and converts them via traces/main.go.
#
# Requires: go, docker, docker compose, curl, awk, grep, date (GNU/BSD).

set -uo pipefail

# ---- Configuration ----------------------------------------------------
WLGEN_BIN="./wlgen/wlgen_proc/wlgen_proc/wlgen_proc"
DURATION="10s"
OUTFILE_PREFIX="stats"
START_TPUT=70
LINEAR_STEP=2
MAX_TPUT_CAP=1000000
LOG_FILE="find_max_tput.log"
TRACES_OUT="traces_wlgen_proc.json"
PTRACES_OUT="ptraces.json"

CURRENT_DIR="$(pwd)"

# Globals set by run_burst()
LAST_TOTAL=0
LAST_SUCCESS=0
LAST_ERRORS=0
LAST_AVG_LATENCY=0
LAST_RUN_START_EPOCH=0   # seconds, set right before launching wlgen_proc
LAST_RUN_END_EPOCH=0     # seconds, set right after wlgen_proc returns

# These track the window of the *last fully successful* run, used later
# for the Jaeger query.
BEST_RUN_START_EPOCH=0
BEST_RUN_END_EPOCH=0
BEST_RUN_TPUT=0

log() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') | $*" | tee -a "$LOG_FILE"
}

# ---- Deploy / setup -----------------------------------------------------

deploy_stack() {
    log "=== Deploying stack ==="
    rm -rf build
    go run main.go -o build -w metafor

    pushd build > /dev/null
    cp .local.env docker/.env
    pushd docker > /dev/null
    # Tear down any existing containers (ignore errors if none running)
    running_containers="$(docker ps -aq)"
    if [[ -n "$running_containers" ]]; then
        docker rm "$(docker stop $running_containers)"
    fi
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

# ---- wlgen_proc runner ---------------------------------------------------

# Runs wlgen_proc at a given throughput for DURATION, records the wall-clock
# window it ran in, and parses success/error counts.
# Returns 0 if Error Responses == 0, 1 otherwise.
run_burst() {
    local tput="$1"
    local outfile="${OUTFILE_PREFIX}_${tput}.csv"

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

    LAST_TOTAL=$(echo "$output"   | grep -i "Total Number of Requests" | awk -F: '{gsub(/ /,"",$2); print $2}')
    LAST_SUCCESS=$(echo "$output" | grep -i "Successful Requests"      | awk -F: '{gsub(/ /,"",$2); print $2}')
    LAST_ERRORS=$(echo "$output"  | grep -i "Error Responses"          | awk -F: '{gsub(/ /,"",$2); print $2}')
    LAST_AVG_LATENCY=$(echo "$output" | grep -i "Average Latency"      | awk -F: '{gsub(/ /,"",$2); print $2}')

    if [[ -z "$LAST_TOTAL" || -z "$LAST_ERRORS" ]]; then
        log "Could not parse wlgen_proc output at tput=${tput}; treating as failure"
        log "$output"
        LAST_ERRORS=${LAST_ERRORS:--1}
        return 1
    fi

    log "tput=${tput} total=${LAST_TOTAL} success=${LAST_SUCCESS} errors=${LAST_ERRORS} avg_latency=${LAST_AVG_LATENCY} window=[${LAST_RUN_START_EPOCH},${LAST_RUN_END_EPOCH}]"

    if [[ "$LAST_ERRORS" -eq 0 ]]; then
        # Record this as the best fully-successful run so far.
        BEST_RUN_START_EPOCH="$LAST_RUN_START_EPOCH"
        BEST_RUN_END_EPOCH="$LAST_RUN_END_EPOCH"
        BEST_RUN_TPUT="$tput"
        return 0
    else
        return 1
    fi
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
            log "First dropped request observed at tput=${current_tput}. Breaking out of exponential phase."
            break
        fi
    done

    if [[ "$last_good_tput" -eq 0 ]]; then
        log "Even the starting throughput (${START_TPUT}) had errors. Cannot determine a safe baseline."
        exit 1
    fi

    failing_tput="$current_tput"
    log "Exponential phase complete. Last fully successful tput=${last_good_tput}; first failing tput=${failing_tput}"
}

# ---- Phase 2: Linear search ----------------------------------------------

linear_search() {
    log "=== Phase 2: Linear search from tput=${last_good_tput} (step=${LINEAR_STEP}) up to failing_tput=${failing_tput} ==="

    current_tput=$(( last_good_tput + LINEAR_STEP ))

    while [[ "$current_tput" -lt "$failing_tput" ]]; do
        if run_burst "$current_tput"; then
            last_good_tput="$current_tput"
            current_tput=$(( current_tput + LINEAR_STEP ))
        else
            log "Dropped request observed at tput=${current_tput} during linear phase. Stopping."
            break
        fi
    done
}

# ---- Jaeger trace fetch, bounded to last successful run's time window ---

fetch_traces_for_best_run() {
    if [[ "$BEST_RUN_TPUT" -eq 0 ]]; then
        log "No fully successful run was recorded; skipping trace fetch."
        return 1
    fi

    if [[ -z "${JAEGER_UI_BIND_ADDR:-}" ]]; then
        log "JAEGER_UI_BIND_ADDR is not set; skipping trace fetch."
        return 1
    fi

    # Jaeger's /api/traces expects start/end as microseconds since epoch.
    # Pad slightly to be safe against clock/collector skew.
    local start_us end_us
    start_us=$(( (BEST_RUN_START_EPOCH - 1) * 1000000 ))
    end_us=$(( (BEST_RUN_END_EPOCH + 1) * 1000000 ))

    log "Fetching Jaeger traces for best run (tput=${BEST_RUN_TPUT}) window: start=${start_us}us end=${end_us}us"

    curl -sS -G "${JAEGER_UI_BIND_ADDR}/api/traces" \
        --data-urlencode "service=unknown_service:wlgen_proc" \
        --data-urlencode "start=${start_us}" \
        --data-urlencode "end=${end_us}" \
        > "$TRACES_OUT"

    echo "Traces saved to ${TRACES_OUT}"

    go run traces/main.go -f "$TRACES_OUT" -o "$PTRACES_OUT"
}

# ---- Main -----------------------------------------------------------------

main() {
    deploy_stack

    cd "$CURRENT_DIR/build"

    exponential_search
    linear_search

    log "=== RESULT ==="
    log "Maximum sustainable throughput (zero errors): ${last_good_tput}"
    log "Best run window: start=${BEST_RUN_START_EPOCH} end=${BEST_RUN_END_EPOCH} tput=${BEST_RUN_TPUT}"

    cd "$CURRENT_DIR"
    fetch_traces_for_best_run

    # Final rebuild step, mirroring the original script's trailing call.
    go run main.go -o build -w metafor

    echo
    echo "Max throughput with zero errors: ${last_good_tput}"
    echo "Details logged to ${LOG_FILE}"
}

main "$@"