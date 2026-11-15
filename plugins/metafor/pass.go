package metafor

//Refactored with claude
import (
	"encoding/json"
	"fmt"
	"go/ast"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"time"

	"github.com/blueprint-uservices/bluebell/plugins/metafor/ctmc"
	"github.com/blueprint-uservices/bluebell/plugins/metafor/des"
	"github.com/blueprint-uservices/bluebell/plugins/metafor/koopman"
	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/config"
	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/topology"
	"github.com/blueprint-uservices/bluebell/plugins/workerpool"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/coreplugins/analysis"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/ir"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/wiring"
	"github.com/blueprint-uservices/blueprint/plugins/golang/gocode"
	"github.com/blueprint-uservices/blueprint/plugins/retries"
	"github.com/blueprint-uservices/blueprint/plugins/timeouts"
	"github.com/blueprint-uservices/blueprint/plugins/workflow"
	"golang.org/x/exp/slog"
)

// ServiceTopologyTrace maps a handler's [gocode.ServiceInterface.Name] to a
// map of that handler's method names -> observed processing rate, as loaded
// from a trace file by [ParseTrace].
type ServiceTopologyTrace map[string]map[string]float64

// ParseTrace loads a JSON trace file (mapping service name -> method name ->
// processing rate) into a ServiceTopologyTrace.
//
// It returns an error rather than panicking if the file is missing or
// malformed -- callers (including NewServiceTopologyPass) must check the
// returned error rather than assume traceData is populated.
func ParseTrace(traceFile string) (*ServiceTopologyTrace, error) {
	traceData := &ServiceTopologyTrace{}
	fileBytes, err := os.ReadFile(traceFile)
	if err != nil {
		return nil, fmt.Errorf("servicetopology: reading trace file %q: %w", traceFile, err)
	}
	if err := json.Unmarshal(fileBytes, traceData); err != nil {
		return nil, fmt.Errorf("servicetopology: parsing trace file %q: %w", traceFile, err)
	}
	return traceData, nil
}

// serviceTimeFileFor returns the path of the service-time sidecar that
// traces.ProcessTraces writes next to its rate file (kept in sync with
// traces.ServiceTimeFile).
func serviceTimeFileFor(traceFile string) string {
	return strings.TrimSuffix(traceFile, filepath.Ext(traceFile)) + ".service_time.json"
}

// ModelKind selects which abstract model generator a ServiceTopologyPass
// should render an artifact for. NewServiceTopologyPass accepts one or more
// ModelKinds, and Analyze renders one artifact per requested kind, all from
// the same underlying service dependency analysis.
type ModelKind int

const (
	// CTMC generates the continuous-time Markov chain model (ctmc package).
	CTMC ModelKind = iota
	// DES generates the discrete-event-simulation data-generation model
	// (des package), with no Training section.
	DES
	// Koopman generates the discrete-event-simulation data-generation model
	// plus a Training section that fits a Koopman autoencoder to the
	// generated data (koopman package).
	Koopman
)

// ModelKindsFromEnv returns the model kinds listed in the environment variable
// `name` (comma-separated, case-insensitive: ctmc, des, koopman), or `defaults`
// when the variable is unset or empty. Wiring mains use it so the metastability
// pipeline can ask for a CTMC artifact without editing the wiring.
func ModelKindsFromEnv(name string, defaults ...ModelKind) ([]ModelKind, error) {
	raw := strings.TrimSpace(os.Getenv(name))
	if raw == "" {
		return defaults, nil
	}
	var kinds []ModelKind
	for _, part := range strings.Split(raw, ",") {
		switch strings.ToLower(strings.TrimSpace(part)) {
		case "":
			continue
		case "ctmc":
			kinds = append(kinds, CTMC)
		case "des":
			kinds = append(kinds, DES)
		case "koopman":
			kinds = append(kinds, Koopman)
		default:
			return nil, fmt.Errorf("%s: unknown model %q (want ctmc, des and/or koopman)", name, strings.TrimSpace(part))
		}
	}
	if len(kinds) == 0 {
		return defaults, nil
	}
	return kinds, nil
}

