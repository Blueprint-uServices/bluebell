package main

import (
	"github.com/blueprint-uservices/bluebell/examples/bbel_des/wiring/specs"
	"github.com/blueprint-uservices/blueprint/plugins/cmdbuilder"
)

func main() {
	name := "des_exp_impl"
	cmdbuilder.MakeAndExecute(name, specs.Metafor)

}
