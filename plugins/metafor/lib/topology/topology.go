//Refactored with Claude

// Package topology answers structural questions about a resolved
// config.MetaforConfig's server graph: whether it forms a single linear
// chain (required for CTMC), and -- since a client's entry point into that
// graph is usually just "whichever server nothing else calls" -- it can
// derive the config.Source describing that entry point automatically,
// instead of requiring it as a separate, easy-to-get-out-of-sync input.
// When automatic derivation is ambiguous (more than one server with no
// incoming calls), DeriveSourceForServer lets a caller resolve it by naming
// the entry point explicitly.
package topology

import (
	"fmt"
	"sort"

	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/config"
)

// edge is a directed server-to-server dependency, resolved from a specific
// (server, API) call site.
type edge struct {
	fromServer string
	fromAPI    string
	toServer   string
}

// graph holds the edges of a resolved config, plus the in/out-degree of
// each server, computed once and reused by IsLinear and DeriveSource.
type graph struct {
	outEdges map[string][]edge // by fromServer
	indeg    map[string]int
	outdeg   map[string]int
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
func buildGraph(cfg *config.MetaforConfig) *graph {
	names := make(map[string]bool, len(cfg.Servers))
	for _, s := range cfg.Servers {
		names[s.Name] = true
	}

	seen := make(map[[2]string]edge)
	for _, s := range cfg.Servers {
		for apiName, api := range s.APIs {
			for _, ds := range api.DownstreamServices {
				if !names[ds.Target] {
					continue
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
	}
	for _, s := range cfg.Servers {
		g.indeg[s.Name] = 0
		g.outdeg[s.Name] = 0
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
// another modeled server -- i.e. every possible entry point -- in sorted
// order for deterministic error messages.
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
// point automatically from the head server's own configuration: Target and
// API identify which server and method a client calls first, and
// Timeout/Retry/ArrivalRate come directly from that server's own
// handler-level configuration -- its entry API's ProcessingRate stands in
// for arrival rate, since that's the rate the pipeline's first stage is
// provisioned to sustain.
//
// DeriveSource only requires a single, unambiguous entry point (one server
// with no incoming calls from other modeled servers); unlike IsLinear, it
// does not require the rest of the topology to be a single chain, so it
// works for the DAG-shaped topologies DES and Koopman support too.
//
// If the application has more than one such server (multiple places a
// client could plausibly enter the system), DeriveSource can't pick one on
// its own -- it returns an error naming the candidates. Call
// DeriveSourceForServer with one of those names to resolve it explicitly.
func DeriveSource(cfg *config.MetaforConfig) (config.Source, error) {
	if len(cfg.Servers) == 0 {
		return config.Source{}, fmt.Errorf("servicetopology: application has no servers; cannot derive a source")
	}

	g := buildGraph(cfg)
	heads := headServers(cfg, g)
	switch len(heads) {
	case 0:
		return config.Source{}, fmt.Errorf(
			"servicetopology: every server has an incoming call from another server (a cycle, with no true entry point); cannot automatically derive a source")
	case 1:
		// exactly what we need
	default:
		return config.Source{}, fmt.Errorf(
			"servicetopology: application has multiple entry-point servers %v; cannot automatically derive a single source since there's more than one place a client could enter the system -- call DeriveSourceForServer (or, on ServiceTopologyPass, WithEntryService) naming which one is the actual entry point",
			heads)
	}

	return sourceFromEntry(cfg, g, heads[0])
}

// DeriveSourceForServer is like DeriveSource, but treats entryServer as the
// application's entry point directly, instead of requiring it to be the
// graph's unique, automatically-derivable head. Use this to resolve the
// "multiple entry-point servers" error DeriveSource returns for topologies
// with more than one plausible entry point, by explicitly saying which one
// traffic actually enters through.
//
// entryServer doesn't need to have zero incoming calls -- unlike
// DeriveSource, DeriveSourceForServer trusts the caller's choice rather
// than deriving it, so it also works for a server that's both an internal
// dependency and a secondary ingress point.
func DeriveSourceForServer(cfg *config.MetaforConfig, entryServer string) (config.Source, error) {
	g := buildGraph(cfg)
	if _, ok := g.indeg[entryServer]; !ok {
		return config.Source{}, fmt.Errorf(
			"servicetopology: entry server %q not found among the application's servers %v",
			entryServer, allServerNames(cfg))
	}
	return sourceFromEntry(cfg, g, entryServer)
}

// sourceFromEntry builds a config.Source from headName's own configuration,
// once the caller (DeriveSource or DeriveSourceForServer) has settled on
// which server that is.
func sourceFromEntry(cfg *config.MetaforConfig, g *graph, headName string) (config.Source, error) {
	var head *config.Server
	for i := range cfg.Servers {
		if cfg.Servers[i].Name == headName {
			head = &cfg.Servers[i]
			break
		}
	}

	entryAPI, err := entryAPIName(head, g)
	if err != nil {
		return config.Source{}, err
	}
	api := head.APIs[entryAPI]

	return config.Source{
		Name:        "client",
		Target:      head.Name,
		API:         entryAPI,
		ArrivalRate: uint(api.ProcessingRate),
		Timeout:     uint(api.Timeout),
		Retry:       api.Retry,
	}, nil
}

// entryAPIName picks which of the head server's APIs is the one a client
// actually calls: the one that drives the downstream chain, if there is
// one, or -- for a standalone server with no downstream calls -- its one
// and only API.
func entryAPIName(head *config.Server, g *graph) (string, error) {
	next := g.outEdges[head.Name]
	if len(next) == 0 {
		if len(head.APIs) == 1 {
			for name := range head.APIs {
				return name, nil
			}
		}
		return "", fmt.Errorf(
			"servicetopology: entry server %q exposes %d APIs %v and makes no downstream calls; cannot determine which one is the entry point -- expose exactly one API, or add a downstream call to disambiguate",
			head.Name, len(head.APIs), apiNames(head))
	}

	var matches []string
	for apiName, api := range head.APIs {
		for _, ds := range api.DownstreamServices {
			if ds.Target == next[0].toServer {
				matches = append(matches, apiName)
				break
			}
		}
	}
	sort.Strings(matches)
	if len(matches) != 1 {
		return "", fmt.Errorf(
			"servicetopology: entry server %q has %d APIs %v calling downstream server %q; cannot determine a single entry API",
			head.Name, len(matches), matches, next[0].toServer)
	}
	return matches[0], nil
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
