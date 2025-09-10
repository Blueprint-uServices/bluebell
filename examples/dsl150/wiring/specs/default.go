package specs

import (
	"errors"
	"flag"

	"github.com/blueprint-uservices/blueprint/blueprint/pkg/wiring"
	"github.com/blueprint-uservices/blueprint/plugins/goproc"
	"github.com/blueprint-uservices/blueprint/plugins/http"
	"github.com/blueprint-uservices/blueprint/plugins/linuxcontainer"
)

var dsl_file = flag.String("dsl_file", "", "Path to the dsl file for the metafor spec")

func makeDefaultSpec(spec wiring.WiringSpec) ([]string, error) {
	flag.Parse()
	if *dsl_file == "" {
		return []string{}, errors.New("DSL file was not provided")
	}

	// COnvert the dsl file into usable json
	// Run python3 metafor-json/main.py dsl_file

	// For starting, use global retry value. Switch to API-Based in the future
	apply_defaults := func(spec wiring.WiringSpec, serviceName string, workerpool_size int, queue_size int, retries int) string {
		// TODO: initialize the workerpool
		// TODO: initialize the queue_size
		workerpool.Instrument(serviceName, workerpool_size, queue_size)
		// TODO: initialize the retries
		http.Deploy(spec, serviceName)
		goproc.Deploy(spec, serviceName)
		return linuxcontainer.Deploy(spec, serviceName)
	}

	// Parse the generated json
	service_specs, err := bluebell.ParseMetaforSpec(*dsl_file)
	// Check for the error

	// Create workflow from the parsed spec
	list_of_services, err := bluebell.CreateWorkflow(spec, service_specs) // AUgment with package name, module name

	services := []string{}

	for _, service := range list_of_services {
		sname := apply_defaults(spec, service.Name, service.Threadpool, service.Qsize, service.Retries)
		services = append(services, sname)
	}

	return services, nil
}
