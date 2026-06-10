#!/bin/bash
set -euo pipefail

# ── Sweep parameters ──────────────────────────────────────────────────────────
SPEC="${SPEC:-metafor}"
OUTPUT_DIR="${OUTPUT_DIR:-build}"
BASELINE_RPS_LIST="${BASELINE_RPS_LIST:-93}"
SPIKE_RPS_LIST="${SPIKE_RPS_LIST:-903}"
FAULT_DURATIONS="${FAULT_DURATIONS:-1}"
RETRY_LIST="${RETRY_LIST:-0}"
QUEUE_LIST="${QUEUE_LIST:-100}"
TIMEOUT_LIST="${TIMEOUT_LIST:-2}"
KS_THRESHOLD=0.12
THREADS="${THREADS:-1}"
BASELINE_WARMUP="${BASELINE_WARMUP:-10}"
BASELINE_TAIL="${BASELINE_TAIL:-10}"

LOGS_DIR="${LOGS_DIR:-sweep_logs}"
# ─────────────────────────────────────────────────────────────────────────────

# BASE_DIR is the directory we land in after the first cd ..
cd ..
BASE_DIR="$(pwd)"
ANALYSIS_SCRIPT="/home/zawyar/bluebell/examples/metastability_analysis/bbel_1sv/wiring/scripts/analyse_sweep.py"
VENV_PYTHON="$BASE_DIR/.venv/bin/python3"

python3 -m venv .venv
source .venv/bin/activate
"$BASE_DIR/.venv/bin/python3" -m pip install -q matplotlib scipy numpy pandas

mkdir -p "$LOGS_DIR"

WLGEN="wlgen/wlgen_proc/wlgen_proc/wlgen_proc"

# ── Sweep ─────────────────────────────────────────────────────────────────────
for RETRIES in $RETRY_LIST; do
for QUEUE in $QUEUE_LIST; do
for TIMEOUT in $TIMEOUT_LIST; do

    cd "$BASE_DIR"
    rm -rf "$OUTPUT_DIR"
    go run main.go -o "$OUTPUT_DIR" \
        -w "$SPEC" \
        --threads "$THREADS" \
        --queue   "$QUEUE" \
        --retries "$RETRIES" \
        --timeout "$TIMEOUT"

    cp "$BASE_DIR/$OUTPUT_DIR/.local.env" "$BASE_DIR/$OUTPUT_DIR/docker/.env"

    docker rm $(docker stop $(docker ps -aq)) 2>/dev/null || true
    docker compose -f "$BASE_DIR/$OUTPUT_DIR/docker/docker-compose.yml" up --build -d
    sleep 2

    set -a; . "$BASE_DIR/$OUTPUT_DIR/.local.env"; set +a

    for BASELINE_RPS in $BASELINE_RPS_LIST; do
    for SPIKE_RPS in $SPIKE_RPS_LIST; do
    for FD in $FAULT_DURATIONS; do

        RUN_ID="rho${BASELINE_RPS}_spike${SPIKE_RPS}_fd${FD}_r${RETRIES}_q${QUEUE}_t${TIMEOUT}"
        RUN_DIR="$BASE_DIR/$LOGS_DIR/$RUN_ID"
        mkdir -p "$RUN_DIR"

        echo "▶  $RUN_ID"

        "$WLGEN" -rr "$BASELINE_RPS" > "$RUN_DIR/wlgen_base.log" 2>&1 &
        PID1=$!
        sleep "$BASELINE_WARMUP"

        "$WLGEN" -rr "$SPIKE_RPS" > "$RUN_DIR/wlgen_load.log" 2>&1 &
        PID2=$!
        sleep "$FD"
        kill "$PID2" 2>/dev/null || true

        sleep "$BASELINE_TAIL"
        kill "$PID1" 2>/dev/null || true

        docker logs docker-server1_ctr-1 2>&1 \
            | grep LOG > "$RUN_DIR/queue.log" || true
        
        cat > "$RUN_DIR/meta.env" <<EOF
RHO=$BASELINE_RPS
SPIKE_RPS=$SPIKE_RPS
FAULT_DURATION_S=$FD
RETRIES=$RETRIES
QUEUE=$QUEUE
TIMEOUT=$TIMEOUT
EOF

    done
    done
    done

    docker rm $(docker stop $(docker ps -aq)) 2>/dev/null || true

done
done
done

# ── Run analysis and collect into processed_sweeps/ ──────────────────────────
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
PROCESSED_DIR="$BASE_DIR/processed_sweeps/${TIMESTAMP}"
mkdir -p "$PROCESSED_DIR/logs"

# Copy all raw logs
cp -r "$BASE_DIR/$LOGS_DIR/." "$PROCESSED_DIR/logs/"

# Run analysis — graphs are saved to cwd, so run from PROCESSED_DIR
cd "$PROCESSED_DIR"
"$BASE_DIR/.venv/bin/python3" "$ANALYSIS_SCRIPT" \
    --logs logs \
    --ks-threshold "${KS_THRESHOLD:-0.12}"

cd "$BASE_DIR"

