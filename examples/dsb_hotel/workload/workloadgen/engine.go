package workloadgen

import (
	"context"
	"fmt"
	"log"
	"os"
	"sort"
	"strings"
	"sync"
	"time"

	"golang.org/x/exp/rand"
)

type Stat struct {
	Start    int64
	Duration int64
	IsError  bool
}

type RequestFunction func(context.Context) Stat

type Engine struct {
	Stats    []Stat
	OutFile  string
	Tput     int64
	Duration time.Duration
	Ramp     time.Duration // warm-up period; stats from it are discarded
	Wrk      *Workload
}

type ApiInfo struct {
	Name       string
	Fn         RequestFunction
	Proportion int
}

type Workload struct {
	ApiInfos []ApiInfo
}

func NewWorkload() *Workload {
	w := &Workload{}
	return w
}

func (w *Workload) AddAPI(name string, fn RequestFunction, proportion int) error {
	info := ApiInfo{Name: name, Fn: fn, Proportion: proportion}
	w.ApiInfos = append(w.ApiInfos, info)
	return nil
}

func NewEngine(outfile string, tput int64, duration string, w *Workload) (*Engine, error) {
	dur, err := time.ParseDuration(duration)
	if err != nil {
		return nil, err
	}
	return &Engine{OutFile: outfile, Tput: tput, Duration: dur, Ramp: 5 * time.Second, Wrk: w}, nil
}

// init_prop_map: fail loudly instead of nil-func panics if proportions != 100
func (e *Engine) init_prop_map() (map[int]RequestFunction, error) {
	sort.Slice(e.Wrk.ApiInfos, func(i, j int) bool { return e.Wrk.ApiInfos[i].Proportion > e.Wrk.ApiInfos[j].Proportion })
	m := make(map[int]RequestFunction)
	idx := 0
	for _, api := range e.Wrk.ApiInfos {
		for i := 0; i < api.Proportion; i++ {
			m[idx] = api.Fn
			idx++
		}
	}
	if idx != 100 {
		return nil, fmt.Errorf("API proportions must sum to 100, got %d", idx)
	}
	return m, nil
}

func (e *Engine) RunOpenLoop(ctx context.Context) {
	prop_map, err := e.init_prop_map()
	if err != nil {
		log.Fatal(err)
	}
	log.Println("Target throughput", e.Tput, "ramp", e.Ramp)

	stat_channel := make(chan Stat, e.Tput)
	done := make(chan bool)
	go func() {
		count := 0
		for stat := range stat_channel {
			count++
			if count%1000 == 0 {
				log.Println("Processed", count, "requests")
			}
			e.Stats = append(e.Stats, stat)
		}
		close(done)
	}()

	// current target rate (req/s): linear ramp from 10% to 100%
	rateAt := func(elapsed time.Duration) float64 {
		if e.Ramp <= 0 || elapsed >= e.Ramp {
			return float64(e.Tput)
		}
		frac := 0.1 + 0.9*float64(elapsed)/float64(e.Ramp)
		return float64(e.Tput) * frac
	}

	rng := rand.New(rand.NewSource(uint64(time.Now().UnixNano())))
	var wg sync.WaitGroup
	var launched int64
	start := time.Now()
	rampEnd := start.Add(e.Ramp)
	deadline := start.Add(e.Ramp + e.Duration) // measure for full Duration after ramp
	next := start

	for {
		now := time.Now()
		if now.After(deadline) {
			break
		}
		if d := next.Sub(now); d > 0 {
			time.Sleep(d)
		} else if d < -100*time.Millisecond {
			next = now // fell behind: drop the backlog instead of bursting
		}
		fn := prop_map[rng.Intn(100)]
		measured := !time.Now().Before(rampEnd) // only record post-ramp requests
		launched++
		wg.Add(1)
		go func() {
			defer wg.Done()
			stat := fn(ctx)
			if measured {
				stat_channel <- stat
			}
		}()
		// exponential inter-arrival => Poisson process at the current rate
		gap := rng.ExpFloat64() / rateAt(time.Since(start))
		next = next.Add(time.Duration(gap * float64(time.Second)))
	}

	wg.Wait()
	log.Println("Total launched routines:", launched)
	close(stat_channel)
	<-done
	log.Println("Finished all requests")
}

func (e *Engine) PrintStats() error {
	var num_errors int64
	var num_reqs int64
	var sum_durations int64
	stat_strings := []string{}
	for _, stat := range e.Stats {
		num_reqs += 1
		if stat.IsError {
			num_errors += 1
		}
		sum_durations += stat.Duration
		stat_strings = append(stat_strings, fmt.Sprintf("%d,%d,%t", stat.Start, stat.Duration, stat.IsError))
	}

	fmt.Println("Total Number of Requests:", num_reqs)
	fmt.Println("Successful Requests:", num_reqs-num_errors)
	fmt.Println("Error Responses:", num_errors)
	fmt.Println("Average Latency:", float64(sum_durations)/float64(num_reqs))
	// Write to file
	header := "Start,Duration,IsError\n"
	data := header + strings.Join(stat_strings, "\n")
	f, err := os.OpenFile(e.OutFile, os.O_RDWR|os.O_CREATE|os.O_TRUNC, 0755)
	if err != nil {
		return err
	}
	defer f.Close()
	_, err = f.WriteString(data)
	if err != nil {
		return err
	}
	return nil
}
