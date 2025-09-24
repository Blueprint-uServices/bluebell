package main

import (
	"github.com/blueprint-uservices/bluebell/examples/dsl150/wiring/specs"
	"github.com/blueprint-uservices/blueprint/plugins/cmdbuilder"
)

func main() {
	name := "dsl150service"
	cmdbuilder.MakeAndExecute(
		name,
		specs.Default,
	)
}
