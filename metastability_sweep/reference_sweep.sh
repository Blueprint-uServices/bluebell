#!/bin/bash
# sweep.sh – runs the parameter sweep
# Usage: sweep.sh [-s source_dir] [-r results_dir]
#
# -s : path to the Go source tree (main.go, go.mod, etc.)
# -r : where to write all output (default: $BLUEBELL_ROOT/results)
#
# This script is normally called by bluebell_run.sh, but can be used stand‑alone.
set -euo pipefail

# ── Resolve locations ─────────────────────────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BLUEBELL_ROOT="${BLUEBELL_ROOT:-$(cd "$SCRIPT_DIR/.." && pwd)}"

# Defaults
SOURCE_DIR="$BLUEBELL_ROOT"
RESULTS_DIR="$BLUEBELL_ROOT/results"

# Parse arguments
while getopts "s:r:" opt; do
  case $opt in
    s) SOURCE_DIR="$OPTARG" ;;
    r) RESULTS_DIR="$OPTARG" ;;
    *) echo "Usage: $0 [-s source_dir] [-r results_dir]" >&2; exit 1 ;;
  esac
done
shift $((OPTIND-1))

# Validate source
if [ ! -d "$SOURCE_DIR" ]; then
    echo "ERROR: Source directory does not exist: $SOURCE_DIR" >&2
    exit 1
fi
if [ ! -f "$SOURCE_DIR/main.go" ]; then
    echo "ERROR: main.go not found in $SOURCE_DIR. Use -s to specify the correct Go project path." >&2
    exit 1
fi

# Create results subdirectories
mkdir -p "$RESULTS_DIR/sweep_logs" "$RESULTS_DIR/processed_sweeps"

export SOURCE_DIR RESULTS_DIR BLUEBELL_ROOT

# ── Parameters (can be overridden by environment) ─────────────────
FAULT_DURATIONS="${FAULT_DURATIONS:-10 20 30}"
RETRY_LIST="${RETRY_LIST:-1}"
QUEUE_LIST="${QUEUE_LIST:-100}"
TIMEOUT_LIST="${TIMEOUT_LIST:-1}"
KS_THRESHOLD="${KS_THRESHOLD:-0.1}"
THREADS="${THREADS:-1}"
BASELINE_PERCENTS="${BASELINE_PERCENTS:-10 20 30 40 50}"
SPIKE_PERCENTS="${SPIKE_PERCENTS:-150}"
BASELINE_WARMUP="${BASELINE_WARMUP:-60}"
BASELINE_TAIL="${BASELINE_TAIL:-60}"
TOTAL_DURATION=$(( BASELINE_WARMUP + BASELINE_TAIL ))
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
LOGS_DIR="$RESULTS_DIR/sweep_logs"
PROCESSED_DIR="$RESULTS_DIR/processed_sweeps/${TIMESTAMP}"
VENV_PYTHON=".venv/bin/python3"

# wlgen binary from the source tree build
OUTPUT_DIR="${OUTPUT_DIR:-build}"
WLGEN="$SOURCE_DIR/$OUTPUT_DIR/wlgen/wlgen_proc/wlgen_proc/wlgen_proc"

# Generate RPS lists from PEAK_THROUGHPUT if available
if [ -n "${PEAK_THROUGHPUT:-}" ]; then
    BASELINE_RPS_LIST=""
    for p in $BASELINE_PERCENTS; do
        rps=$(( PEAK_THROUGHPUT * p / 100 ))
        BASELINE_RPS_LIST+="$rps "
    done
    BASELINE_RPS_LIST="${BASELINE_RPS_LIST% }"
    SPIKE_RPS_LIST=""
    for p in $SPIKE_PERCENTS; do
        rps=$(( PEAK_THROUGHPUT * p / 100 ))
        SPIKE_RPS_LIST+="$rps "
    done
    SPIKE_RPS_LIST="${SPIKE_RPS_LIST% }"
else
    BASELINE_RPS_LIST="${BASELINE_RPS_LIST:-10 20 30 40 50 60 70 80 90 100}"
    SPIKE_RPS_LIST="${SPIKE_RPS_LIST:-903}"
fi

python3 -m venv "$BLUEBELL_ROOT/.venv"
source "$BLUEBELL_ROOT/.venv/bin/activate"
"$VENV_PYTHON" -m pip install -q matplotlib scipy numpy pandas

mkdir -p "$LOGS_DIR"

echo "Fault durations ${FAULT_DURATIONS}"
echo "RPS ${BASELINE_RPS_LIST}"
echo "Spike RPS ${SPIKE_RPS_LIST}"
echo "RETRIES ${RETRY_LIST}"
echo "QUEUE_LIST ${QUEUE_LIST}"
echo "TIMEOUT_LIST ${TIMEOUT_LIST}"

