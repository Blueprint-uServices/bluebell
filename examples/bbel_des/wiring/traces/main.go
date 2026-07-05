package main

import (
	"encoding/json"
	"errors"
	"flag"
	"math"
	"os"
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

var file = flag.String("f", "", "The location of the trace file to be processed")
var outputFile = flag.String("o", "", "The location of the output file")

type OperationStats struct {
	count   int
	minTime int64
	maxTime int64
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
}

func main() {
	flag.Parse()

	if *file == "" {
		panic(errors.New("no file provided"))
	}

	if *outputFile == "" {
		panic(errors.New("no output file location provided"))
	}

	ProcessTraces(*file, *outputFile)
}
