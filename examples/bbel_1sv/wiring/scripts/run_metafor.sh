#!/bin/bash
cd ..
current_dir=$(pwd)
rm -rf build
go run main.go -o build -w metafor -rr 100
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
./wlgen/wlgen_proc/wlgen_proc/wlgen_proc -rr 100 > wlgenlog.txt 2>&1 &
cd $current_dir

sleep 10

PROC_NAME=$(head -n 1 proc.txt)

if [ -z "$PROC_NAME" ]; then
    echo "Error: proc.txt is empty or does not exist"
    exit 1
fi

curl "$JAEGER_UI_BIND_ADDR/api/traces?maxDuration&minDuration&service=unknown_service%3A${PROC_NAME}" > "traces_${PROC_NAME}.json"

echo "Traces saved to traces_${PROC_NAME}.json"
go run traces/main.go -f traces_${PROC_NAME}.json -o ptraces.json
rm -rf build
go run main.go -o build -w metafor -rr 6200
# cp /home/zawyar/bluebell/examples/bbtomf/metafor/pyproject.toml pyproject.toml
# cp /home/zawyar/bluebell/examples/bbtomf/metafor/LICENSE LICENSE
# python3 -m venv .venv
# source .venv/bin/activate
# pip install .
# cd build/twoserver

# export PYTHONPATH=/home/zawyar/bluebell/examples/bbtomf/metafor:/home/zawyar/bluebell/examples/bbtomf/metafor/metafor

# python3 twoserver_metafor_dsl.py



