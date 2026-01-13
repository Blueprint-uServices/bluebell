package specs

import (
	"github.com/blueprint-uservices/bluebell/examples/bbtomf/workflow"
	"github.com/blueprint-uservices/bluebell/examples/bbtomf/workload/workloadgen"
	"github.com/blueprint-uservices/bluebell/plugins/workerpool"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/wiring"
	"github.com/blueprint-uservices/blueprint/plugins/cmdbuilder"
	"github.com/blueprint-uservices/blueprint/plugins/goproc"
	"github.com/blueprint-uservices/blueprint/plugins/http"
	"github.com/blueprint-uservices/blueprint/plugins/jaeger"
	"github.com/blueprint-uservices/blueprint/plugins/linuxcontainer"
	"github.com/blueprint-uservices/blueprint/plugins/opentelemetry"
	"github.com/blueprint-uservices/blueprint/plugins/retries"
	bworkflow "github.com/blueprint-uservices/blueprint/plugins/workflow"
	"github.com/blueprint-uservices/blueprint/plugins/workload"
)

var ProcessedTraceFile = ""
var Metafor = cmdbuilder.SpecOption{
	Name:        "metafor",
	Description: "Converts Blueprint spec into Metafor DSL",
	Build:       makeMetaforSpec,
}

func makeMetaforSpec(spec wiring.WiringSpec) ([]string, error) {
	var services []string
	collector := jaeger.Collector(spec, "jaeger")
	apply_defaults := func(spec wiring.WiringSpec, service_name string, threadpool_size uint, queue_size uint, retry int64, timeout, traceFile string) string {
		workerpool.Instrument(spec, service_name, threadpool_size, queue_size)
		retries.AddRetriesWithTimeouts(spec, service_name, retry, timeout)
		// metafor.Convert(spec, service_name, traceFile)
		opentelemetry.Instrument(spec, service_name, collector)
		http.Deploy(spec, service_name)
		goproc.Deploy(spec, service_name)

		return linuxcontainer.Deploy(spec, service_name)

	}

	server2 := bworkflow.Service[workflow.IfaceServer2](spec, "server2")
	server1 := bworkflow.Service[workflow.IfaceServer1](spec, "server1", "server2")
	frontend := bworkflow.Service[workflow.Frontend](spec, "frontend", "server1", "server2")

	apply_defaults(spec, server1, 8, 8, 8, "550ms", ProcessedTraceFile)
	apply_defaults(spec, server2, 8, 8, 8, "550ms", ProcessedTraceFile)
	apply_defaults(spec, frontend, 8, 8, 8, "550ms", ProcessedTraceFile)
	services = append(services, server1)
	services = append(services, server2)
	services = append(services, frontend)

	wlgen := workload.Generator[workloadgen.SimpleWorkload](spec, "wlgen", frontend)
	services = append(services, wlgen)

	return services, nil
}
