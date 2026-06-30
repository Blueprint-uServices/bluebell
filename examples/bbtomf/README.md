To run this sample code, execute the following instructions in sequence.
`cd examples/bbtomf/wiring/`
`rm -rf build && go run main.go -o build -w metafor`
`cd build`
`cp .local.env docker/.env`
`cd docker`
`docker compose up -d`
`cd ..`
`set -a && . ./.local.env`
`./wlgen/wlgen_proc/wlgen_proc/wlgen_proc`
`cd ..`
`curl "$JAEGER_UI_BIND_ADDR/api/traces?end=$(date +%s%6N)&lookback=1h&maxDuration&minDuration&operation=IfaceServer1Server_Insert&service=unknown_service%3Aserver1_proc" > traces.json`
# One liner for testing
`rm -rf build && go run main.go -o build -w metafor && cd build && cp .local.env docker/.env && cd docker && docker rm $(docker stop $(docker ps -aq)) ; docker compose up -d && sleep 2 && cd .. && set -a && . ./.local.env && ./wlgen/wlgen_proc/wlgen_proc/wlgen_proc && cd .. && sleep 2&& curl "$JAEGER_UI_BIND_ADDR/api/traces?maxDuration&minDuration&service=unknown_service%3Afrontend_proc" > traces_frontend.json && curl "$JAEGER_UI_BIND_ADDR/api/traces?end=$(date +%s%6N)&lookback=1h&maxDuration&minDuration&service=unknown_service%3Aserver2_proc" > traces_server2.json`-r5azvbgfnhmiooiu  


# Limitations
- You need a "root" server in your topology for it to be compatible with metafor. This server does not receive requests from any other server, only processes requests/ makes downstream calls.