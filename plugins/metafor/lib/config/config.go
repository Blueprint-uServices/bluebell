package config

import (
	"encoding/json"
	"os"
)

type MetaforConfig struct {
	Source  Source   `json:"source"`
	Servers []Server `json:"servers"`
}

type Source struct {
	Name        string  `json:"name"`
	Target      string  `json:"target"`
	API         string  `json:"api"`
	ArrivalRate float64 `json:"arrival_rate"`
	Timeout     uint    `json:"timeout"`
	Retry       int     `json:"retry"`
}

type Server struct {
	Name       string         `json:"name"`
	ThreadPool uint           `json:"threadpool"`
	QueueSize  uint           `json:"qsize"`
	OrbitSize  uint           `json:"orbit_size"`
	APIs       map[string]API `json:"apis"`
}

type API struct {
	//The processing rate is the number of requests processed per second by an API Endpoint
	ProcessingRate float64 `json:"processing_rate"`
	// ServiceTime is the mean *exclusive* handler time per request, in seconds:
	// the span duration minus the time spent waiting on downstream calls. It is
	// the quantity the DES needs as a per-thread service time. Zero means the
	// trace did not provide it, in which case consumers fall back to
	// ProcessingRate.
	ServiceTime        float64         `json:"service_time"`
	DownstreamServices []DownstreamAPI `json:"downstream_services"`
	Retry              int             `json:"retry"`
	Timeout            int             `json:"timeout"`
}

type DownstreamAPI struct {
	Source       string `json:"source"`
	Target       string `json:"target"`
	API          string `json:"api"`
	BlockingType string `json:"blocking_type"`
}

func LoadConfig(path string) (MetaforConfig, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return MetaforConfig{}, err
	}
	return LoadConfigFromByte(data)
}
func LoadConfigFromByte(byteString []byte) (MetaforConfig, error) {
	var cfg MetaforConfig
	err := json.Unmarshal(byteString, &cfg)
	return cfg, err
}
func GetMaxRetryAndTimeout(cfg MetaforConfig) (maxRetry, maxTimeout int) {
	for _, server := range cfg.Servers {
		for _, api := range server.APIs {
			if api.Retry > maxRetry {
				maxRetry = api.Retry
			}
			if api.Timeout > maxTimeout {
				maxTimeout = api.Timeout
			}

		}
	}
	return
}

// ServiceRate is the per-thread service rate, in requests per second, that the
// abstract models use for this API: the reciprocal of the mean exclusive
// handler time when the trace provided one, otherwise the observed
// ProcessingRate.
func (a API) ServiceRate() float64 {
	if a.ServiceTime > 0 {
		return 1.0 / a.ServiceTime
	}
	return a.ProcessingRate
}

// TimeoutSeconds returns the source timeout in seconds. The config stores
// timeouts in milliseconds, the CTMC model works in seconds.
func (s Source) TimeoutSeconds() float64 {
	return float64(s.Timeout) / 1000.0
}

func (c MetaforConfig) calleeAPI(d DownstreamAPI) (API, bool) {
	for _, s := range c.Servers {
		if s.Name == d.Target {
			api, ok := s.APIs[d.API]
			return api, ok
		}
	}
	return API{}, false
}

// CallTimeoutSeconds returns the timeout, in seconds, of the call `d` made while
// serving `caller`. A timeout is configured on the API being called, so the
// callee's value is used; the caller's own value is the fallback when the
// callee is not in the configuration.
func (c MetaforConfig) CallTimeoutSeconds(caller API, d DownstreamAPI) float64 {
	if callee, ok := c.calleeAPI(d); ok {
		return float64(callee.Timeout) / 1000.0
	}
	return float64(caller.Timeout) / 1000.0
}

// CallRetries returns the retry count of the call `d`, with the same
// callee-first lookup as CallTimeoutSeconds.
func (c MetaforConfig) CallRetries(caller API, d DownstreamAPI) int {
	if callee, ok := c.calleeAPI(d); ok {
		return callee.Retry
	}
	return caller.Retry
}
