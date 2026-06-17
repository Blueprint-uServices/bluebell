package specs

import (
	"flag"
	"fmt"
	"os"
	"strings"

	"github.com/blueprint-uservices/bluebell/examples/metastability_analysis/bbel_1sv/workflow"
	"github.com/blueprint-uservices/bluebell/examples/metastability_analysis/bbel_1sv/workload/workloadgen"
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

var (
	procNamesFile = flag.String("proc-file", "proc.txt", "File to write process names to")
	flagThreads   = flag.Uint("threads", 1, "Worker pool thread count per service")
	flagQueue     = flag.Uint("queue", 100, "Worker pool queue size per service")
	flagRetries   = flag.Int("retries", 1, "Max retry attempts per RPC call")
	flagTimeout   = flag.Int("timeout", 1, "Per-call timeout in seconds")
)

var Metafor = cmdbuilder.SpecOption{
	Name:        "metafor",
	Description: "Converts Blueprint spec into Metafor DSL",
	Build:       makeMetaforSpec,
}

func makeMetaforSpec(spec wiring.WiringSpec) ([]string, error) {
	var services []string
	var procNames []string

	collector := jaeger.Collector(spec, "jaeger")

	apply_defaults := func(spec wiring.WiringSpec, service_name string, threadpool_size uint, queue_size uint, retry int, timeout int) string {
		workerpool.Instrument(spec, service_name, threadpool_size, queue_size)
		retries.AddRetriesWithTimeouts(spec, service_name, int64(retry), fmt.Sprintf("%ds", timeout))
		opentelemetry.Instrument(spec, service_name, collector)
		http.Deploy(spec, service_name)
		proc_name := goproc.Deploy(spec, service_name)
		linuxcontainer.Deploy(spec, service_name)
		return proc_name
	}

	server2 := bworkflow.Service[workflow.IfaceServer2](spec, "server2")
	server1 := bworkflow.Service[workflow.IfaceServer1](spec, "server1", "server2")

	proc_name := apply_defaults(spec, server1,
		*flagThreads,
		*flagQueue,
		*flagRetries,
		*flagTimeout,
	)
	procNames = append(procNames, proc_name)
	proc_name = apply_defaults(spec, server2,
		*flagThreads,
		*flagQueue,
		*flagRetries,
		*flagTimeout,
	)
	procNames = append(procNames, proc_name)
	// proc_name = apply_defaults(spec, server2, 8, 8, 8, "550ms")
	// procNames = append(procNames, proc_name)

	services = append(services, server1)
	// services = append(services, server2)

	wlgen := workload.Generator[workloadgen.SimpleWorkload](spec, "wlgen", server1)
	services = append(services, wlgen)

	// Write procNames to file
	if err := writeProcNames(procNames, *procNamesFile); err != nil {
		return nil, err
	}

	return services, nil
}

func writeProcNames(procNames []string, filename string) error {
	content := strings.Join(procNames, "\n")
	if content != "" {
		content += "\n"
	}
	return os.WriteFile(filename, []byte(content), 0644)
}
