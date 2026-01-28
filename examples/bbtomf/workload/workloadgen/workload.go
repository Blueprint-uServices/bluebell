package workloadgen

import (
	"context"

	"github.com/blueprint-uservices/bluebell/examples/bbtomf/workflow"
)

// The WorkloadGen interface, which the Blueprint compiler will treat as a
// Workflow service
type SimpleWorkload interface {
	ImplementsSimpleWorkload(context.Context) error
}

// workloadGen implementation
type workloadGen struct {
	SimpleWorkload

	fe workflow.Frontend
}

func NewSimpleWorkload(ctx context.Context, fe workflow.Frontend) (SimpleWorkload, error) {
	return &workloadGen{fe: fe}, nil
}

func (s *workloadGen) Run(ctx context.Context) error {
	return s.fe.Foo(ctx)
}

func (s *workloadGen) ImplementsSimpleWorkload(context.Context) error {
	return nil
}
