package main

import (
	"github.com/blueprint-uservices/bluebell/examples/bbtomf/wiring/specs"
	"github.com/blueprint-uservices/bluebell/plugins/metafor"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/coreplugins/analysis"
	"github.com/blueprint-uservices/blueprint/plugins/cmdbuilder"
)

func main() {
	name := "twoserver"
	specs.ProcessedTraceFile = "ptraces.json"
	cmdbuilder.MakeAndExecuteWithPasses(
		name,
		[]analysis.IRAnalysisPass{metafor.NewMetaforPass(specs.ProcessedTraceFile)},
		specs.Metafor,
	)
	
	metafor.PrintMetaforRep()
}
