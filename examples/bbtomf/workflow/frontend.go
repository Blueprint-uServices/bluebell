package workflow

import (
	"context"
	"fmt"
)

type Frontend interface {
	Foo(ctx context.Context) error
}

type ImplFrontend struct {
	server2 IfaceServer2
	server1 IfaceServer1
}

func NewFrontend(ctx context.Context, server1 IfaceServer1, server2 IfaceServer2) (Frontend, error) {
	return &ImplFrontend{
		server2: server2,
		server1: server1,
	}, nil
}

func (s *ImplFrontend) Foo(ctx context.Context) error {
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
	err = s.server2.Insert2(ctx)
	if err != nil {
		fmt.Println("Failed to insert")
		return err
	}
	err = s.server2.Get2(ctx)
	if err != nil {
		fmt.Println("Failed to get")
		return err
	}
	err = s.server2.List2(ctx)
	if err != nil {
		fmt.Println("Failed to list")
		return err
	}
	return nil
}
