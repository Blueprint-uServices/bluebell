package workflow

import (
	"context"
	"time"
)

type IfaceServer2 interface {
	Insert(ctx context.Context) error
}

type ImplServer2 struct {
}

func NewServer2(ctx context.Context) (IfaceServer1, error) {
	return &ImplServer1{}, nil
}

func (s *ImplServer2) Insert(ctx context.Context) error {
	time.Sleep(5 * time.Millisecond)
	return nil
}
