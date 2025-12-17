package config

import (
	"encoding/json"
	"os"
)

type MetaforConfig struct {
	Servers []Server `json:"servers"`
}

type Server struct {
	Name       string         `json:"name"`
	ThreadPool uint           `json:"threadpool"`
	QueueSize  uint           `json:"qsize"`
	APIs       map[string]API `json:"apis"`
}

type API struct {
	//The processing rate is the number of requests processed per second by an API Endpoint
	ProcessingRate     uint64          `json:"processing_rate"`
	DownstreamServices []DownstreamAPI `json:"downstream_services"`
}

type DownstreamAPI struct {
	Source       string `json:"source"`
	Target       string `json:"target"`
	API          string `json:"api"`
	Timeout      int    `json:"timeout"`
	Retry        int    `json:"retry"`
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
			for _, ds := range api.DownstreamServices {
				if ds.Retry > maxRetry {
					maxRetry = ds.Retry
				}
				if ds.Timeout > maxTimeout {
					maxTimeout = ds.Timeout
				}
			}
		}
	}
	return
}
