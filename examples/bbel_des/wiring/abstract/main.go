package main

import (
	"flag"

	"github.com/blueprint-uservices/bluebell/examples/bbel_des/wiring/specs"
	"github.com/blueprint-uservices/bluebell/plugins/metafor"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/coreplugins/analysis"
	"github.com/blueprint-uservices/blueprint/plugins/cmdbuilder"
)

var traceFile = flag.String("trace", "", "The file path to the trace file")

func main() {
	flag.Parse()
	if *traceFile == "" {
		panic("No trace file provided")
	}
	name := "des_exp"

	pass, err := metafor.NewServiceTopologyPass(*traceFile, metafor.DES)
	if err != nil {
		panic(err)
	}
	pass.WithEntryService("IfaceServer1")

	cmdbuilder.MakeAndExecuteWithPasses(
		name,
		[]analysis.IRAnalysisPass{pass},
		specs.Metafor,
	)
	pass.PrintServiceTopology()
}
