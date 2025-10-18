package specs

import (
	"errors"
	"flag"

	"github.com/blueprint-uservices/bluebell/plugins/metafor"
	"github.com/blueprint-uservices/bluebell/plugins/workerpool"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/wiring"
	"github.com/blueprint-uservices/blueprint/plugins/cmdbuilder"
	"github.com/blueprint-uservices/blueprint/plugins/goproc"
	"github.com/blueprint-uservices/blueprint/plugins/http"
	"github.com/blueprint-uservices/blueprint/plugins/linuxcontainer"
	// "github.com/blueprint-uservices/blueprint/plugins/goproc"
	// "github.com/blueprint-uservices/blueprint/plugins/http"
	// "github.com/blueprint-uservices/blueprint/plugins/linuxcontainer"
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

	// For starters, use global retry value. Switch to API-Based in the future
	apply_defaults := func(spec wiring.WiringSpec, serviceName string, workerpool_size uint, queue_size uint, retries int) string {
		// TODO: initialize the workerpool
		// TODO: initialize the queue_size

		workerpool.Instrument(spec, serviceName, workerpool_size, queue_size)
		// TODO: initialize the retries
		http.Deploy(spec, serviceName)
		goproc.Deploy(spec, serviceName)
		return linuxcontainer.Deploy(spec, serviceName)
	}

	// Parse the generated json
	service_specs, err := metafor.ParseMetaforSpec(*dsl_file)
	if err != nil {
		panic(err)
	}

	// Create workflow from the parsed spec
	list_of_services, err := metafor.CreateWorkflow(spec, "workflow", "../workflow", service_specs) // AUgment with package name, module name
	if err != nil {
		panic(err)
	}

	services := []string{}

	for _, service := range list_of_services {
		sname := apply_defaults(spec, service, 1, 1, 1)
		services = append(services, sname)
	}

	return services, nil
}
