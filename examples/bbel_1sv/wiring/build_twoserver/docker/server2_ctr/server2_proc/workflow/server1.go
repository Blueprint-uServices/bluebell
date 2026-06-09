package workflow

import (
	"context"
	"fmt"
	"time"
)

type IfaceServer1 interface {
	// Get(ctx context.Context) error
	// Put(ctx context.Context) error
	// List(ctx context.Context) error
	Insert(ctx context.Context) error
}

type ImplServer1 struct {
	server2 IfaceServer2
}

func NewServer1(ctx context.Context, server2 IfaceServer2) (IfaceServer1, error) {
	return &ImplServer1{
		server2: server2,
	}, nil
}

// func (s *ImplServer1) Get(ctx context.Context) error {
// 	fmt.Println("Get called on server1")
// 	time.Sleep(100 * time.Millisecond)
// 	return nil
// }

// func (s *ImplServer1) Put(ctx context.Context) error {
// 	fmt.Println("Put called on server1")
// 	time.Sleep(50 * time.Millisecond)
// 	return nil
// }

// func (s *ImplServer1) List(ctx context.Context) error {
// 	fmt.Println("List called on server1")
// 	time.Sleep(500 * time.Millisecond)
// 	go s.server2.Get2(ctx)
// 	return nil
// }

func (s *ImplServer1) Insert(ctx context.Context) error {
	fmt.Println("Insert called on server1")
	time.Sleep(100 * time.Millisecond)
	if err := s.server2.Insert(ctx); err != nil {
		return err
	}
	return nil
}
