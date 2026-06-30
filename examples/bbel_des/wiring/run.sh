#!/bin/bash
current_dir=$(pwd)
rm -rf build
go run main.go -o build -w metafor
cd build
cp .local.env docker/.env
cd docker
docker rm $(docker stop $(docker ps -aq))
docker compose up -d
sleep 2
cd ..
set -a
. ./.local.env
pkill wlgen_proc
./wlgen/wlgen_proc/wlgen_proc/wlgen_proc --outfile stats.csv --duration 1m --tput 80
cd $current_dir
curl "$JAEGER_UI_BIND_ADDR/api/traces?maxDuration&minDuration&service=unknown_service%3Awlgen_proc" > "traces_wlgen_proc.json"

echo "Traces saved to traces_wlgen_proc.json"
go run traces/main.go -f traces_wlgen_proc.json -o ptraces.json
go run main.go -o build -w metafor
