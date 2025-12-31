package main

import (
	"github.com/blueprint-uservices/bluebell/examples/bbtomf/wiring/specs"
	"github.com/blueprint-uservices/bluebell/plugins/metafor"
	"github.com/blueprint-uservices/blueprint/plugins/cmdbuilder"
)

func main() {
	name := "twoserver"
	specs.ProcessedTraceFile = "ptraces.json"
	cmdbuilder.MakeAndExecute(
		name,
		specs.Metafor,
	)
	

	metafor.PrintMetaforRep()
}