# Write sweep parameter manifest
cat > "$PROCESSED_DIR/sweep_params.txt" <<EOF
Sweep run: $TIMESTAMP
═══════════════════════════════════════════
Parameter ranges
───────────────────────────────────────────
baseline_rps  (rho)   : $BASELINE_RPS_LIST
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
KS threshold          : ${KS_THRESHOLD:-0.12}
EOF

echo ""
echo "✔  Results saved to $PROCESSED_DIR/"
echo "   $(find "$PROCESSED_DIR" -name "*.png" | wc -l) plots  |  $(find "$PROCESSED_DIR/logs" -name "meta.env" | wc -l) runs"
cat "$PROCESSED_DIR/sweep_params.txt"

# #!/bin/bash
# set -euo pipefail

# # ── Sweep parameters ──────────────────────────────────────────────────────────
# SPEC="${SPEC:-metafor}"
# OUTPUT_DIR="${OUTPUT_DIR:-build}"

# # Space-separated lists to sweep over
# BASELINE_RPS_LIST="${BASELINE_RPS_LIST:-93 186 279}"        # rho values
# SPIKE_RPS_LIST="${SPIKE_RPS_LIST:-903}"                      # spike rps (can be list)
# FAULT_DURATIONS="${FAULT_DURATIONS:-1 5 10 20}"              # fd in seconds
# RETRY_LIST="${RETRY_LIST:-3 5 8}"
# QUEUE_LIST="${QUEUE_LIST:-16 32 64}"
# TIMEOUT_LIST="${TIMEOUT_LIST:-5 10 30}"

# THREADS="${THREADS:-8}"
# SPIKE_DURATION="${SPIKE_DURATION:-1}"                        # how long spike fires (s)
# BASELINE_WARMUP="${BASELINE_WARMUP:-10}"
# BASELINE_TAIL="${BASELINE_TAIL:-10}"

# LOGS_DIR="${LOGS_DIR:-sweep_logs}"
# # ─────────────────────────────────────────────────────────────────────────────

# cd ..
# python3 -m venv .venv
# source .venv/bin/activate
# pip install -q matplotlib scipy numpy pandas

# mkdir -p "$LOGS_DIR"

# WLGEN="wlgen/wlgen_proc/wlgen_proc/wlgen_proc"



# # ── Sweep ─────────────────────────────────────────────────────────────────────
# for RETRIES in $RETRY_LIST; do
# for QUEUE in $QUEUE_LIST; do
# for TIMEOUT in $TIMEOUT_LIST; do

#     # Re-build with this config so Go flags propagate
#     rm -rf "$OUTPUT_DIR"
#     go run main.go \
#         -o "$OUTPUT_DIR" \
#         -w "$SPEC" \
#         --threads "$THREADS" \
#         --queue   "$QUEUE" \
#         --retries "$RETRIES" \
#         --timeout "$TIMEOUT"

#     cd "$OUTPUT_DIR"
#     cp .local.env docker/.env
#     cd docker
#     docker rm $(docker stop $(docker ps -aq)) 2>/dev/null || true
#     docker compose up --build -d
#     sleep 2
#     cd ..
#     set -a; . ./.local.env; set +a

#     for BASELINE_RPS in $BASELINE_RPS_LIST; do
#     for SPIKE_RPS in $SPIKE_RPS_LIST; do
#     for FD in $FAULT_DURATIONS; do

#         RUN_ID="rho${BASELINE_RPS}_spike${SPIKE_RPS}_fd${FD}_r${RETRIES}_q${QUEUE}_t${TIMEOUT}"
#         RUN_DIR="../$LOGS_DIR/$RUN_ID"
#         mkdir -p "$RUN_DIR"

#         echo "▶  $RUN_ID"

#         # Baseline
#         "$WLGEN" -rr "$BASELINE_RPS" > "$RUN_DIR/wlgen_base.log" 2>&1 &
#         PID1=$!

#         sleep "$BASELINE_WARMUP"

#         # Spike (fd seconds)
#         "$WLGEN" -rr "$SPIKE_RPS" > "$RUN_DIR/wlgen_load.log" 2>&1 &
#         PID2=$!
#         sleep "$FD"
#         kill "$PID2" 2>/dev/null || true

#         sleep "$BASELINE_TAIL"
#         kill "$PID1" 2>/dev/null || true

#         # Collect container logs
#         docker logs docker-server1_ctr-1 2>&1 \
#             | grep LOG > "$RUN_DIR/queue.log" || true

#         # Write run metadata for the Python script
#         cat > "$RUN_DIR/meta.env" <<EOF
# RHO=$BASELINE_RPS
# SPIKE_RPS=$SPIKE_RPS
# FAULT_DURATION_S=$FD
# RETRIES=$RETRIES
# QUEUE=$QUEUE
# TIMEOUT=$TIMEOUT
# EOF

#     done; done; done   # fd / spike / baseline

#     docker rm $(docker stop $(docker ps -aq)) 2>/dev/null || true
#     cd ..   # back to repo root

# done; done; done       # timeout / queue / retries
# echo "✔  Sweep complete — logs in $LOGS_DIR/"
# echo "   Run:  python3 analyse_sweep.py --logs $LOGS_DIR"