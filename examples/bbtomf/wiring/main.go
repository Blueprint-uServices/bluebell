package main

import (
	"github.com/blueprint-uservices/bluebell/examples/bbtomf/wiring/specs"
	"github.com/blueprint-uservices/blueprint/plugins/cmdbuilder"
)

func main() {
	name := "twoserver"
	cmdbuilder.MakeAndExecute(
		name,
		specs.Metafor,
	)
}
