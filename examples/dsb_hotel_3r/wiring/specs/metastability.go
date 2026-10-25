package specs

import (
	"flag"
	"fmt"

	"github.com/blueprint-uservices/bluebell/plugins/workerpool"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/wiring"
	"github.com/blueprint-uservices/blueprint/plugins/cmdbuilder"
	"github.com/blueprint-uservices/blueprint/plugins/goproc"
	"github.com/blueprint-uservices/blueprint/plugins/http"
	"github.com/blueprint-uservices/blueprint/plugins/jaeger"
	"github.com/blueprint-uservices/blueprint/plugins/linuxcontainer"
	"github.com/blueprint-uservices/blueprint/plugins/opentelemetry"
	"github.com/blueprint-uservices/blueprint/plugins/retries"
	"github.com/blueprint-uservices/blueprint/plugins/workload"
	"github.com/blueprint-uservices/sosp_tutorial/hotel/workload/workloadgen"
)

var (
	flagThreads = flag.Uint("threads", 1, "Worker pool thread count per service")
	flagQueue   = flag.Uint("queue", 100, "Worker pool queue size per service")
	flagRetries = flag.Int("retries", 1, "Max retry attempts per RPC call")
	flagTimeout = flag.Int("timeout", 1, "Per-call timeout in seconds")
)
var Metastability = cmdbuilder.SpecOption{
	Name:        "metastability",
	Description: "Deploys each service in a separate docker container with http, uses mongodb as NoSQL database backends, uses memcached as cache backends, and applies the retries and timeout plugins to each service",
	Build:       makeMetastabilitySpec,
}

func applyMetastabilityScaffolding(spec wiring.WiringSpec, serviceName string) string {
	
	collector := jaeger.Collector(spec, "jaeger")
	opentelemetry.Instrument(spec, serviceName, collector)
	workerpool.Instrument(spec, serviceName, *flagThreads, *flagQueue)
	retries.AddRetriesWithTimeouts(spec, serviceName, int64(*flagRetries), fmt.Sprintf("%dms", *flagTimeout*1000))

	procName := fmt.Sprintf("%s_process", serviceName)
	ctrName := fmt.Sprintf("%s_container", serviceName)
	http.Deploy(spec, serviceName)
	goproc.CreateProcess(spec, procName, serviceName)
	return linuxcontainer.CreateContainer(spec, ctrName, procName)
}

func makeMetastabilitySpec(spec wiring.WiringSpec) ([]string, error) {
	// Initialize services
	services := initServices(spec)

	cntrs := []string{}
	for _, service := range services {
		cntr := applyMetastabilityScaffolding(spec, service)
		cntrs = append(cntrs, cntr)
	}

	// Use the complex generator
	wlgen := workload.Generator[workloadgen.ComplexWorkload](spec, "wlgen", "frontend_service")
	cntrs = append(cntrs, wlgen)

	return cntrs, nil
}
