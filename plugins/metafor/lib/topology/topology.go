//Refactored with Claude

// Package topology answers structural questions about a resolved
// config.MetaforConfig's server graph: whether it forms a single linear
// chain (required for CTMC), and -- since a client's entry point into that
// graph is usually just "whichever API nothing else calls" -- it can
// derive the config.Source describing that entry point automatically,
// instead of requiring it as a separate, easy-to-get-out-of-sync input.
// An entry API is any API that receives no calls from other modeled APIs;
// it may call as many downstream APIs as it likes. When automatic
// derivation is ambiguous (more than one such API), DeriveSourceForServer
// and DeriveSourceForAPI let a caller resolve it by naming the entry point
// explicitly.
package topology

import (
	"fmt"
	"sort"

	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/config"
)

// apiID identifies a specific API on a specific server.
type apiID struct {
	server string
	api    string
}

func (a apiID) String() string { return a.server + "." + a.api }

// edge is a directed server-to-server dependency, resolved from a specific
// (server, API) call site.
type edge struct {
	fromServer string
	fromAPI    string
	toServer   string
}

// graph holds the edges of a resolved config, plus the in/out-degree of
// each server and the number of distinct callers of each API, computed once
// and reused by IsLinear and DeriveSource.
type graph struct {
	outEdges map[string][]edge // by fromServer
	indeg    map[string]int
	outdeg   map[string]int
	apiIndeg map[apiID]int // number of distinct other APIs calling this API
}

// buildGraph walks every server's APIs and collects the distinct
// server-to-server edges implied by their downstream calls. Multiple
// DownstreamAPI entries between the same pair of servers (e.g. two separate
// calls from the same API, or calls from two different APIs on the same
// server) collapse into a single edge: topology shape only cares about
// which servers depend on which, not how many calls implement that
// dependency. Downstream calls that target something outside the modeled
// server set (an external dependency Blueprint didn't resolve as one of
// this application's own handlers) are ignored -- they aren't part of the
// service topology.
//
// Separately, it records, for every API, how many distinct other APIs call
// it. This API-level view is what defines entry points: an entry API is one
// that receives no calls.
func buildGraph(cfg *config.MetaforConfig) *graph {
	names := make(map[string]bool, len(cfg.Servers))
	for _, s := range cfg.Servers {
		names[s.Name] = true
	}

	seen := make(map[[2]string]edge)
	apiCallers := make(map[apiID]map[apiID]bool) // callee -> set of callers
	for _, s := range cfg.Servers {
		for apiName, api := range s.APIs {
			caller := apiID{s.Name, apiName}
			for _, ds := range api.DownstreamServices {
				if !names[ds.Target] {
					continue
				}

				callee := apiID{ds.Target, ds.API}
				if callee != caller {
					if apiCallers[callee] == nil {
						apiCallers[callee] = make(map[apiID]bool)
					}
					apiCallers[callee][caller] = true
				}

				key := [2]string{s.Name, ds.Target}
				if _, ok := seen[key]; !ok {
					seen[key] = edge{fromServer: s.Name, fromAPI: apiName, toServer: ds.Target}
				}
			}
		}
	}

	g := &graph{
		outEdges: make(map[string][]edge),
		indeg:    make(map[string]int, len(cfg.Servers)),
		outdeg:   make(map[string]int, len(cfg.Servers)),
		apiIndeg: make(map[apiID]int),
	}
	for _, s := range cfg.Servers {
		g.indeg[s.Name] = 0
		g.outdeg[s.Name] = 0
		for apiName := range s.APIs {
			id := apiID{s.Name, apiName}
			g.apiIndeg[id] = len(apiCallers[id])
		}
	}
	for _, e := range seen {
		g.outEdges[e.fromServer] = append(g.outEdges[e.fromServer], e)
		g.outdeg[e.fromServer]++
		g.indeg[e.toServer]++
	}
	for _, edges := range g.outEdges {
		sort.Slice(edges, func(i, j int) bool { return edges[i].toServer < edges[j].toServer })
	}
	return g
}

// headServers returns the names of every server with no incoming call from
// another modeled server, in sorted order for deterministic error messages.
// Used by IsLinear, which reasons about chain shape at the server level.
func headServers(cfg *config.MetaforConfig, g *graph) []string {
	var heads []string
	for _, s := range cfg.Servers {
		if g.indeg[s.Name] == 0 {
			heads = append(heads, s.Name)
		}
	}
	sort.Strings(heads)
	return heads
}

// entryAPIs returns every (server, API) that no other API calls, sorted for
// deterministic output. These are the possible points where a client can
// enter the system.
func entryAPIs(cfg *config.MetaforConfig, g *graph) []apiID {
	var entries []apiID
	for _, s := range cfg.Servers {
		for apiName := range s.APIs {
			id := apiID{s.Name, apiName}
			if g.apiIndeg[id] == 0 {
				entries = append(entries, id)
			}
		}
	}
	sort.Slice(entries, func(i, j int) bool {
		if entries[i].server != entries[j].server {
			return entries[i].server < entries[j].server
		}
		return entries[i].api < entries[j].api
	})
	return entries
}

// IsLinear reports whether cfg's servers form a single linear chain: every
// server calls at most one other server and is called by at most one other
// server, there's exactly one entry point (a server nothing else calls),
// and walking downstream from that entry point visits every server exactly
// once. This is the shape CTMC model generation requires.
func IsLinear(cfg *config.MetaforConfig) bool {
	if len(cfg.Servers) == 0 {
		return false
	}
	g := buildGraph(cfg)
	for _, s := range cfg.Servers {
		if g.indeg[s.Name] > 1 || g.outdeg[s.Name] > 1 {
			return false
		}
	}
	heads := headServers(cfg, g)
	if len(heads) != 1 {
		return false
	}

	visited := make(map[string]bool, len(cfg.Servers))
	cur := heads[0]
	for {
		if visited[cur] {
			return false // cycle
		}
		visited[cur] = true
		next := g.outEdges[cur]
		if len(next) == 0 {
			break
		}
		cur = next[0].toServer
	}
	return len(visited) == len(cfg.Servers)
}

