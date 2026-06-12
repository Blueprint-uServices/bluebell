package workloadgen

import (
	"context"
	"encoding/json"
	"flag"
	"log"
	"math/rand"
	"os"
	"sync"
	"time"

	"github.com/blueprint-uservices/bluebell/examples/metastability_analysis/bbel_1sv/workflow"
)

var requestRate = flag.Int("rr", 20, "number of requests to send per second")

// The WorkloadGen interface, which the Blueprint compiler will treat as a
// Workflow service
type SimpleWorkload interface {
	ImplementsSimpleWorkload(context.Context) error
}

// RequestStats tracks successful requests per method
type RequestStats struct {
	Stats map[string]map[string]int64 `json:"stats"`
	mu    sync.Mutex
}

func NewRequestStats() *RequestStats {
	return &RequestStats{
		Stats: map[string]map[string]int64{
			"IfaceServer1": {
				"Insert": 0,
			},
			"IfaceServer2": {
				"Insert": 0,
			},
		},
	}
}

func (rs *RequestStats) Increment(service, method string) {
	rs.mu.Lock()
	defer rs.mu.Unlock()

	rs.Stats[service][method]++
}

func (rs *RequestStats) Reset() {
	rs.mu.Lock()
	defer rs.mu.Unlock()

	// Initialize all interface/method combinations to zero
	rs.Stats = map[string]map[string]int64{
		"IfaceServer1": {
			"Insert": 0,
		},
	}
}

func (rs *RequestStats) ToJSON() string {
	rs.mu.Lock()
	defer rs.mu.Unlock()

	data, _ := json.MarshalIndent(rs.Stats, "", "  ")
	return string(data)
}

func (rs *RequestStats) WriteToFile(filename string) error {
	rs.mu.Lock()
	defer rs.mu.Unlock()

	data, err := json.MarshalIndent(rs.Stats, "", "  ")
	if err != nil {
		return err
	}

	err = os.WriteFile(filename, data, 0644)
	return err
}

type workloadGen struct {
	SimpleWorkload
	requestRate int
	server1     workflow.IfaceServer1
}

func NewSimpleWorkload(ctx context.Context, s1 workflow.IfaceServer1) (SimpleWorkload, error) {
	return &workloadGen{
		server1:     s1,
		requestRate: *requestRate,
	}, nil
}
func (s *workloadGen) Run(ctx context.Context) error {
	workloadStart := time.Now()

	rng := rand.New(rand.NewSource(time.Now().UnixNano()))

	for {
		// Exponential inter-arrival time
		wait := time.Duration(
			rng.ExpFloat64() * float64(time.Second) / float64(s.requestRate),
		)

		select {
		case <-ctx.Done():
			return ctx.Err()

		case <-time.After(wait):
			go func() {
				reqStart := time.Now()

				err := s.Foo(ctx)

				log.Printf(
					"LATENCY: elapsed=%.3f latency_ms=%d success=%t",
					time.Since(workloadStart).Seconds(),
					time.Since(reqStart).Milliseconds(),
					(err == nil),
				)
			}()
		}
	}
}

func (s *workloadGen) Foo(ctx context.Context) error {
	return s.server1.Insert(ctx)
}

func (s *workloadGen) ImplementsSimpleWorkload(context.Context) error {
	return nil
}
