package workloadgen

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"log"
	"os"
	"sync"
	"time"

	"github.com/blueprint-uservices/bluebell/examples/bbtomf/workflow"
)

var requestRate = flag.Int("rr", 20, "number of requests to send per second")
var statsFile = flag.String("stats", "workload_stats.json", "file to write stats to")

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
		// "IfaceServer2": {
		// 	"Insert": 0,
		// },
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

// workloadGen implementation
type workloadGen struct {
	SimpleWorkload
	requestRate int
	server1     workflow.IfaceServer1
	// server2     workflow.IfaceServer2
	// stats     *RequestStats
	// statsFile string
}

// func NewSimpleWorkload(ctx context.Context, s1 workflow.IfaceServer1, s2 workflow.IfaceServer2) (SimpleWorkload, error) {
func NewSimpleWorkload(ctx context.Context, s1 workflow.IfaceServer1) (SimpleWorkload, error) {
	return &workloadGen{
		server1: s1,
		// server2:     s2,
		requestRate: *requestRate,
		// stats:       NewRequestStats(),
		// statsFile:   *statsFile,
	}, nil
}

// func (s *workloadGen) Run(ctx context.Context) error {
// 	ticker := time.NewTicker(1 * time.Second)
// 	for {
// 		select {
// 		case <-ctx.Done():
// 			return nil
// 		case t := <-ticker.C:
// 			fmt.Println("Tick at", t)

// 			// Reset stats for this second
// 			// s.stats.Reset()

// 			var wg sync.WaitGroup
// 			errChan := make(chan error, s.requestRate)
// 			startGun := make(chan struct{})
// 			// Launch requestRate number of parallel requests
// 			for i := 0; i < s.requestRate; i++ {
// 				wg.Add(1)
// 				go func(reqNum int) {
// 					defer wg.Done()
// 					<-startGun // block until all goroutines are ready
// 					if err := s.Foo(ctx); err != nil {
// 						fmt.Printf("Request %d failed: %v\n", reqNum, err)
// 						errChan <- err
// 					}
// 				}(i)
// 			}
// 			close(startGun) // release all goroutines at once
// 			// Wait for all requests to complete
// 			wg.Wait()
// 			close(errChan)

// 			// Print stats for this second
// 			// statsJSON := s.stats.ToJSON()
// 			// fmt.Printf("Stats for this second: %s\n", statsJSON)

// 			// Write stats to file (overwrite)
// 			// if err := s.stats.WriteToFile(s.statsFile); err != nil {
// 			// 	fmt.Printf("Failed to write stats to file: %v\n", err)
// 			// }

//				// Check if any errors occurred
//				for err := range errChan {
//					if err != nil {
//						return err
//					}
//				}
//			}
//		}
//	}
func (s *workloadGen) Run(ctx context.Context) error {
	workloadStart := time.Now()
	for {
		secondStart := time.Now()

		for i := 0; i < s.requestRate; i++ {
			target := secondStart.Add(
				time.Duration(i) * time.Second / time.Duration(s.requestRate),
			)

			select {
			case <-ctx.Done():
				return nil
			case <-time.After(time.Until(target)):
				go func() {
					reqStart := time.Now()

					err := s.Foo(ctx)

					latencyMs := time.Since(reqStart).Seconds() * 1000

					log.Printf(
						"LATENCY: elapsed=%.3f latency_ms=%.3f success=%t",
						time.Since(workloadStart).Seconds(),
						latencyMs,
						err == nil,
					)

					if err != nil {
						fmt.Printf("request failed: %v\n", err)
					}
				}()
			}
		}
	}
}

func (s *workloadGen) Foo(ctx context.Context) error {
	// Server1 operations
	err := s.server1.Insert(ctx)
	if err != nil {
		fmt.Println("Failed to insert")
	}
	//  else {
	// 	s.stats.Increment("IfaceServer1", "Insert")
	// }

	// err = s.server1.Get(ctx)
	// if err != nil {
	// 	fmt.Println("Failed to get")
	// } else {
	// 	s.stats.Increment("IfaceServer1", "Get")
	// }
	// err = s.server1.List(ctx)
	// if err != nil {
	// 	fmt.Println("Failed to list")
	// } else {
	// 	s.stats.Increment("IfaceServer1", "List")
	// }
	// err = s.server1.Put(ctx)
	// if err != nil {
	// 	fmt.Println("Failed to put")
	// } else {
	// 	s.stats.Increment("IfaceServer1", "Put")
	// }
	// Server2 operations
	// err = s.server2.Insert(ctx)
	// if err != nil {
	// 	fmt.Println(err)
	// 	fmt.Println("Failed to insert server2")
	// } else {
	// 	s.stats.Increment("IfaceServer2", "Insert")
	// }
	// err = s.server2.Get2(ctx)
	// if err != nil {
	// 	fmt.Println("Failed to get2")
	// } else {
	// 	s.stats.Increment("IfaceServer2", "Get2")
	// }
	// err = s.server2.List2(ctx)
	// if err != nil {
	// 	fmt.Println("Failed to list2")
	// } else {
	// 	s.stats.Increment("IfaceServer2", "List2")
	// }
	return nil
}

func (s *workloadGen) ImplementsSimpleWorkload(context.Context) error {
	return nil
}
