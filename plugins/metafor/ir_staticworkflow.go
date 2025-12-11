package metafor

import (
	"encoding/json"
	"fmt"
	"go/ast"
	"os"
	"reflect"
	"strings"

	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/config"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/blueprint"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/coreplugins/service"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/ir"
	"github.com/blueprint-uservices/blueprint/plugins/golang"
	"github.com/blueprint-uservices/blueprint/plugins/golang/gocode"
	"github.com/blueprint-uservices/blueprint/plugins/golang/goparser"
	"github.com/blueprint-uservices/blueprint/plugins/workflow/workflowspec"
	"golang.org/x/exp/slog"
)

type MetaforTrace struct {
	//First string is a mapping between a [MetaforClient.InstanceName] and its corresponding API's properties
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

// For now,
func MatchStructToIface(structs map[string]*goparser.ParsedStruct, interfaces map[string]*goparser.ParsedInterface) map[string]string {
	result := make(map[string]string, len(interfaces))

	for _, strct := range structs {
		for _, iface := range interfaces {
			if len(strct.Methods) < len(iface.Methods) {
				continue
			}
			implements := true
			for m := range iface.Methods {
				if _, ok := strct.Methods[m]; !ok {
					implements = false
					break
				}
			}
			if implements {
				result[iface.Name] = strct.Name
			}
		}
	}
	return result
}

// Blueprint IR node representing a Metafor node
type MetaforClient struct {
	golang.Service
	golang.GeneratesFuncs
	golang.Instantiable

	InstanceName  string
	Wrapped       golang.Service
	TimeoutValue  *ir.IRValue
	outputPackage string
	MetaforRep    *config.MetaforConfig
	TraceData     *MetaforTrace
}

func newMetaforClient(name string, server ir.IRNode, metaforRep *config.MetaforConfig, traceFile string) (*MetaforClient, error) {
	serverNode, is_callable := server.(golang.Service)
	if !is_callable {
		return nil, blueprint.Errorf("newMetaforClient|Metafor server wrapper requires %s to be a golang service but got %s", server.Name(), reflect.TypeOf(server).String())
	}

	node := &MetaforClient{}
	node.InstanceName = name
	node.Wrapped = serverNode
	node.outputPackage = "metafor"
	node.MetaforRep = metaforRep
	if traceFile != "" {
		td, err := ParseTrace(traceFile)
		if err != nil {
			return nil, blueprint.Errorf("newMetaforClient|Unable to parse trace file:%s|%s", traceFile, err.Error())
		} else {
			node.TraceData = td

		}
	}
	return node, nil
}

// Implements ir.IRNode
func (node *MetaforClient) ImplementsGolangNode() {}

// Implements golang.Service
func (node *MetaforClient) ImplementsGolangService() {}

// Implements ir.IRNode
func (node *MetaforClient) Name() string {
	return node.InstanceName
}

// Implements ir.IRNode
func (node *MetaforClient) String() string {
	return node.Name() + " = MetaforClient(" + node.Wrapped.Name() + ")"
}

// Implements golang.Service
func (node *MetaforClient) AddInterfaces(builder golang.ModuleBuilder) error {
	return node.Wrapped.AddInterfaces(builder)
}

// Implements golang.Service
func (node *MetaforClient) GetInterface(ctx ir.BuildContext) (service.ServiceInterface, error) {
	return node.Wrapped.GetInterface(ctx)
}

// Implements golang.GeneratesFuncs
func (node *MetaforClient) GenerateFuncs(builder golang.ModuleBuilder) error {
	if builder.Visited(node.InstanceName + ".generateFuncs") {
		return nil
	}

	iface, err := golang.GetGoInterface(builder, node)
	if err != nil {
		return err
	}
	module, err := goparser.FindPackageModule(iface.Package)
	if err != nil {
		return err
	}
	moduleSet := goparser.New(nil)
	//There should be a better way of doing this. Idk what it is.
	parsedModule, err := moduleSet.AddModule(module.GoModule.Dir)
	if err != nil {
		return err
	}
	// fmt.Println(parsedModule)
	service, err := workflowspec.GetServiceByName(iface.Package, iface.Name)
	if err != nil {
		return err
	}
	ifaceMap := MatchStructToIface(parsedModule.Packages[iface.Package].Structs, parsedModule.Packages[iface.Package].Interfaces)
	srcServiceFields := parsedModule.Packages[iface.Package].Structs[ifaceMap[iface.BaseName]].Fields

	//service.Iface.Methods
	for _, arg := range service.Constructor.GetArguments() {
		argType := arg.GetType()
		argPackage := strings.Split(argType, ".")[0]
		if !gocode.IsBasicType(argType) && !gocode.IsBuiltinPackage(argPackage) {
			slog.Info("%s declared as a dependency on Interface %s", arg.GetType(), iface.BaseName)

			// targetService, err := workflowspec.GetServiceByName(iface.Package, argIface)
			// if err != nil {
			// 	return err
			// }

			for _, dec := range service.Iface.File.Ast.Decls {
				d, ok := dec.(*ast.FuncDecl)
				if ok {
					// idx := slices.IndexFunc(maps.Keys(iface.Methods, func(method gocode.Func) bool { return c.Key == "key1" })

					// fmt.Println(tgtServiceFields)
					FindDownstreamCalls(srcServiceFields, d.Body, d.Recv)
				}
			}
		}
	}

	var methods = make(map[string]config.API)
	for methodName := range iface.Methods {

		methods[methodName] = config.API{
			ProcessingRate:     node.TraceData.Servers[node.InstanceName][methodName].ProcessingRate,
			DownstreamServices: []config.DownstreamAPI{},
		}

	}

	metaforRep.Servers = append(metaforRep.Servers, config.Server{
		Name: node.InstanceName,
		APIs: methods,
	})

	return generateClient(builder, iface, node.outputPackage)
}

// Implements golang.Instantiable
func (node *MetaforClient) AddInstantiation(builder golang.NamespaceBuilder) error {
	if builder.Visited(node.InstanceName) {
		return nil
	}

	iface, err := golang.GetGoInterface(builder, node.Wrapped)
	if err != nil {
		return err
	}

	constructor := &gocode.Constructor{
		Package: builder.Module().Info().Name + "/" + node.outputPackage,
		Func: gocode.Func{
			Name: fmt.Sprintf("New_%v_MetaforClient", iface.BaseName),
			Arguments: []gocode.Variable{
				{Name: "ctx", Type: &gocode.UserType{Package: "context", Name: "Context"}},
				{Name: "client", Type: iface},
			},
		},
	}
	return builder.DeclareConstructor(node.InstanceName, constructor, []ir.IRNode{node.Wrapped})
}
