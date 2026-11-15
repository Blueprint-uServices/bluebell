package config

import (
	"math"
	"testing"
)

func near(a, b float64) bool { return math.Abs(a-b) < 1e-9 }

func TestServiceRatePrefersServiceTime(t *testing.T) {
	if got := (API{ProcessingRate: 25, ServiceTime: 0.02}).ServiceRate(); !near(got, 50) {
		t.Fatalf("ServiceRate with a service time = %v, want 50", got)
	}
	if got := (API{ProcessingRate: 25}).ServiceRate(); !near(got, 25) {
		t.Fatalf("ServiceRate without a service time = %v, want the processing rate 25", got)
	}
}

func TestSourceTimeoutIsInSeconds(t *testing.T) {
	if got := (Source{Timeout: 1500}).TimeoutSeconds(); !near(got, 1.5) {
		t.Fatalf("TimeoutSeconds = %v, want 1.5", got)
	}
}

func TestCallPolicyComesFromTheCallee(t *testing.T) {
	call := DownstreamAPI{Source: "a", Target: "b", API: "Insert"}
	caller := API{Timeout: 1000, Retry: 1, DownstreamServices: []DownstreamAPI{call}}
	cfg := MetaforConfig{Servers: []Server{
		{Name: "a", APIs: map[string]API{"Insert": caller}},
		{Name: "b", APIs: map[string]API{"Insert": {Timeout: 2500, Retry: 4}}},
	}}
	if got := cfg.CallTimeoutSeconds(caller, call); !near(got, 2.5) {
		t.Fatalf("CallTimeoutSeconds = %v, want the callee's 2.5", got)
	}
	if got := cfg.CallRetries(caller, call); got != 4 {
		t.Fatalf("CallRetries = %d, want the callee's 4", got)
	}
}

func TestCallPolicyFallsBackToTheCaller(t *testing.T) {
	call := DownstreamAPI{Source: "a", Target: "missing", API: "Insert"}
	caller := API{Timeout: 1000, Retry: 3}
	cfg := MetaforConfig{Servers: []Server{{Name: "a", APIs: map[string]API{"Insert": caller}}}}
	if got := cfg.CallTimeoutSeconds(caller, call); !near(got, 1.0) {
		t.Fatalf("fallback CallTimeoutSeconds = %v, want 1.0", got)
	}
	if got := cfg.CallRetries(caller, call); got != 3 {
		t.Fatalf("fallback CallRetries = %d, want 3", got)
	}
}
