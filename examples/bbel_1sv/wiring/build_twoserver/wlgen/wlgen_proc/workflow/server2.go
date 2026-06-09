package workflow

import (
	"context"
	"fmt"
	"time"
)

type IfaceServer2 interface {
	Insert(ctx context.Context) error
	// List2(ctx context.Context) error
	// Get2(ctx context.Context) error
}

type ImplServer2 struct {
}

func NewServer2(ctx context.Context) (IfaceServer2, error) {
	return &ImplServer2{}, nil
}

func (s *ImplServer2) Insert(ctx context.Context) error {
	fmt.Println("Insert called on server2")
	time.Sleep(50 * time.Millisecond)
	return nil
}

// func (s *ImplServer2) List2(ctx context.Context) error {
// 	fmt.Println("List called on server2")
// 	time.Sleep(500 * time.Millisecond)
// 	return nil
// }

// func (s *ImplServer2) Get2(ctx context.Context) error {
// 	fmt.Println("Get called on server2")
// 	time.Sleep(100 * time.Millisecond)
// 	return nil
// }
