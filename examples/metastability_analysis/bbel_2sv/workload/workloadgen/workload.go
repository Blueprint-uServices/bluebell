package workloadgen

import (
	"context"
	"flag"
	"log"
	"math/rand"
	"time"

	"github.com/blueprint-uservices/bluebell/examples/metastability_analysis/bbel_1sv/workflow"
)

var (
	requestRate = flag.Int("rr", 20, "number of requests to send per second")
	retries     = flag.Int("wretries", 3, "number of attempts for each request (including initial)")
	timeoutStr  = flag.String("wtimeout", "2s", "per-request timeout (e.g., 5s, 500ms)")
)

// SimpleWorkload interface, required by the Blueprint compiler.
type SimpleWorkload interface {
	ImplementsSimpleWorkload(context.Context) error
}

type workloadGen struct {
	requestRate int
	retries     int
	timeout     time.Duration
	server1     workflow.IfaceServer1
}

func NewSimpleWorkload(ctx context.Context, s1 workflow.IfaceServer1) (SimpleWorkload, error) {
	timeout, err := time.ParseDuration(*timeoutStr)
	if err != nil {
		return nil, err
	}
	return &workloadGen{
		server1:     s1,
		requestRate: *requestRate,
		retries:     *retries,
		timeout:     timeout,
	}, nil
}

func (s *workloadGen) Run(ctx context.Context) error {
	workloadStart := time.Now()
	rng := rand.New(rand.NewSource(time.Now().UnixNano()))

	for {
		wait := time.Duration(
			rng.ExpFloat64() * float64(time.Second) / float64(s.requestRate),
		)

		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(wait):
			go func() {
				reqStart := time.Now()
				err := s.doInsertWithRetry(ctx)
				log.Printf(
					"LATENCY: elapsed=%.3f latency_ms=%d success=%t",
					time.Since(workloadStart).Seconds(),
					time.Since(reqStart).Milliseconds(),
					err == nil,
				)
			}()
		}
	}
}

// doInsertWithRetry calls Insert up to retries times, with per-attempt timeout.
func (s *workloadGen) doInsertWithRetry(parentCtx context.Context) error {
	var lastErr error
	for attempt := 1; attempt <= s.retries; attempt++ {
		ctx, cancel := context.WithTimeout(parentCtx, s.timeout)
		err := s.server1.Insert(ctx)
		cancel()

		if err == nil {
			return nil
		}
		lastErr = err

		log.Printf("Insert attempt %d/%d failed: %v", attempt, s.retries, err)

		if attempt < s.retries {
			backoff := time.Duration(1<<uint(attempt)) * time.Millisecond
			jitter := time.Duration(rand.Int63n(int64(backoff / 2)))
			wait := backoff + jitter

			select {
			case <-parentCtx.Done():
				return parentCtx.Err()
			case <-time.After(wait):
				// continue
			}
		}
	}
	return lastErr
}

// ImplementsSimpleWorkload is a marker required by the interface.
func (s *workloadGen) ImplementsSimpleWorkload(context.Context) error {
	return nil
}
