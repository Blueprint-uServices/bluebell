package cmd

import (
	"errors"
	"flag"

	"github.com/blueprint-uservices/bluebell/plugins/traces"
)

var file = flag.String("tracefile", "traces.json", "Location of the trace file")
var outputFile = flag.String("outfile", "ptraces.json", "Location of the output processed trace file")

func main() {
	flag.Parse()

	if *file == "" {
		panic(errors.New("no file provided"))
	}

	if *outputFile == "" {
		panic(errors.New("no output file location provided"))
	}

	traces.ProcessTraces(*file, *outputFile)
}
