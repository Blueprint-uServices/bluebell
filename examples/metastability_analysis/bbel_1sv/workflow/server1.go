package workflow

import (
	"context"
	"time"
)

type IfaceServer1 interface {
	Insert(ctx context.Context) error
}

type ImplServer1 struct {
}

func NewServer1(ctx context.Context) (IfaceServer1, error) {
	return &ImplServer1{}, nil
}

func (s *ImplServer1) Insert(ctx context.Context) error {
	time.Sleep(10 * time.Millisecond)
	return nil
}
