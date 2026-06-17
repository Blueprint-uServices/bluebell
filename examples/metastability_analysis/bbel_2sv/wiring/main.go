package main

import (
	"github.com/blueprint-uservices/bluebell/examples/metastability_analysis/bbel_1sv/wiring/specs"
	"github.com/blueprint-uservices/bluebell/plugins/metafor"
	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/config"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/coreplugins/analysis"
	"github.com/blueprint-uservices/blueprint/plugins/cmdbuilder"
)

func main() {
	name := "twoserver"
	processedTraceFile := "ptraces.json"
	source := config.Source{
		Name:        "S1",
		Target:      "IfaceServer1",
		API:         "Insert",
		ArrivalRate: 100,
		Timeout:     0,
		Retry:       0,
	}
	cmdbuilder.MakeAndExecuteWithPasses(
		name,
		[]analysis.IRAnalysisPass{metafor.NewMetaforPass(processedTraceFile, source)},
		specs.Metafor,
	)
	metafor.PrintMetaforRep()
}
