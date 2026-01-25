package metafor

import (
	"encoding/json"
	"go/ast"
	"os"
	"strings"

	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/config"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/coreplugins/analysis"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/ir"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/wiring"
	"github.com/blueprint-uservices/blueprint/plugins/golang/gocode"
	"github.com/blueprint-uservices/blueprint/plugins/workflow"
	"golang.org/x/exp/slog"
)

var metaforRep config.MetaforConfig

type MetaforTrace struct {
	//First string is a mapping between a [gocode.ServiceInterface.Name] for a given [MetaforClient.Wrapped] instance and its corresponding API's properties
	//Second string is a mapping between the list of methods of a specific [MetaforClient] instance and its API description
	Servers map[string]map[string]API `json:"servers"`
}

type API struct {
	//The processing rate is the number of requests processed per second by an API Endpoint
	ProcessingRate uint64 `json:"processing_rate"`
}

func ParseTrace(traceFile string) (*MetaforTrace, error) {
	traceData := &MetaforTrace{}
	fileBytes, err := os.ReadFile(traceFile)
	if err != nil {
		return nil, err
	}
	err = json.Unmarshal(fileBytes, traceData)
	if err != nil {
		return nil, err
	}
	return traceData, nil
}

type MetaforPass struct {
	TraceData MetaforTrace
}

func NewMetaforPass(traceFile string) analysis.IRAnalysisPass {
	return &MetaforPass{}
}

// Implements analysis.IRAnalysisPass
func (p *MetaforPass) Analyze(spec wiring.WiringSpec, app *ir.ApplicationNode) (bool, error) {
	all_nodes := app.GetAllIRNodes()

	handlers := workflow.FilterWorkflowNodes(all_nodes)

	for _, handler := range handlers {
		iface := handler.ServiceInfo.Iface
		downstreamCalls := make(map[string][]DownstreamCall, 0)
		for _, arg := range handler.ServiceInfo.Constructor.GetArguments() {
			argType := arg.GetType()
			argPackage := strings.Split(argType, ".")[0]

			if !gocode.IsBasicType(argType) && !gocode.IsBuiltinPackage(argPackage) {
				slog.Info("declared as a dependency on Interface", arg.GetType(), iface.Name)

				for _, dec := range handler.ServiceInfo.Struct.File.Ast.Decls {
					d, ok := dec.(*ast.FuncDecl)
					if ok {
						calls, err := FindDownstreamCalls(handler.ServiceInfo.Struct.Fields, d.Body, d.Recv)
						if err != nil {
							return false, err
						}
						downstreamCalls[d.Name.Name] = calls
					}
				}
			}
		}

		var methods = make(map[string]config.API)
		for methodName := range iface.Methods {
			downstreamServices := []config.DownstreamAPI{}
			for _, downstreamCall := range downstreamCalls[methodName] {

				downstreamServices = append(downstreamServices, config.DownstreamAPI{
					Source:       iface.Name,
					Target:       downstreamCall.ServiceName,
					API:          downstreamCall.MethodName,
					BlockingType: downstreamCall.BlockingType,
				})
			}
			methods[methodName] = config.API{
				ProcessingRate:     p.TraceData.Servers[iface.Name][methodName].ProcessingRate,
				DownstreamServices: downstreamServices,
			}
		}
		metaforRep.Servers = append(metaforRep.Servers, config.Server{
			Name: iface.Name,
			APIs: methods,
		})
	}

	// Add the newly built metaforspec node to the application's children
	metaforspec_node := newMetaforSpecNode(&metaforRep, app.ApplicationName)
	app.Children = append(app.Children, metaforspec_node)

	return true, nil
}

// Implements analysis.IRAnalysisPass
func (p *MetaforPass) Name() string {
	return "MetaforPass"
}

// Implements analysis.IRAnalysisPass
func (p *MetaforPass) ImplementsAnalysisPass() {}