// String renders a ModelKind by name (e.g. "DES") instead of a bare
// integer, so error messages stay readable.
func (k ModelKind) String() string {
	switch k {
	case CTMC:
		return "CTMC"
	case DES:
		return "DES"
	case Koopman:
		return "Koopman"
	default:
		return fmt.Sprintf("ModelKind(%d)", int(k))
	}
}

// ServiceTopologyPass implements analysis.IRAnalysisPass.
var _ analysis.IRAnalysisPass = (*ServiceTopologyPass)(nil)

// ServiceTopologyPass analyzes an application's structure -- walking its
// handlers, resolving each one's downstream service calls, and recording
// per-API timeout/retry/queueing configuration -- to build a dependency
// graph of the application's services. That graph is then handed off to
// each requested abstract model generator (ctmc, des, koopman).
//
// The application's entry point (its config.Source: which server/method a
// client calls first, at what rate) is derived automatically from the
// discovered topology -- specifically, whichever server has no incoming
// calls from any other server -- rather than being supplied separately, so
// there's no separate input that can drift out of sync with the actual
// code. See package topology for the derivation, and its doc comment on
// DeriveSource for exactly what's required for that to be unambiguous. If
// the application has more than one plausible entry point, Analyze returns
// an error asking you to call WithEntryService to say which one is real,
// rather than guessing.
//
// Usage:
//
//	pass, err := metafor.NewServiceTopologyPass("trace.json", metafor.CTMC, metafor.DES)
//	if err != nil {
//		return err
//	}
//	spec.RegisterAnalysisPass(pass)
//
// ServiceTopologyPass expects every handler in the application to already
// have timeouts, retries, and a workerpool configured (e.g. via the
// timeouts, retries, and workerpool Blueprint plugins) before this pass
// runs. If a handler is missing one of those, Analyze returns a descriptive
// error naming the handler and the missing configuration, instead of
// panicking.
//
// CTMC generation additionally requires the discovered topology to be a
// single linear chain (every server calls at most one other server, in a
// single line from one entry point to one endpoint) -- Analyze returns an
// error if CTMC is requested for a non-linear topology, rather than
// generating a model that doesn't reflect the real dependency graph.
type ServiceTopologyPass struct {
	TraceData ServiceTopologyTrace
	// ServiceTimeData maps service -> method -> mean exclusive handler time
	// (seconds), loaded best-effort from the sidecar file written by
	// traces.ProcessTraces. It may be empty (older trace files).
	ServiceTimeData ServiceTopologyTrace
	Kinds           []ModelKind
	rep             config.MetaforConfig
	// entryService, if set via WithEntryService, names the server that
	// DES/Koopman generation should treat as the application's entry
	// point, overriding automatic derivation.
	entryService string
	entryAPI     string

	// omitUntracedAPIs controls what happens when an API has no processing
	// rate in the trace (missing or zero). If false (the default), Analyze
	// panics, listing every untraced API. If true, those APIs are dropped
	// from the graph. See WithOmitUntracedAPIs.
	omitUntracedAPIs bool
}

// NewServiceTopologyPass instantiates a ServiceTopologyPass that will
// render an artifact for each requested model Kind, e.g.
// NewServiceTopologyPass(f, CTMC, DES) renders both a CTMC and a DES
// artifact from the same analysis. Duplicate kinds are ignored.
//
// It returns an error -- rather than silently continuing with an empty
// trace or panicking later -- if traceFile can't be read/parsed, or if no
// valid ModelKind is given.
//
// It returns the concrete *ServiceTopologyPass (which itself satisfies
// analysis.IRAnalysisPass) rather than the bare interface, so you can chain
// WithEntryService or call PrintServiceTopology without a type assertion.
func NewServiceTopologyPass(traceFile string, kinds ...ModelKind) (*ServiceTopologyPass, error) {
	uniqueKinds, err := dedupeAndValidateKinds(kinds)
	if err != nil {
		return nil, err
	}

	traceData, err := ParseTrace(traceFile)
	if err != nil {
		return nil, err
	}

	// The service-time sidecar is optional: without it, the DES falls back to
	// using the observed processing rate as the service rate.
	serviceTimes, err := ParseTrace(serviceTimeFileFor(traceFile))
	if err != nil {
		serviceTimes = &ServiceTopologyTrace{}
		slog.Warn("servicetopology: no service-time sidecar found; DES service rates fall back to observed throughput", "trace", traceFile)
	}

	return &ServiceTopologyPass{
		TraceData:       *traceData,
		ServiceTimeData: *serviceTimes,
		Kinds:           uniqueKinds,
	}, nil
}

