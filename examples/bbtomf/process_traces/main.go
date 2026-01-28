package main

import (
	"encoding/json"
	"errors"
	"flag"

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

func average(nums []float64) float64 {
	if len(nums) == 0 {
		return 0
	}

	var sum float64
	for _, n := range nums {
		sum += n
	}
	return sum / float64(len(nums))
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
func processTraces(file, outputFile string) {
	json, err := readJsonIntoTraceStruct(file)
	if err != nil {
		panic(err)
	}
	var processingRateData = make(map[string]map[string][]float64)
	var processingRateDataProcessed = make(map[string]map[string]float64)
	for _, trace := range json.Data {
		for _, span := range trace.Spans {
			//Should we account for the propagation delay between a client and server interface when calculating processing_rate?
			//Strictly speaking, we're not really interested in the random and miniscule amount of time it takes for a message to be
			//delivered from client to server
			if strings.Contains(span.OperationName, "Client_") {
				continue
			}
			//All operations should now be of the form [IfaceName]Server_[OperationName]
			operationComponents := strings.SplitN(span.OperationName, "Server_", 2)
			iface := operationComponents[0]
			methodName := operationComponents[1]
			processingRate := 1000000 / float64(span.Duration)
			if processingRateData[iface] == nil {
				processingRateData[iface] = make(map[string][]float64)
			}
			if processingRateData[iface][methodName] == nil {
				processingRateData[iface][methodName] = []float64{}
			}
			processingRateData[iface][methodName] = append(processingRateData[iface][methodName], processingRate)
		}
	}
	for iface, ifaceVal := range processingRateData {

		for methodName, methodVal := range ifaceVal {
			if processingRateDataProcessed[iface] == nil {
				processingRateDataProcessed[iface] = make(map[string]float64)
			}
			processingRateDataProcessed[iface][methodName] = average(methodVal)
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

	processTraces(*file, *outputFile)
}
