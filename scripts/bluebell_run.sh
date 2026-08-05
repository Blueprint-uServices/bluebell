#!/usr/bin/env bash
#
# bluebell_run.sh
#
# Usage:
#   ./bluebell_run.sh [-s source_dir] [-r results_dir] [PEAK_THROUGHPUT]
#
# -s source_dir : path to the directory that contains main.go, go.mod, specs/, traces/ ...
#                 Defaults to the directory of this script if not given.
# -r results_dir: where to store all output files (stats CSVs, logs, traces, sweep results).
#                 Defaults to ./results relative to this script.
#
# If PEAK_THROUGHPUT is given (a positive integer), skip throughput discovery
# and directly run sweep.sh with that peak value.
# Otherwise, run the full discovery process (deploy, exponential + binary search)
# and then call sweep.sh with the found peak.
#
# Requires: go, docker, docker compose, curl, awk, grep, date (GNU/BSD).

set -uo pipefail

# ---- Locate this script ----------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BLUEBELL_ROOT="$SCRIPT_DIR"          # where this script + scripts/ live

# ---- Source directory (Go project) -----------------------------------------
SOURCE_DIR="${SOURCE_DIR:-$BLUEBELL_ROOT}"          # env or default

# ---- Results directory ----------------------------------------------------
RESULTS_DIR="$BLUEBELL_ROOT/results"                # default

# ---- Parse options ---------------------------------------------------------
while getopts "s:r:" opt; do
  case $opt in
    s) SOURCE_DIR="$OPTARG" ;;
    r) RESULTS_DIR="$OPTARG" ;;
    *) echo "Usage: $0 [-s source_dir] [-r results_dir] [PEAK_THROUGHPUT]" >&2; exit 1 ;;
  esac
done
shift $((OPTIND-1))

# Remaining argument (if any) is the peak throughput
PEAK_THROUGHPUT_ARG="${1:-}"

# ---- Validation ------------------------------------------------------------
if [ ! -d "$SOURCE_DIR" ]; then
    echo "ERROR: Source directory does not exist: $SOURCE_DIR" >&2
    exit 1
fi
if [ ! -f "$SOURCE_DIR/main.go" ]; then
    echo "ERROR: main.go not found in source directory: $SOURCE_DIR" >&2
    echo "Please specify the correct Go project path with -s, e.g.:" >&2
    echo "  $0 -s /path/to/bluebell-source" >&2
    exit 1
fi

# Ensure the results directory (and throughput subdirectory) exist
mkdir -p "$RESULTS_DIR/throughput" "$RESULTS_DIR/sweep_logs" "$RESULTS_DIR/processed_sweeps"

export SOURCE_DIR RESULTS_DIR BLUEBELL_ROOT

# ---- Throughput test Configuration ------------------------------------------
if [ -z "${WGEN_BIN:-}" ]; then
    WGEN_BIN="$SOURCE_DIR/wlgen/wlgen_proc/wlgen_proc/wlgen_proc"
fi
DURATION="4s"
OUTFILE_PREFIX="stats"               # used for CSV filenames
START_TPUT=50
MAX_TPUT_CAP=1000000
LOG_FILE="$RESULTS_DIR/throughput/find_max_tput.log"
TRACES_OUT="$RESULTS_DIR/throughput/traces_wlgen_proc.json"
PTRACES_OUT="$RESULTS_DIR/throughput/ptraces.json"

# deploy_stack globals
SPEC="${SPEC:-metafor}"
OUTPUT_DIR="${OUTPUT_DIR:-build}"
RETRIES="${RETRIES:-1}"
QUEUE="${QUEUE:-100}"
TIMEOUT="${TIMEOUT:-1}"
THREADS="${THREADS:-1}"

TIMEOUT_US=$(($TIMEOUT*1000000))

# ── Sweep parameters (exported) ──────────────────────────────────────
export BASE_DIR="$BLUEBELL_ROOT"
export SPEC OUTPUT_DIR QUEUE RETRIES TIMEOUT THREADS KS_THRESHOLD
FAULT_DURATIONS="${FAULT_DURATIONS:-10 20 30}"
RETRY_LIST="${RETRY_LIST:-1}"
QUEUE_LIST="${QUEUE_LIST:-100}"
TIMEOUT_LIST="${TIMEOUT_LIST:-1}"
KS_THRESHOLD=0.1
BASELINE_PERCENTS="${BASELINE_PERCENTS:-10 20 30 40 50}"
SPIKE_PERCENTS="${SPIKE_PERCENTS:-150}"
BASELINE_WARMUP="${BASELINE_WARMUP:-60}"
BASELINE_TAIL="${BASELINE_TAIL:-60}"
TOTAL_DURATION=$(( BASELINE_WARMUP + BASELINE_TAIL ))
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
LOGS_DIR="$RESULTS_DIR/sweep_logs"
PROCESSED_DIR="$RESULTS_DIR/processed_sweeps/${TIMESTAMP}"

ANALYSIS_SCRIPT="$BLUEBELL_ROOT/scripts/analyse_sweep.py"
VENV_PYTHON="$BLUEBELL_ROOT/.venv/bin/python3"
WLGEN="$SOURCE_DIR/$OUTPUT_DIR/wlgen/wlgen_proc/wlgen_proc/wlgen_proc"

log() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') | $*" | tee -a "$LOG_FILE"
}