// WithEntryService tells ServiceTopologyPass to treat serverName.apiName as the
// application's entry point, instead of requiring it to be automatically
// and unambiguously derivable from the topology. Call this when Analyze's
// automatic derivation fails because the application has more than one
// server with no incoming calls (i.e. more than one place a client could
// plausibly enter the system) -- the error in that case names the
// candidates.
//
// This mainly matters for DES/Koopman generation: they support arbitrary
// DAG-shaped topologies, which can genuinely have more than one plausible
// entry point, so automatic derivation can't always pick one on its own.
// It has no effect on whether CTMC generation succeeds -- CTMC additionally
// requires the whole topology to be a single linear chain (see IsLinear),
// which, if true, already has an unambiguous entry point regardless of any
// override.
func (p *ServiceTopologyPass) WithEntryService(serverName, apiName string) *ServiceTopologyPass {
	p.entryService = serverName
	p.entryAPI = apiName
	return p
}

// WithOmitUntracedAPIs selects what Analyze does when an API has a
// processing rate of zero (i.e. it is missing from the trace file or
// recorded as 0):
//
//   - false (default): Analyze panics, listing every API without a trace.
//   - true: those APIs are omitted from the resulting graph. Downstream
//     edges pointing at an omitted API are removed too, and servers left
//     with no APIs are dropped, so the graph has no dangling references.
func (p *ServiceTopologyPass) WithOmitUntracedAPIs(omit bool) *ServiceTopologyPass {
	p.omitUntracedAPIs = omit
	return p
}

// pruneOmitted removes downstream edges that point at omitted APIs (keys are
// "Service.Method"), then drops any server left with no APIs, so the graph
// has no dangling references.
func (p *ServiceTopologyPass) pruneOmitted(omitted map[string]bool) {
	kept := p.rep.Servers[:0]
	for _, server := range p.rep.Servers {
		for name, api := range server.APIs {
			var downstream []config.DownstreamAPI
			for _, d := range api.DownstreamServices {
				if !omitted[d.Target+"."+d.API] {
					downstream = append(downstream, d)
				}
			}
			api.DownstreamServices = downstream
			server.APIs[name] = api
		}
		if len(server.APIs) > 0 {
			kept = append(kept, server)
		}
	}
	p.rep.Servers = kept
}

// dedupeAndValidateKinds checks that every requested kind is a recognized
// ModelKind, drops duplicates (preserving first-seen order), and requires
// at least one kind to be left. Rejecting bad input here -- at construction
// time -- means a first-timer's typo (or an accidental empty call) surfaces
// immediately, rather than after building the rest of the wiring spec.
func dedupeAndValidateKinds(kinds []ModelKind) ([]ModelKind, error) {
	if len(kinds) == 0 {
		return nil, fmt.Errorf(
			"servicetopology: NewServiceTopologyPass requires at least one ModelKind (CTMC, DES, and/or Koopman)")
	}
	seen := make(map[ModelKind]bool, len(kinds))
	unique := make([]ModelKind, 0, len(kinds))
	for _, k := range kinds {
		switch k {
		case CTMC, DES, Koopman:
			// recognized
		default:
			return nil, fmt.Errorf("servicetopology: unknown ModelKind %v", k)
		}
		if seen[k] {
			continue
		}
		seen[k] = true
		unique = append(unique, k)
	}
	return unique, nil
}

