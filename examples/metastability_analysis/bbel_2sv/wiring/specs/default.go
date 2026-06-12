package specs

import (
	"fmt"

	"github.com/blueprint-uservices/bluebell/examples/metastability_analysis/bbel_1sv/workflow"
	"github.com/blueprint-uservices/bluebell/plugins/workerpool"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/wiring"
	"github.com/blueprint-uservices/blueprint/plugins/cmdbuilder"
	"github.com/blueprint-uservices/blueprint/plugins/goproc"
	"github.com/blueprint-uservices/blueprint/plugins/http"
	"github.com/blueprint-uservices/blueprint/plugins/linuxcontainer"
	"github.com/blueprint-uservices/blueprint/plugins/retries"
	bworkflow "github.com/blueprint-uservices/blueprint/plugins/workflow"
)

var Default = cmdbuilder.SpecOption{
	Name:        "default",
	Description: "Deploys each service in a separate container with HTTP, uses MongoDB as NoSQL backend, and applies distributed tracing",
	Build:       makeDefaultSpec,
}

func makeDefaultSpec(spec wiring.WiringSpec) ([]string, error) {
	apply_defaults := func(
		spec wiring.WiringSpec,
		service_name string,
		threadpool_size uint,
		queue_size uint,
		retry int,
		timeout int,
	) string {
		workerpool.Instrument(spec, service_name, threadpool_size, queue_size)
		retries.AddRetriesWithTimeouts(spec, service_name, int64(retry), fmt.Sprintf("%ds", timeout))
		http.Deploy(spec, service_name)
		goproc.Deploy(spec, service_name)
		return linuxcontainer.Deploy(spec, service_name)
	}

	server1 := bworkflow.Service[workflow.IfaceServer1](spec, "server1", "server2")
	services := []string{server1}

	for _, service := range services {
		apply_defaults(spec, service,
			*flagThreads,
			*flagQueue,
			*flagRetries,
			*flagTimeout,
		)
	}

	return services, nil
}
