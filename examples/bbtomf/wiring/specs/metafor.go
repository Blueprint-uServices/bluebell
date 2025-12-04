package specs

import (
	"github.com/blueprint-uservices/bluebell/examples/bbtomf/workflow"
	"github.com/blueprint-uservices/bluebell/plugins/metafor"
	"github.com/blueprint-uservices/bluebell/plugins/workerpool"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/wiring"
	"github.com/blueprint-uservices/blueprint/plugins/cmdbuilder"
	"github.com/blueprint-uservices/blueprint/plugins/retries"
	bworkflow "github.com/blueprint-uservices/blueprint/plugins/workflow"
)

var Metafor = cmdbuilder.SpecOption{
	Name:        "metafor",
	Description: "Converts Blueprint spec into Metafor DSL",
	Build:       makeMetaforSpec,
}

func makeMetaforSpec(spec wiring.WiringSpec) ([]string, error) {
	var services []string
	apply_defaults := func(spec wiring.WiringSpec, service_name string, threadpool_size uint, queue_size uint, retry int64, timeout, traceFile string) string {
		workerpool.Instrument(spec, service_name, threadpool_size, queue_size)
		retries.AddRetriesWithTimeouts(spec, service_name, retry, timeout)
		return metafor.Convert(spec, service_name, traceFile)
	}

	server2 := bworkflow.Service[workflow.IfaceServer2](spec, "server2")
	server1 := bworkflow.Service[workflow.IfaceServer1](spec, "server1", "server2")
	apply_defaults(spec, server1, 8, 8, 8, "500ms", "ptraces.json")
	apply_defaults(spec, server2, 8, 8, 8, "500ms", "ptraces.json")
	services = append(services, server1)
	services = append(services, server2)
	// print(metafor.EmitDSL())
	return services, nil
}
