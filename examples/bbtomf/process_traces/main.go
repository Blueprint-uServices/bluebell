package main

import (
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"os"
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

var file = flag.String("t", "", "The location of the trace file to be processed")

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

func processTraces(file string) {
	json, err := readJsonIntoTraceStruct(file)
	if err != nil {
		panic(err)
	}
	for _, trace := range json.Data {
		fmt.Println(trace.TraceID)
	}
}

func main() {
	flag.Parse()
	if *file == "" {
		panic(errors.New("no file provided"))
	}
	processTraces(*file)
}
