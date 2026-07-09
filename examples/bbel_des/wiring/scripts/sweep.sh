#!/bin/bash
set -euo pipefail

# ── BASE_DIR ──────────────────────────────────────────────────────────────────
# Use BASE_DIR from environment if set; otherwise default to script location.
if [ -z "${BASE_DIR:-}" ]; then
    BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi


# If PEAK_THROUGHPUT is set, generate RPS lists from it.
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

python3 -m venv .venv
source .venv/bin/activate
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

    cd "$BASE_DIR"
    rm -rf "$OUTPUT_DIR"

    go run main.go -o "$OUTPUT_DIR" \
        -w "$SPEC" \
        --threads "$THREADS" \
        --queue "$QUEUE" \
        --retries "$RETRIES" \
        --timeout "$TIMEOUT"

    cp "$BASE_DIR/$OUTPUT_DIR/.local.env" "$BASE_DIR/$OUTPUT_DIR/docker/.env"

    docker rm $(docker stop $(docker ps -aq)) 2>/dev/null || true
    docker compose -f "$BASE_DIR/$OUTPUT_DIR/docker/docker-compose.yml" up --build -d

    # Refresh wlgen path if not supplied externally.
    if [ -z "${WGEN_BIN:-}" ]; then
        WLGEN="$BASE_DIR/$OUTPUT_DIR/wlgen/wlgen_proc/wlgen_proc/wlgen_proc"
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
        docker compose -f "$BASE_DIR/$OUTPUT_DIR/docker/docker-compose.yml" up -d
        sleep 5

        set -a
        . "$BASE_DIR/$OUTPUT_DIR/.local.env"
        set +a

        RUN_ID="rho${BASELINE_RPS}_spike${SPIKE_RPS}_fd${FD}_r${RETRIES}_q${QUEUE}_t${TIMEOUT}"
        RUN_DIR="$BASE_DIR/$LOGS_DIR/$RUN_ID"
        mkdir -p "$RUN_DIR"

        echo "▶ $RUN_ID"

        BASELINE_START=$(date +%s%3N)
        BASELINE_DR=$(( TOTAL_DURATION + FD ))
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

        # BASELINE_RPS and SPIKE_RPS are the actual offered request rates
        # (req/s): BASELINE_RPS is the steady background rate throughout the
        # run, and SPIKE_RPS is the *total* target rate during the fault
        # window (SPIKE_DELTA above is just the extra wlgen process needed
        # on top of the baseline process to reach that total -- the analysis
        # script normalizes goodput against SPIKE_RPS, not SPIKE_DELTA).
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

cp -r "$BASE_DIR/$LOGS_DIR/." "$PROCESSED_DIR/logs/"

cd "$PROCESSED_DIR"

"$VENV_PYTHON" "$ANALYSIS_SCRIPT" \
    --logs logs \
    --ks-threshold "$KS_THRESHOLD" \
    --goodput-threshold 0.5\
    --debug-windows
cd "$BASE_DIR"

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