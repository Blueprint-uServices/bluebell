package workflow

import (
	"context"
	"time"
)

type IfaceServer1 interface {
	Insert(ctx context.Context) error
}

type ImplServer1 struct {
	s2 IfaceServer2
}

func NewServer1(ctx context.Context, server2 IfaceServer2) (IfaceServer1, error) {
	return &ImplServer1{
		s2: server2,
	}, nil
}

func (s *ImplServer1) Insert(ctx context.Context) error {
	return s.s2.Insert(ctx)
}
