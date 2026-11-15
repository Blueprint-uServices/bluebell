package main

import (
	"github.com/blueprint-uservices/bluebell/examples/bbel_des/wiring/specs"
	"github.com/blueprint-uservices/bluebell/plugins/metafor"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/coreplugins/analysis"
	"github.com/blueprint-uservices/blueprint/plugins/cmdbuilder"
)

func main() {

	traceFile := "ptraces.json"
	//Uncomment if you want to use the sample ptraces file for tests
	// traceFile :="ptraces.sample.json"
	name := "des_exp"

	kinds, err := metafor.ModelKindsFromEnv("METAFOR_MODELS", metafor.DES)

	if err != nil {

		panic(err)

	}

	pass, err := metafor.NewServiceTopologyPass(traceFile, kinds...)

	if err != nil {

		panic(err)

	}
	pass.WithEntryService("IfaceServer1","Insert")

	cmdbuilder.MakeAndExecuteWithPasses(
		name,
		[]analysis.IRAnalysisPass{pass},
		specs.Metafor,
	)
	pass.PrintServiceTopology()
}
