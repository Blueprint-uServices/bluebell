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
var outputFile = flag.String("o", "", "The location of the trace file output")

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
	json, err := readJsonIntoTraceStruct(file)
	if err != nil {
		panic(err)
	}

	// Track operation statistics
	var operationStats = make(map[string]map[string]*OperationStats)
	var processingRateDataProcessed = make(map[string]map[string]float64)

	for _, trace := range json.Data {
		for _, span := range trace.Spans {
			// Skip client-side spans
			if strings.Contains(span.OperationName, "Client_") {
				continue
			}

			// All operations should now be of the form [IfaceName]Server_[OperationName]
			operationComponents := strings.SplitN(span.OperationName, "Server_", 2)
			if len(operationComponents) != 2 {
				continue
			}

			iface := operationComponents[0]
			methodName := operationComponents[1]

			// Initialize nested maps if needed
			if operationStats[iface] == nil {
				operationStats[iface] = make(map[string]*OperationStats)
			}
			if operationStats[iface][methodName] == nil {
				operationStats[iface][methodName] = &OperationStats{
					minTime: math.MaxInt64,
					maxTime: 0,
				}
			}

			stats := operationStats[iface][methodName]
			stats.count++

			// Track the time range
			endTime := span.StartTime + span.Duration
			if span.StartTime < stats.minTime {
				stats.minTime = span.StartTime
			}
			if endTime > stats.maxTime {
				stats.maxTime = endTime
			}
		}
	}

	// Calculate processing rates (requests per second)
	for iface, ifaceVal := range operationStats {
		for methodName, stats := range ifaceVal {
			if processingRateDataProcessed[iface] == nil {
				processingRateDataProcessed[iface] = make(map[string]float64)
			}

			// Calculate total time span in microseconds
			timeSpanMicros := float64(stats.maxTime - stats.minTime)

			// Convert to seconds and calculate rate
			if timeSpanMicros > 0 {
				timeSpanSeconds := timeSpanMicros / 1000000.0
				processingRateDataProcessed[iface][methodName] = float64(stats.count) / timeSpanSeconds
			} else {
				// If all requests happened at the same time, use a default
				processingRateDataProcessed[iface][methodName] = float64(stats.count)
			}
		}
	}

	err = WriteMapIntoFile(outputFile, processingRateDataProcessed)
	if err != nil {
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
