package main

import (
	"github.com/bluebell/examples/dsb_hotel/wiring/specs"
	"github.com/blueprint-uservices/bluebell/plugins/metafor"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/coreplugins/analysis"
	"github.com/blueprint-uservices/blueprint/plugins/cmdbuilder"
	"github.com/blueprint-uservices/blueprint/plugins/workflow/workflowspec"
)

func main() {
	workflowspec.AddModule("github.com/blueprint-uservices/blueprint/examples/dsb_hotel/workflow")

	name := "dsb_hotel"
	traceFile := "ptraces.json"
	kinds, err := metafor.ModelKindsFromEnv("METAFOR_MODELS", metafor.DES)
	if err != nil {
		panic(err)
	}
	pass, err := metafor.NewServiceTopologyPass(traceFile, kinds...)
	if err != nil {
		panic(err)
	}
	pass.WithOmitUntracedAPIs(true) // omit instead of panic
	pass.WithEntryService("FrontEndService", "UserHandler")
	cmdbuilder.MakeAndExecuteWithPasses(
		name,
		[]analysis.IRAnalysisPass{pass},
		specs.Metastability,
	)
	pass.PrintServiceTopology()
}
