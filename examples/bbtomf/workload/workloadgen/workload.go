package workloadgen

import (
	"context"
	"fmt"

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

	server1 workflow.IfaceServer1
}

func NewSimpleWorkload(ctx context.Context, _server1 workflow.IfaceServer1) (SimpleWorkload, error) {
	return &workloadGen{server1: _server1}, nil
}

func (s *workloadGen) Run(ctx context.Context) error {
	err := s.server1.Insert(ctx)
	if err != nil {
		fmt.Println("Failed to insert")
		return err
	}
	return nil
}

func (s *workloadGen) ImplementsSimpleWorkload(context.Context) error {
	return nil
}
