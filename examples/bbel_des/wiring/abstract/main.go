package main

import (
	"flag"

	"github.com/blueprint-uservices/bluebell/examples/bbel_des/wiring/specs"
	"github.com/blueprint-uservices/bluebell/plugins/metafor"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/coreplugins/analysis"
	"github.com/blueprint-uservices/blueprint/plugins/cmdbuilder"
)

var traceFile = flag.String("t", "", "Location of the trace file")

func main() {
	name := "des_exp"
	flag.Parse()
	if *traceFile == "" {
		panic("No trace file provided, cannot build abstract topology!")
	}
	pass, err := metafor.NewServiceTopologyPass(*traceFile, metafor.DES)
	if err != nil {
		panic(err)
	}
	cmdbuilder.MakeAndExecuteWithPasses(
		name,
		[]analysis.IRAnalysisPass{pass},
		specs.Metafor,
	)
	pass.PrintServiceTopology()
}
