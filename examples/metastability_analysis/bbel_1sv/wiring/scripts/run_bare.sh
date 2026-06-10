#!/bin/bash

FAULT_DURATIONS="2" \
BASELINE_RPS_LIST="93" \
SPIKE_RPS_LIST="903" \
RETRY_LIST="3" \
QUEUE_LIST="100" \
TIMEOUT_LIST="1" \
./sweep.sh

# set -euo pipefail

# # ── Tunables ──────────────────────────────────────────────────────────────────
# WORKFLOW="${WORKFLOW:-metafor}"
# OUTPUT_DIR="${OUTPUT_DIR:-build}"

# THREADS="${THREADS:-8}"
# QUEUE="${QUEUE:-32}"
# RETRIES="${RETRIES:-3}"
# TIMEOUT="${TIMEOUT:-10}"

# BASELINE_RPS="${BASELINE_RPS:-93}"
# SPIKE_RPS="${SPIKE_RPS:-903}"
# BASELINE_WARMUP="${BASELINE_WARMUP:-10}"      # seconds before spike
# SPIKE_DURATION="${SPIKE_DURATION:-1}"         # seconds spike is active
# BASELINE_TAIL="${BASELINE_TAIL:-10}"          # seconds after spike
# # ─────────────────────────────────────────────────────────────────────────────

# cd ..
# current_dir=$(pwd)

# python3 -m venv .venv
# source .venv/bin/activate
# pip install matplotlib

# rm -rf "$OUTPUT_DIR"
# go run main.go \
#     -o "$OUTPUT_DIR" \
#     -w "$WORKFLOW" \
#     --threads "$THREADS" \
#     --queue   "$QUEUE" \
#     --retries "$RETRIES" \
#     --timeout "$TIMEOUT"

# cd "$OUTPUT_DIR"
# cp .local.env docker/.env
# cd docker

# docker rm $(docker stop $(docker ps -aq)) 2>/dev/null || true
# docker compose up --build -d
# sleep 2

# cd ..
# set -a
# . ./.local.env

# WLGEN="./wlgen/wlgen_proc/wlgen_proc/wlgen_proc"

# # Baseline load
# "$WLGEN" -rr "$BASELINE_RPS" > wlgen_base.log 2>&1 &
# PID1=$!
# echo "Baseline started (PID $PID1, ${BASELINE_RPS} rps)"

# sleep "$BASELINE_WARMUP"

# # Spike
# "$WLGEN" -rr "$SPIKE_RPS" > wlgen_load.log 2>&1 &
# PID2=$!
# echo "Spike started   (PID $PID2, ${SPIKE_RPS} rps)"

# sleep "$SPIKE_DURATION"
# kill "$PID2" && echo "Spike stopped"

# sleep "$BASELINE_TAIL"
# kill "$PID1" && echo "Baseline stopped"

# # ── Analysis ──────────────────────────────────────────────────────────────────
# cd ..
# docker logs docker-server1_ctr-1 2>&1 \
#     | grep LOG \
#     | tee queue.log \
#     | python3 scripts/plot_queues.py

# grep LATENCY \
#     "$OUTPUT_DIR/wlgen_base.log" \
#     "$OUTPUT_DIR/wlgen_load.log" \
#     | tee latency.log \
#     | python3 scripts/plot_latencies.py