// DeriveSource builds the config.Source describing an application's entry
// point automatically from the entry API's own configuration: Target and
// API identify which server and method a client calls first, and
// Timeout/Retry/ArrivalRate come directly from that API's own
// handler-level configuration -- its ProcessingRate stands in for arrival
// rate, since that's the rate the pipeline's first stage is provisioned to
// sustain.
//
// An entry API is an API that receives no calls from other modeled APIs.
// It may call any number of downstream APIs. DeriveSource only requires a
// single, unambiguous entry API; unlike IsLinear, it does not require the
// rest of the topology to be a single chain, so it works for the DAG-shaped
// topologies DES and Koopman support too.
//
// If the application has more than one such API (multiple places a client
// could plausibly enter the system), DeriveSource can't pick one on its own
// -- it returns an error naming the candidates. Call DeriveSourceForServer
// or DeriveSourceForAPI to resolve it explicitly.
func DeriveSource(cfg *config.MetaforConfig) (config.Source, error) {
	if len(cfg.Servers) == 0 {
		return config.Source{}, fmt.Errorf("servicetopology: application has no servers; cannot derive a source")
	}

	g := buildGraph(cfg)
	entries := entryAPIs(cfg, g)
	switch len(entries) {
	case 0:
		return config.Source{}, fmt.Errorf(
			"servicetopology: every API is called by another API (a cycle, with no true entry point); cannot automatically derive a source")
	case 1:
		return sourceFromEntry(cfg, entries[0])
	default:
		return config.Source{}, fmt.Errorf(
			"servicetopology: application has multiple entry APIs %v (APIs that receive no calls); cannot automatically derive a single source since there's more than one place a client could enter the system -- call DeriveSourceForServer (or, on ServiceTopologyPass, WithEntryService) naming the entry server, or DeriveSourceForAPI naming the exact entry API",
			entries)
	}
}

// DeriveSourceForServer is like DeriveSource, but treats entryServer as the
// application's entry point, instead of requiring a unique, automatically
// derivable entry API across the whole application. The entry API is the
// one API on that server that receives no calls from other APIs; if there
// are none or several, use DeriveSourceForAPI to name it explicitly.
//
// entryServer doesn't need to be a server nothing else calls: only its
// entry API must be uncalled, so a server that's both an internal
// dependency (via some APIs) and an ingress point (via another) works.
func DeriveSourceForServer(cfg *config.MetaforConfig, entryServer string) (config.Source, error) {
	g := buildGraph(cfg)
	if _, ok := g.indeg[entryServer]; !ok {
		return config.Source{}, fmt.Errorf(
			"servicetopology: entry server %q not found among the application's servers %v",
			entryServer, allServerNames(cfg))
	}

	var candidates []apiID
	for _, e := range entryAPIs(cfg, g) {
		if e.server == entryServer {
			candidates = append(candidates, e)
		}
	}
	switch len(candidates) {
	case 0:
		return config.Source{}, fmt.Errorf(
			"servicetopology: every API on server %q is called by another API; none can be an entry API -- call DeriveSourceForAPI to force one",
			entryServer)
	case 1:
		return sourceFromEntry(cfg, candidates[0])
	default:
		return config.Source{}, fmt.Errorf(
			"servicetopology: server %q has multiple APIs that receive no calls %v; call DeriveSourceForAPI naming which one is the entry API",
			entryServer, candidates)
	}
}

// DeriveSourceForAPI names the entry API explicitly. Like
// DeriveSourceForServer, it trusts the caller's choice rather than deriving
// it, so the named API may also be called internally.
func DeriveSourceForAPI(cfg *config.MetaforConfig, server, api string) (config.Source, error) {
	for i := range cfg.Servers {
		s := &cfg.Servers[i]
		if s.Name != server {
			continue
		}
		if _, ok := s.APIs[api]; !ok {
			return config.Source{}, fmt.Errorf(
				"servicetopology: server %q has no API %q (APIs: %v)", server, api, apiNames(s))
		}
		return sourceFromEntry(cfg, apiID{server, api})
	}
	return config.Source{}, fmt.Errorf(
		"servicetopology: entry server %q not found among the application's servers %v",
		server, allServerNames(cfg))
}

// sourceFromEntry builds a config.Source from the entry API's own
// configuration, once the caller has settled on which API that is.
func sourceFromEntry(cfg *config.MetaforConfig, entry apiID) (config.Source, error) {
	for i := range cfg.Servers {
		if cfg.Servers[i].Name != entry.server {
			continue
		}
		api := cfg.Servers[i].APIs[entry.api]
		return config.Source{
			Name:        "client",
			Target:      entry.server,
			API:         entry.api,
			ArrivalRate: api.ProcessingRate, // float: truncating to uint turns rates < 1 req/s into 0
			Timeout:     uint(api.Timeout),
			Retry:       api.Retry,
		}, nil
	}
	return config.Source{}, fmt.Errorf("servicetopology: server %q not found", entry.server)
}

func apiNames(s *config.Server) []string {
	names := make([]string, 0, len(s.APIs))
	for n := range s.APIs {
		names = append(names, n)
	}
	sort.Strings(names)
	return names
}

func allServerNames(cfg *config.MetaforConfig) []string {
	names := make([]string, 0, len(cfg.Servers))
	for _, s := range cfg.Servers {
		names = append(names, s.Name)
	}
	sort.Strings(names)
	return names
}
