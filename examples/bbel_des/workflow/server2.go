package workflow

import (
	"context"
)

type IfaceServer2 interface {
	Insert(ctx context.Context) error
}

type ImplServer2 struct {
}

func NewServer2(ctx context.Context) (IfaceServer2, error) {
	return &ImplServer2{}, nil
}

func (s *ImplServer2) Insert(ctx context.Context) error {
	for i := 0; i < 10; i++ {
		slice := make([]*blob, 0)
		for j := 0; j < 10000; j++ {
			slice = append(slice, &blob{})
		}
	}
	return nil
}
