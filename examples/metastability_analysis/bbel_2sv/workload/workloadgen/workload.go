package workloadgen

import (
	"context"
	"flag"
	"time"

	"github.com/blueprint-uservices/bluebell/examples/bbel_des/workflow"
	"github.com/blueprint-uservices/blueprint/runtime/core/workload"
)

// Workload specific flags
var outfile = flag.String("outfile", "stats.csv", "Outfile where individual request information will be stored")
var duration = flag.String("duration", "1m", "Duration for which the workload should be run")
var tput = flag.Int64("tput", 1000, "Desired throughput")

type ComplexWorkload interface {
	ImplementsComplexWorkload(ctx context.Context) error
}

type complexWldGen struct {
	ComplexWorkload

	server1 workflow.IfaceServer1
}

func NewComplexWorkload(ctx context.Context, s workflow.IfaceServer1) (ComplexWorkload, error) {
	w := &complexWldGen{server1: s}
	return w, nil
}

type FnType func() error

func statWrapper(fn FnType) workload.Stat {
	start := time.Now()
	err := fn()
	duration := time.Since(start)
	s := workload.Stat{}
	s.Start = start.UnixNano()
	s.Duration = duration.Nanoseconds()
	s.IsError = (err != nil)
	return s
}

func (w *complexWldGen) RunInsertHandler(ctx context.Context) workload.Stat {
	return statWrapper(func() error {
		err := w.server1.Insert(ctx)
		return err
	})
}

func (w *complexWldGen) Run(ctx context.Context) error {
	wrk := workload.NewWorkload()
	wrk.AddAPI("InsertHandler", w.RunInsertHandler, 100)
	// Initialize the engine
	engine, err := workload.NewEngine(*outfile, *tput, *duration, wrk)
	if err != nil {
		return err
	}
	// Run the workload
	engine.RunOpenLoop(ctx)
	// Print statistics from the workload
	//temporary fix for https://github.com/Blueprint-uServices/blueprint/issues/209
	time.Sleep(5 * time.Second)
	return engine.PrintStats()
}

func (w *complexWldGen) ImplementsComplexWorkload(context.Context) error {
	return nil
}
