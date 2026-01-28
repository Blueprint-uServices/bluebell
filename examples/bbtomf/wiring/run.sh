#!/bin/bash
rm -rf build \
&& go run main.go -o build -w metafor \
&& cd build \
&& cp .local.env docker/.env \
&& cd docker \
&& docker rm $(docker stop $(docker ps -aq))
docker compose up -d \
&& sleep 2 \
&& cd .. \
&& set -a \
&& . ./.local.env \
&& ./wlgen/wlgen_proc/wlgen_proc/wlgen_proc \
&& cd .. \
&& sleep 5\
&& curl "$JAEGER_UI_BIND_ADDR/api/traces?maxDuration&minDuration&service=unknown_service%3Afrontend_proc" > traces_frontend.json \
&& go run traces/main.go -f traces_frontend.json -o ptraces.json