// Implements analysis.IRAnalysisPass
func (p *ServiceTopologyPass) Analyze(spec wiring.WiringSpec, app *ir.ApplicationNode) (bool, error) {
	// Kinds is already validated/deduped by NewServiceTopologyPass, but a
	// caller could also have built a ServiceTopologyPass literal by hand,
	// so we check again here -- and fail fast, before doing any of the
	// (potentially expensive) handler analysis below -- rather than
	// trusting it blindly.
	if _, err := dedupeAndValidateKinds(p.Kinds); err != nil {
		return false, err
	}

	allNodes := app.GetAllIRNodes()

	handlers := workflow.FilterWorkflowNodes(allNodes)
	var untraced []string        // "Service.Method" for every API with no trace
	omitted := map[string]bool{} // same keys; used for pruning in omit mode
	for _, handler := range handlers {
		handlerName := handler.Name()

		timeout, err := getDurationProperty(spec, handlerName, timeouts.IRNODE_TIMEOUT_SUFFIX, timeouts.PROP_TIMEOUT)
		if err != nil {
			return false, err
		}
		maxRetries, err := getProperty[int64](spec, handlerName, retries.IRNODE_RETRIER_SUFFIX, retries.PROP_MAXRETRY)
		if err != nil {
			return false, err
		}
		queueSize, err := getProperty[uint](spec, handlerName, workerpool.IRNODE_WORKERPOOL_SUFFIX, workerpool.PROP_QUEUESIZE)
		if err != nil {
			return false, err
		}
		poolSize, err := getProperty[uint](spec, handlerName, workerpool.IRNODE_WORKERPOOL_SUFFIX, workerpool.PROP_WORKERPOOL)
		if err != nil {
			return false, err
		}

		iface := handler.ServiceInfo.Iface
		downstreamCalls := make(map[string][]DownstreamCall)
		for _, arg := range handler.ServiceInfo.Constructor.GetArguments() {
			argType := arg.GetType()
			argPackage := strings.Split(argType, ".")[0]

			if gocode.IsBasicType(argType) || gocode.IsBuiltinPackage(argPackage) {
				continue
			}
			slog.Info("declared as a dependency on Interface", arg.GetType(), iface.Name)

			for _, dec := range handler.ServiceInfo.Struct.File.Ast.Decls {
				d, ok := dec.(*ast.FuncDecl)
				if !ok {
					continue
				}
				calls, err := FindDownstreamCalls(handler.ServiceInfo.Struct.Fields, d.Body, d.Recv)
				if err != nil {
					return false, err
				}
				downstreamCalls[d.Name.Name] = calls
			}
		}

		methods := make(map[string]config.API, len(iface.Methods))
		for methodName := range iface.Methods {
			rate := p.TraceData[iface.Name][methodName]
			if rate == 0 {
				key := iface.Name + "." + methodName
				untraced = append(untraced, key)
				if p.omitUntracedAPIs {
					omitted[key] = true
					continue
				}
			}

			var downstreamServices []config.DownstreamAPI
			for _, downstreamCall := range downstreamCalls[methodName] {
				downstreamServices = append(downstreamServices, config.DownstreamAPI{
					Source:       iface.Name,
					Target:       downstreamCall.ServiceName,
					API:          downstreamCall.MethodName,
					BlockingType: downstreamCall.BlockingType,
				})
			}
			methods[methodName] = config.API{
				ProcessingRate:     rate,
				ServiceTime:        p.ServiceTimeData[iface.Name][methodName],
				DownstreamServices: downstreamServices,
				Timeout:            int(timeout.Milliseconds()),
				Retry:              int(maxRetries),
			}
		}

		p.rep.Servers = append(p.rep.Servers, config.Server{
			Name:       iface.Name,
			APIs:       methods,
			ThreadPool: poolSize,
			QueueSize:  queueSize,
			OrbitSize:  queueSize / 2,
		})
	}
	if len(untraced) > 0 {
		sort.Strings(untraced) // iface.Methods is a map, so order is random
		if !p.omitUntracedAPIs {
			panic(fmt.Sprintf(
				"servicetopology: %d API(s) have no corresponding trace (processing rate is zero): %s.\n"+
					"Either add traces for them, or call WithOmitUntracedAPIs(true) on the ServiceTopologyPass "+
					"to omit these APIs from the generated graph instead.",
				len(untraced), strings.Join(untraced, ", ")))
		}
		slog.Warn("omitting APIs with no trace from service graph", "apis", strings.Join(untraced, ", "))
		p.pruneOmitted(omitted)
	}
	// The application's entry point (config.Source) is derived from the
	// discovered topology itself -- see package topology -- rather than
	// being supplied separately as an input that could drift out of sync.
	// If an explicit entry service was set via WithEntryService, that
	// overrides automatic derivation (needed when the topology has more
	// than one plausible entry point, which automatic derivation can't
	// resolve on its own).
	var derivedSource config.Source
	var err error
	if p.entryService != "" && p.entryAPI != "" {
		derivedSource, err = topology.DeriveSourceForAPI(&p.rep, p.entryService, p.entryAPI)
	} else {
		derivedSource, err = topology.DeriveSource(&p.rep)
	}
	if err != nil {
		return false, err
	}
	p.rep.Source = derivedSource

	// Render an artifact for each requested model kind, not all three
	// unconditionally.
	for _, kind := range p.Kinds {
		switch kind {
		case CTMC:
			// CTMC can only faithfully represent a single linear chain of
			// servers -- it has no notion of branching or fan-in/fan-out --
			// so refuse to generate one for any other shape rather than
			// silently producing a model that doesn't match the real
			// dependency graph.
			if !topology.IsLinear(&p.rep) {
				return false, fmt.Errorf(
					"servicetopology: CTMC model generation requires a linear service topology (every server calls at most one other server, in a single chain from one entry point to one endpoint); the discovered topology is not linear")
			}
			app.Children = append(app.Children, ctmc.NewSpecNode(&p.rep, app.ApplicationName))
		case DES:
			app.Children = append(app.Children, des.NewSpecNode(&p.rep, app.ApplicationName))
		case Koopman:
			app.Children = append(app.Children, koopman.NewSpecNode(&p.rep, app.ApplicationName))
		}
	}

	return true, nil
}