# ---- Deploy / teardown -----------------------------------------------------
deploy_stack() {
    log "=== Deploying stack ==="
    rm -rf "$SOURCE_DIR/build"

    (
        cd "$SOURCE_DIR" || exit 1
        go run main.go -o "$OUTPUT_DIR" \
            -w "$SPEC" \
            --threads "$THREADS" \
            --queue   "$QUEUE" \
            --retries "$RETRIES" \
            --timeout "$TIMEOUT"
    ) || {
        log "ERROR: go run failed. Check the source directory: $SOURCE_DIR"
        exit 1
    }

    if [ ! -d "$SOURCE_DIR/$OUTPUT_DIR" ]; then
        log "ERROR: Build output directory $SOURCE_DIR/$OUTPUT_DIR missing"
        exit 1
    fi

    WGEN_BIN="$SOURCE_DIR/$OUTPUT_DIR/wlgen/wlgen_proc/wlgen_proc/wlgen_proc"
    if [ ! -x "$WGEN_BIN" ]; then
        log "ERROR: wlgen binary not found at $WGEN_BIN after build"
        exit 1
    fi
    export WGEN_BIN

    pushd "$SOURCE_DIR/$OUTPUT_DIR" > /dev/null || exit 1
    cp .local.env docker/.env
    pushd docker > /dev/null || exit 1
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

    if [[ -d "${SOURCE_DIR}/build/docker" ]]; then
        pushd "${SOURCE_DIR}/build/docker" > /dev/null || exit 1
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
    [[ ! -f "$csv_file" ]] && return 0
    awk -F',' -v thresh="$TIMEOUT_US" '
        NR == 1 { next }
        NF < 3  { next }
        {
            val = $3; gsub(/^[ \t\r]+|[ \t\r]+$/, "", val)
            dur = $2 + 0
            if (tolower(val) == "true" && dur >= thresh) { found = 1; exit }
        }
        END { exit (found ? 0 : 1) }
    ' "$csv_file"
}

# ---- wlgen_proc runner ---------------------------------------------------
run_burst() {
    local tput="$1"
    local outfile="$RESULTS_DIR/throughput/${OUTFILE_PREFIX}_${tput}.csv"
    log "Running burst at tput=${tput} (outfile=${outfile})"
    LAST_RUN_START_EPOCH=$(date +%s)
    local output
    output="$("$WGEN_BIN" --outfile "$outfile" --duration "$DURATION" --tput "$tput" 2>&1)"
    local rc=$?
    LAST_RUN_END_EPOCH=$(date +%s)

    if [[ $rc -ne 0 ]]; then
        log "wlgen_proc exited with non-zero status ($rc) at tput=${tput}"
        log "$output"
        LAST_TOTAL=0; LAST_SUCCESS=0; LAST_ERRORS=-1; LAST_AVG_LATENCY=0
        return 1
    fi

    echo "$output" >> "$LOG_FILE"
    LAST_TOTAL=$(echo "$output"   | grep -i "Total Number of Requests" | awk -F: '{gsub(/ /,"",$2); print $2}')
    LAST_SUCCESS=$(echo "$output" | grep -i "Successful Requests"      | awk -F: '{gsub(/ /,"",$2); print $2}')
    LAST_ERRORS=$(echo "$output"  | grep -i "Error Responses"          | awk -F: '{gsub(/ /,"",$2); print $2}')
    LAST_AVG_LATENCY=$(echo "$output" | grep -i "Average Latency"      | awk -F: '{gsub(/ /,"",$2); print $2}')

    log "tput=${tput} total=${LAST_TOTAL} success=${LAST_SUCCESS} errors=${LAST_ERRORS} avg_latency=${LAST_AVG_LATENCY}"
    if check_burst_errors "$outfile"; then
        log "Max throughput condition detected at tput=${tput}"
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
    local outfile="$RESULTS_DIR/throughput/${OUTFILE_PREFIX}_peak_${tput}.csv"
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

    # Run trace processing from the source directory
    (
        cd "$SOURCE_DIR" || exit 1
        go run traces/main.go -f "$TRACES_OUT" -o "$PTRACES_OUT"
    )
}

# ---- Main -----------------------------------------------------------------
main() {
    cd "$BLUEBELL_ROOT"

    if [[ -n "$PEAK_THROUGHPUT_ARG" && "$PEAK_THROUGHPUT_ARG" =~ ^[0-9]+$ ]]; then
        PEAK_THROUGHPUT="$PEAK_THROUGHPUT_ARG"
        log "Using manually specified peak throughput: ${PEAK_THROUGHPUT}"
        export PEAK_THROUGHPUT
        log "Calling sweep.sh"
        bash ./sweep.sh -s "$SOURCE_DIR" -r "$RESULTS_DIR"
        exit 0
    fi

    # Full discovery
    deploy_stack
    cd "$SOURCE_DIR/build"
    exponential_search
    binary_search
    cd "$BLUEBELL_ROOT"
    teardown_stack
    deploy_stack
    cd "$SOURCE_DIR/build"
    run_peak_workload "$last_good_tput"
    cd "$BLUEBELL_ROOT"
    fetch_all_traces

    # Clean up temporary CSV files from discovery (keep log file for reference)
    rm -f "$RESULTS_DIR/throughput/stats_"*.csv
    # Keep find_max_tput.log for debugging

    export PEAK_THROUGHPUT="$last_good_tput"
    log "Peak throughput = $PEAK_THROUGHPUT"
    teardown_stack
    cd "$BLUEBELL_ROOT"
    bash ./sweep.sh -s "$SOURCE_DIR" -r "$RESULTS_DIR"
}

main "$@"