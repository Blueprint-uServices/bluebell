package specs

import (
	"errors"
	"flag"
	"fmt"

	"github.com/blueprint-uservices/bluebell/plugins/metafor"
	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/servicegen"
	"github.com/blueprint-uservices/bluebell/plugins/workerpool"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/wiring"
	"github.com/blueprint-uservices/blueprint/plugins/cmdbuilder"
	"github.com/blueprint-uservices/blueprint/plugins/goproc"
	"github.com/blueprint-uservices/blueprint/plugins/http"
	"github.com/blueprint-uservices/blueprint/plugins/linuxcontainer"
	"github.com/blueprint-uservices/blueprint/plugins/retries"
)

var dsl_file = flag.String("dsl_file", "", "Path to the dsl file for the metafor spec")
var Default = cmdbuilder.SpecOption{
	Name:        "default",
	Description: "Deploys each service in a separate container with http, uses mongodb as NoSQL database backends, and applies distributed tracing",
	Build:       makeDefaultSpec,
}

func makeDefaultSpec(spec wiring.WiringSpec) ([]string, error) {
	flag.Parse()
	if *dsl_file == "" {
		return []string{}, errors.New("DSL file was not provided")
	}

	// For starters, using global retry values extracted from service data. 
	// Switch to API-Based in the future when blueprint has more fine grained support.
	apply_defaults := func(spec wiring.WiringSpec,
		service_name string,
		threadpool_size uint,
		queue_size uint,
		retry int,
		timeout int) string {
		workerpool.Instrument(spec, service_name, threadpool_size, queue_size)
		retries.AddRetriesWithTimeouts(spec, service_name, int64(retry), fmt.Sprintf("%ds", timeout))
		http.Deploy(spec, service_name)
		goproc.Deploy(spec, service_name)
		return linuxcontainer.Deploy(spec, service_name)
	}

	// Parse the generated json
	service_specs, err := metafor.ParseMetaforSpec(*dsl_file)
	if err != nil {
		panic(err)
	}

	// Create workflow from the parsed spec
	moduleName := "workflow"
	if err := servicegen.ValidateConfig(service_specs); err != nil {
		panic(err)
	}

	services, err := servicegen.GenerateServiceData(service_specs, moduleName)
	if err != nil {
		panic(err)
	}

	service_names, err := metafor.CreateWorkflow(spec, moduleName, "../workflow", services)
	if err != nil {
		panic(err)
	}

	for _, service := range services {
		apply_defaults(spec, service.ServiceName,
			service.ThreadPool,
			service.QueueSize,
			service.Retry,
			service.Timeout)
	}

	return service_names, nil
}
