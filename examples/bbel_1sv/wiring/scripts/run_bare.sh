#!/bin/bash
cd ..
current_dir=$(pwd)
python3 -m venv .venv
source .venv/bin/activate
pip install matplotlib

rm -rf build
go run main.go -o build -w metafor -rr 100
cd build
cp .local.env docker/.env
cd docker
docker rm $(docker stop $(docker ps -aq))
docker compose up --build -d
sleep 2
cd ..
set -a
. ./.local.env
# Baseline load: 100 req/s
./wlgen/wlgen_proc/wlgen_proc/wlgen_proc -rr 93 \
    > wlgen_100.log 2>&1 &
PID1=$!

sleep 100

# Trigger additional load: +900 req/s
./wlgen/wlgen_proc/wlgen_proc/wlgen_proc -rr 903 \
    > wlgen_900.log 2>&1 &
PID2=$!

sleep 1

# Remove trigger
kill "$PID2"

# Continue baseline for another 10s if desired
sleep 100

# Stop baseline
kill "$PID1"


cd ..
docker logs docker-server1_ctr-1 2>&1 | grep LOG    | tee queue.log  | python3 scripts/plot_queues.py