// Implements analysis.IRAnalysisPass
func (p *ServiceTopologyPass) Name() string {
	return "ServiceTopologyPass"
}

// Implements analysis.IRAnalysisPass
func (p *ServiceTopologyPass) ImplementsAnalysisPass() {}

// PrintServiceTopology prints the resolved service dependency graph built by
// this pass's Analyze call, in JSON form. Call it after the wiring spec has
// been built (i.e. after Analyze has run) -- before that, it prints an
// empty topology.
func (p *ServiceTopologyPass) PrintServiceTopology() {
	b, _ := json.MarshalIndent(p.rep, "", " ")
	fmt.Println(string(b))
}

// getProperty resolves a single typed property value from the def named
// handlerName+suffix. It returns a descriptive error -- instead of a
// nil-pointer or type-assertion panic -- if:
//   - no such def exists (the handler is missing the upstream configuration
//     that suffix/propKey comes from, e.g. the workerpool plugin was never
//     applied to it), or
//   - the def exists but doesn't have propKey set, or
//   - propKey's value isn't of the expected type T.
//
// This is what turns "forgot to configure timeouts/retries/workerpool for
// a handler" from a cryptic nil-pointer panic into a clear, actionable
// error message for a first-time user of this pass.
func getProperty[T any](spec wiring.WiringSpec, handlerName, suffix, propKey string) (T, error) {
	var zero T
	def := spec.GetDef(handlerName + suffix)
	if def == nil {
		return zero, fmt.Errorf(
			"servicetopology: handler %q has no %q definition; configure it (e.g. via the corresponding Blueprint plugin) before adding ServiceTopologyPass",
			handlerName, suffix,
		)
	}
	vals, ok := def.Properties[propKey]
	if !ok || len(vals) == 0 {
		return zero, fmt.Errorf(
			"servicetopology: handler %q's %q definition has no %q property set",
			handlerName, suffix, propKey,
		)
	}
	v, ok := vals[0].(T)
	if !ok {
		return zero, fmt.Errorf(
			"servicetopology: handler %q's %q property has type %T, expected %T",
			handlerName, propKey, vals[0], zero,
		)
	}
	return v, nil
}

// getDurationProperty is like getProperty, but for properties stored as a
// parseable duration string (e.g. "500ms").
func getDurationProperty(spec wiring.WiringSpec, handlerName, suffix, propKey string) (time.Duration, error) {
	str, err := getProperty[string](spec, handlerName, suffix, propKey)
	if err != nil {
		return 0, err
	}
	d, err := time.ParseDuration(str)
	if err != nil {
		return 0, fmt.Errorf(
			"servicetopology: handler %q's %q property %q is not a valid duration: %w",
			handlerName, propKey, str, err,
		)
	}
	return d, nil
}
