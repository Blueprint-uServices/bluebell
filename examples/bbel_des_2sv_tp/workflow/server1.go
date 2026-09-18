package workflow

import (
	"context"
)

type blob struct {
	data [1024]byte
}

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
	for i := 0; i < 10; i++ {
			slice := make([]*blob, 0)
			for j := 0; j < 100; j++ {
				slice = append(slice, &blob{})
			}
	}
	return s.s2.Insert(ctx)
}
