#!/usr/bin/env bash
set -uo pipefail

# ─────────────────────────────────────────────────────────────────────────────
# discover_peak.sh
#
# Stage 0 of the metastability pipeline. This is bluebell_run.sh's
# exponential-search + binary-search discovery phase, factored out on its
# own and made config-driven, so sweep_real.sh doesn't have to duplicate it
# and PEAK_THROUGHPUT can flow straight into stage 3 via run_pipeline.sh.
#
# All deploy parameters (threads/queue/retries/timeout/spec) and the search
# parameters (start_tput/max_tput_cap/probe_duration) come from
# <WIRING_DIR>/sweep.config.json -- see lib/load_config.sh.
#
# Usage:
#   discover_peak.sh -s WIRING_DIR -r RESULTS_DIR
#
# Prints the discovered peak throughput to stdout (last line only, an
# integer) and writes it to $RESULTS_DIR/peak_throughput.txt.
# ─────────────────────────────────────────────────────────────────────────────

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/load_config.sh
source "$SCRIPT_DIR/lib/load_config.sh"

WIRING_DIR=""
RESULTS_DIR=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        -s) WIRING_DIR="$2"; shift 2 ;;
        -r) RESULTS_DIR="$2"; shift 2 ;;
        -h|--help) echo "Usage: $0 -s WIRING_DIR -r RESULTS_DIR" >&2; exit 1 ;;
        *) echo "Unknown argument: $1" >&2; exit 1 ;;
    esac
done
[[ -z "$WIRING_DIR" || -z "$RESULTS_DIR" ]] && { echo "ERROR: -s WIRING_DIR and -r RESULTS_DIR are required" >&2; exit 1; }
if [[ ! -f "$WIRING_DIR/impl/main.go" ]]; then
    echo "ERROR: main.go not found at $WIRING_DIR/impl/main.go" >&2
    exit 1
fi

load_pipeline_config "$WIRING_DIR"

BUILD_DIR="$RESULTS_DIR/build"
LOG_DIR="$RESULTS_DIR/throughput"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/find_max_tput.log"
OUTFILE_PREFIX="stats"
TIMEOUT_US=$(( TIMEOUT * 1000000 ))

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') | $*" | tee -a "$LOG_FILE" >&2; }

deploy_stack() {
    log "=== Deploying stack (threads=$THREADS queue=$QUEUE retries=$RETRIES timeout=$TIMEOUT) ==="
    rm -rf "$BUILD_DIR"
    go run -C "$WIRING_DIR" impl/main.go -o "$BUILD_DIR" \
        -w "$SPEC" --threads "$THREADS" --queue "$QUEUE" \
        --retries "$RETRIES" --timeout "$TIMEOUT" \
        || { log "ERROR: go run failed"; exit 1; }

    WGEN_BIN="$BUILD_DIR/wlgen/wlgen_proc/wlgen_proc/wlgen_proc"
    [[ -x "$WGEN_BIN" ]] || { log "ERROR: wlgen binary not found at $WGEN_BIN"; exit 1; }

    pushd "$BUILD_DIR" > /dev/null || exit
    cp .local.env docker/.env
    pushd docker > /dev/null || exit
    docker compose up -d
    sleep 2
    popd > /dev/null || exit
    set -a; . ./.local.env; set +a
    popd > /dev/null || exit

    pkill wlgen_proc || true
    log "Stack deployed."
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
    if check_burst_errors "$outfile"; then
        log "Max throughput condition detected at tput=${tput}"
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

deploy_stack
exponential_search
binary_search
teardown_stack
trap - EXIT

rm -f "$LOG_DIR/${OUTFILE_PREFIX}_"*.csv

echo "$last_good_tput" > "$RESULTS_DIR/peak_throughput.txt"
log "Peak throughput = ${last_good_tput} (written to $RESULTS_DIR/peak_throughput.txt)"
echo "$last_good_tput"
