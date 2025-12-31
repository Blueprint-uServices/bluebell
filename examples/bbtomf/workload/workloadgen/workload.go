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
	server2 workflow.IfaceServer2
}

func NewSimpleWorkload(ctx context.Context, _server1 workflow.IfaceServer1, _server2 workflow.IfaceServer2) (SimpleWorkload, error) {
	return &workloadGen{server1: _server1, server2: _server2}, nil
}

func (s *workloadGen) Run(ctx context.Context) error {
	fmt.Println("Running server1's functions")
	err := s.server1.Insert(ctx)
	if err != nil {
		fmt.Println("Failed to insert")
		return err
	}
	err = s.server1.Get(ctx)
	if err != nil {
		fmt.Println("Failed to get")
		return err
	}
	err = s.server1.List(ctx)
	if err != nil {
		fmt.Println("Failed to list")
		return err
	}
	err = s.server1.Put(ctx)
	if err != nil {
		fmt.Println("Failed to put")
		return err
	}
	fmt.Println("Running server2's functions")
	err = s.server2.Insert(ctx)
	if err != nil {
		fmt.Println("Failed to insert")
		return err
	}
	err = s.server2.Get(ctx)
	if err != nil {
		fmt.Println("Failed to get")
		return err
	}
	err = s.server2.List(ctx)
	if err != nil {
		fmt.Println("Failed to list")
		return err
	}
	return nil
}

func (s *workloadGen) ImplementsSimpleWorkload(context.Context) error {
	return nil
}
