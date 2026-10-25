package traces

import (
	"encoding/json"
	"math"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

// JaegerResponse represents the top-level response structure
type JaegerResponse struct {
	Data   []Trace `json:"data"`
	Total  int     `json:"total"`
	Limit  int     `json:"limit"`
	Offset int     `json:"offset"`
	Errors *string `json:"errors"`
}

// Trace represents a single trace with its spans and processes
type Trace struct {
	TraceID   string             `json:"traceID"`
	Spans     []Span             `json:"spans"`
	Processes map[string]Process `json:"processes"`
	Warnings  *string            `json:"warnings"`
}

// Span represents a single span in the trace
type Span struct {
	TraceID       string      `json:"traceID"`
	SpanID        string      `json:"spanID"`
	Flags         int         `json:"flags"`
	OperationName string      `json:"operationName"`
	References    []Reference `json:"references"`
	StartTime     int64       `json:"startTime"`
	Duration      int64       `json:"duration"`
	Tags          []Tag       `json:"tags"`
	Logs          []Log       `json:"logs"`
	ProcessID     string      `json:"processID"`
	Warnings      []string    `json:"warnings"`
}

// Reference represents a span reference (e.g., CHILD_OF)
type Reference struct {
	RefType string `json:"refType"`
	TraceID string `json:"traceID"`
	SpanID  string `json:"spanID"`
}

// Tag represents a key-value tag on a span
type Tag struct {
	Key   string      `json:"key"`
	Type  string      `json:"type"`
	Value interface{} `json:"value"`
}

// Log represents a log entry in a span
type Log struct {
	Timestamp int64 `json:"timestamp"`
	Fields    []Tag `json:"fields"`
}

// Process represents a process that generated spans
type Process struct {
	ServiceName string `json:"serviceName"`
	Tags        []Tag  `json:"tags"`
}

type OperationStats struct {
	count   int
	minTime int64
	maxTime int64
}

// ServiceTimeFile returns the path of the sidecar file that ProcessTraces
// writes next to its processing-rate file. It holds, per service and method,
// the mean exclusive handler time in seconds.
func ServiceTimeFile(outputFile string) string {
	return strings.TrimSuffix(outputFile, filepath.Ext(outputFile)) + ".service_time.json"
}

type interval struct{ start, end int64 }

// parentSpanID returns the span ID of the CHILD_OF parent of s, or "".
func parentSpanID(s Span) string {
	for _, r := range s.References {
		if r.RefType == "CHILD_OF" {
			return r.SpanID
		}
	}
	return ""
}

// unionLength returns the total length covered by the intervals, counting
// overlapping stretches (parallel downstream calls) only once.
func unionLength(iv []interval) int64 {
	if len(iv) == 0 {
		return 0
	}
	sort.Slice(iv, func(i, j int) bool { return iv[i].start < iv[j].start })
	var total int64
	cur := iv[0]
	for _, x := range iv[1:] {
		if x.start <= cur.end {
			cur.end = max(cur.end, x.end)
			continue
		}
		total += cur.end - cur.start
		cur = x
	}
	return total + cur.end - cur.start
}

// computeServiceTimes estimates, for every service method, the mean time a
// handler spends on its own work per request: the Server_ span duration minus
// the time covered by the outgoing Client_ calls made while handling it.
//
// This is the per-thread service time the simulator needs. The simulator
// models the downstream wait itself (a thread stays busy while it waits), so
// downstream time must not be double counted here. Overlapping parallel calls
// are merged before subtracting. The mean is trimmed at the 95th percentile so
// a few very slow spans (queueing, GC pauses) do not dominate it.
func computeServiceTimes(data JaegerResponse) map[string]map[string]float64 {
	samples := make(map[string]map[string][]float64)

	for _, trace := range data.Data {
		byID := make(map[string]*Span, len(trace.Spans))
		for i := range trace.Spans {
			byID[trace.Spans[i].SpanID] = &trace.Spans[i]
		}
		isServer := func(s *Span) bool {
			return !strings.Contains(s.OperationName, "Client_") &&
				strings.Contains(s.OperationName, "Server_")
		}

		// Outgoing-call intervals, attributed to the nearest Server_ ancestor.
		calls := make(map[string][]interval)
		for i := range trace.Spans {
			c := &trace.Spans[i]
			if !strings.Contains(c.OperationName, "Client_") {
				continue
			}
			pid := parentSpanID(*c)
			for hops := 0; pid != "" && hops < 64; hops++ {
				p, ok := byID[pid]
				if !ok {
					break
				}
				if isServer(p) {
					calls[p.SpanID] = append(calls[p.SpanID],
						interval{c.StartTime, c.StartTime + c.Duration})
					break
				}
				pid = parentSpanID(*p)
			}
		}

		for i := range trace.Spans {
			s := &trace.Spans[i]
			if !isServer(s) {
				continue
			}
			parts := strings.SplitN(s.OperationName, "Server_", 2)
			if len(parts) != 2 {
				continue
			}

			var clipped []interval
			for _, x := range calls[s.SpanID] {
				st, en := max(x.start, s.StartTime), min(x.end, s.StartTime+s.Duration)
				if en > st {
					clipped = append(clipped, interval{st, en})
				}
			}
			excl := s.Duration - unionLength(clipped)
			if excl <= 0 {
				continue
			}

			if samples[parts[0]] == nil {
				samples[parts[0]] = make(map[string][]float64)
			}
			samples[parts[0]][parts[1]] = append(samples[parts[0]][parts[1]], float64(excl)/1_000_000.0)
		}
	}

	out := make(map[string]map[string]float64, len(samples))
	for iface, methods := range samples {
		out[iface] = make(map[string]float64, len(methods))
		for method, v := range methods {
			sort.Float64s(v)
			keep := max(1, int(float64(len(v))*0.95))
			var sum float64
			for _, x := range v[:keep] {
				sum += x
			}
			out[iface][method] = sum / float64(keep)
		}
	}
	return out
}

func readJsonIntoTraceStruct(file string) (JaegerResponse, error) {
	b, err := os.ReadFile(file)
	if err != nil {
		return JaegerResponse{}, err
	}

	var data JaegerResponse
	err = json.Unmarshal(b, &data)
	if err != nil {
		return JaegerResponse{}, err
	}

	return data, nil
}

func WriteMapIntoFile(file string, data map[string]map[string]float64) error {
	b, err := json.Marshal(data)
	if err != nil {
		return err
	}

	return os.WriteFile(file, b, 0644)
}

func ProcessTraces(file, outputFile string) {
	jsonData, err := readJsonIntoTraceStruct(file)
	if err != nil {
		panic(err)
	}

	// Benchmark window determined from client spans.
	benchmarkStart := int64(math.MaxInt64)
	benchmarkEnd := int64(0)

	for _, trace := range jsonData.Data {
		for _, span := range trace.Spans {
			if !strings.Contains(span.OperationName, "Client_") {
				continue
			}

			if span.StartTime < benchmarkStart {
				benchmarkStart = span.StartTime
			}

			if span.StartTime > benchmarkEnd {
				benchmarkEnd = span.StartTime
			}
		}
	}

	if benchmarkEnd <= benchmarkStart {
		panic("invalid benchmark window")
	}

	// Count completed server requests.
	operationStats := make(map[string]map[string]int)

	for _, trace := range jsonData.Data {
		for _, span := range trace.Spans {

			// Only server spans represent completed work.
			if strings.Contains(span.OperationName, "Client_") {
				continue
			}

			parts := strings.SplitN(span.OperationName, "Server_", 2)
			if len(parts) != 2 {
				continue
			}

			iface := parts[0]
			method := parts[1]

			if operationStats[iface] == nil {
				operationStats[iface] = make(map[string]int)
			}

			operationStats[iface][method]++
		}
	}

	processingRateDataProcessed := make(map[string]map[string]float64)

	benchmarkSeconds :=
		float64(benchmarkEnd-benchmarkStart) / 1_000_000.0

	for iface, methods := range operationStats {
		if processingRateDataProcessed[iface] == nil {
			processingRateDataProcessed[iface] = make(map[string]float64)
		}

		for method, count := range methods {
			processingRateDataProcessed[iface][method] =
				float64(count) / benchmarkSeconds
		}
	}

	if err := WriteMapIntoFile(outputFile, processingRateDataProcessed); err != nil {
		panic(err)
	}

	// Sidecar with the mean exclusive handler time (seconds) per method.
	if err := WriteMapIntoFile(ServiceTimeFile(outputFile), computeServiceTimes(jsonData)); err != nil {
		panic(err)
	}
}