for RETRIES in $RETRY_LIST; do
for QUEUE in $QUEUE_LIST; do
for TIMEOUT in $TIMEOUT_LIST; do

    cd "$SOURCE_DIR"
    rm -rf "$OUTPUT_DIR"

    go run main.go -o "$OUTPUT_DIR" \
        -w "${SPEC:-metafor}" \
        --threads "$THREADS" \
        --queue "$QUEUE" \
        --retries "$RETRIES" \
        --timeout "$TIMEOUT"

    cp "$SOURCE_DIR/$OUTPUT_DIR/.local.env" "$SOURCE_DIR/$OUTPUT_DIR/docker/.env"

    docker rm $(docker stop $(docker ps -aq)) 2>/dev/null || true
    docker compose -f "$SOURCE_DIR/$OUTPUT_DIR/docker/docker-compose.yml" up --build -d

    # Refresh wlgen path if not supplied externally.
    if [ -z "${WGEN_BIN:-}" ]; then
        WLGEN="$SOURCE_DIR/$OUTPUT_DIR/wlgen/wlgen_proc/wlgen_proc/wlgen_proc"
    fi
    echo "WLGEN ${WLGEN}"

    for BASELINE_RPS in $BASELINE_RPS_LIST; do
    for SPIKE_RPS in $SPIKE_RPS_LIST; do
    for FD in $FAULT_DURATIONS; do

        SPIKE_DELTA=$((SPIKE_RPS - BASELINE_RPS))

        if [ "$SPIKE_DELTA" -le 0 ]; then
            echo "Skipping baseline=$BASELINE_RPS spike=$SPIKE_RPS (delta <= 0)"
            continue
        fi

        docker rm $(docker stop $(docker ps -aq)) 2>/dev/null || true
        docker compose -f "$SOURCE_DIR/$OUTPUT_DIR/docker/docker-compose.yml" up -d
        sleep 5

        set -a
        . "$SOURCE_DIR/$OUTPUT_DIR/.local.env"
        set +a

        RUN_ID="rho${BASELINE_RPS}_spike${SPIKE_RPS}_fd${FD}_r${RETRIES}_q${QUEUE}_t${TIMEOUT}"
        RUN_DIR="$LOGS_DIR/$RUN_ID"
        mkdir -p "$RUN_DIR"

        echo "▶ $RUN_ID"

        BASELINE_START=$(date +%s%3N)
        BASELINE_DR=$((TOTAL_DURATION))
        "$WLGEN" \
            --outfile "$RUN_DIR/baseline.csv" \
            --duration  "${BASELINE_DR}s"\
            --tput "$BASELINE_RPS" \
            >"$RUN_DIR/baseline.log" 2>&1 &
        PID1=$!

        sleep "$BASELINE_WARMUP"

        LOAD_START=$(date +%s%3N)

        "$WLGEN" \
            --outfile "$RUN_DIR/spike.csv" \
            --duration "${FD}s" \
            --tput "$SPIKE_DELTA" \
            >"$RUN_DIR/spike.log" 2>&1 &

        sleep "$BASELINE_TAIL"

        for ctr in $(docker ps --format '{{.Names}}' | grep 'server'); do
            docker logs "$ctr" 2>&1 | grep LOG > "$RUN_DIR/queue_${ctr}.log" || true
        done

        cat > "$RUN_DIR/meta.env" <<EOF
BASELINE_RPS=$BASELINE_RPS
SPIKE_RPS=$SPIKE_RPS
SPIKE_DELTA=$SPIKE_DELTA
FAULT_DURATION_S=$FD
RETRIES=$RETRIES
QUEUE=$QUEUE
TIMEOUT=$TIMEOUT
LOAD_OFFSET_MS=$((LOAD_START - BASELINE_START))
EOF

    done
    done
    done

    docker rm $(docker stop $(docker ps -aq)) 2>/dev/null || true

done
done
done

mkdir -p "$PROCESSED_DIR/logs"
cp -r "$LOGS_DIR/." "$PROCESSED_DIR/logs/"

cd 

"$VENV_PYTHON" analyse_sweep.py \
    --input-dir "$PROCESSED_DIR/logs" \
    --ks-threshold "$KS_THRESHOLD" \
    --goodput-threshold 0.5\
    --output-dir "$PROCESSED_DIR/analysis"
    --debug-windows
cd "$BLUEBELL_ROOT"

cat > "$PROCESSED_DIR/sweep_params.txt" <<EOF
Sweep run: $TIMESTAMP
═══════════════════════════════════════════
Parameter ranges
───────────────────────────────────────────
baseline_rps          : $BASELINE_RPS_LIST
spike_rps             : $SPIKE_RPS_LIST
fault_durations (s)   : $FAULT_DURATIONS
retries               : $RETRY_LIST
queue_sizes           : $QUEUE_LIST
timeouts (s)          : $TIMEOUT_LIST
threads               : $THREADS
───────────────────────────────────────────
Timing
───────────────────────────────────────────
baseline_warmup (s)   : $BASELINE_WARMUP
baseline_tail (s)     : $BASELINE_TAIL
───────────────────────────────────────────
Total runs            : $(find "$PROCESSED_DIR/logs" -name "meta.env" | wc -l)
KS threshold          : $KS_THRESHOLD
EOF

echo ""
echo "✔ Results saved to $PROCESSED_DIR/"
echo "  $(find "$PROCESSED_DIR" -name "*.png" | wc -l) plots | $(find "$PROCESSED_DIR/logs" -name "meta.env" | wc -l) runs"

cat "$PROCESSED_DIR/sweep_params.txt"