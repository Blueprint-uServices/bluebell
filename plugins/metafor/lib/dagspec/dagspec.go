//Refactored with Claude

// Package dagspec resolves a config.MetaforConfig into the flat, template-ready
// shape needed by any discrete-event-simulation-style generator (DES, Koopman).
//
// The des and koopman spec generators both walk the same server/API graph and
// produce the same NodeConfig/Source data; the only place they diverge is in
// which Python they render around that data (koopman appends a Training
// section, des does not). Keeping the graph-resolution logic here means that
// divergence lives purely in each package's own template, rather than in two
// copies of this file drifting apart over time.
package dagspec

import (
	"encoding/json"
	"sort"

	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/config"
)

// NodeArgs holds the fully-resolved, template-ready data for a single DAG
// node. All derived values (max timeout/retry across APIs, resolved
// downstream node IDs, processing rate) are computed once in Go, so the
// consuming template only ever does straight field substitution.
type NodeArgs struct {
	NodeID         int
	Threads        uint
	Timeout        int
	MaxRetries     int
	QueueSize      uint
	ProcessingRate float64
	// ServiceRate is the per-thread service rate (1 / mean exclusive handler
	// time) used for the DES service distribution. It is traffic-weighted over
	// the server's APIs. When the trace carries no service times it falls back
	// to ProcessingRate, i.e. the previous behaviour.
	ServiceRate float64
	// DownstreamIDs is pre-rendered as a Python list literal, e.g. "[2, 3]"
	DownstreamIDs string
	NodeName      string //Added node name for traceability
}

// SpecArgs is the top-level struct passed to a DES-family template.
type SpecArgs struct {
	Nodes []NodeArgs

	// Source fields, copied through as-is (config already has the right shape)
	// SourceArrivalRate is the traced entry-API rate (req/s). The DES treats it as
	// the peak workload x_max.
	SourceArrivalRate float64
	// MaxQueueSize is the largest queue size over all nodes. The discretised
	// state space used for Koopman training has to cover it.
	MaxQueueSize  uint
	SourceTimeout uint
	SourceRetry   int
}

// BuildSpecArgs walks the raw config and produces a flat, already-resolved
// struct for a des- or koopman-family template to consume.
func BuildSpecArgs(cfg *config.MetaforConfig) *SpecArgs {
	// Build name -> 1-based node_id map first, since downstream resolution
	// needs to see every server regardless of iteration order.
	nodeIndex := make(map[string]int, len(cfg.Servers))

	for i, s := range cfg.Servers {
		nodeIndex[s.Name] = i + 1
	}
	nodes := make([]NodeArgs, 0, len(cfg.Servers))
	var maxQueue uint
	for i, s := range cfg.Servers {
		maxTimeout := 0
		maxRetry := 0
		var processingRate float64
		first := true
		// Traffic-weighted mean exclusive service time over the server's APIs.
		var weightSum, timeSum float64

		seenDownstream := make(map[int]bool)
		var downstreamIDs []int

		// Go randomises map iteration order, so walk the APIs in sorted order:
		// the chosen processing rate must not change from run to run.
		apiNames := make([]string, 0, len(s.APIs))
		for name := range s.APIs {
			apiNames = append(apiNames, name)
		}
		sort.Strings(apiNames)

		for _, apiName := range apiNames {
			api := s.APIs[apiName]
			if first {
				processingRate = api.ProcessingRate
				first = false
			}
			if api.ServiceTime > 0 && api.ProcessingRate > 0 {
				weightSum += api.ProcessingRate
				timeSum += api.ProcessingRate * api.ServiceTime
			}
			if api.Timeout > maxTimeout {
				maxTimeout = api.Timeout
			}
			if api.Retry > maxRetry {
				maxRetry = api.Retry
			}
			for _, ds := range api.DownstreamServices {

				if id, ok := nodeIndex[ds.Target]; ok && !seenDownstream[id] {
					seenDownstream[id] = true
					downstreamIDs = append(downstreamIDs, id)
				}
			}
		}

		// Deterministic ordering, independent of map iteration order.
		downstreamIDs = sort.IntSlice(downstreamIDs)

		serviceRate := processingRate
		if weightSum > 0 && timeSum > 0 {
			serviceRate = weightSum / timeSum
		}
		if q := s.QueueSize; q > maxQueue {
			maxQueue = q
		}

		nodes = append(nodes, NodeArgs{
			NodeID:         i + 1,
			Threads:        s.ThreadPool,
			Timeout:        maxTimeout,
			MaxRetries:     maxRetry,
			QueueSize:      s.QueueSize,
			ProcessingRate: processingRate,
			ServiceRate:    serviceRate,
			DownstreamIDs:  renderIntList(downstreamIDs),
			NodeName:       s.Name,
		})
	}

	return &SpecArgs{
		Nodes:             nodes,
		SourceArrivalRate: cfg.Source.ArrivalRate,
		MaxQueueSize:      maxQueue,
		SourceTimeout:     cfg.Source.Timeout,
		SourceRetry:       cfg.Source.Retry,
	}
}

// renderIntList renders a slice of ints as a Python list literal string,
// e.g. []int{2, 3} -> "[2, 3]".
func renderIntList(ids []int) string {
	if ids != nil {
		b, _ := json.Marshal(ids)
		return string(b)
	} else {
		return "[]"
	}
}
