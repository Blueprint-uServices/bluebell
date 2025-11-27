package metafor

import (
	"fmt"
	"maps"
	"reflect"

	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/config"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/blueprint"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/coreplugins/service"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/ir"
	"github.com/blueprint-uservices/blueprint/plugins/golang"
	"github.com/blueprint-uservices/blueprint/plugins/golang/gocode"
)

// Blueprint IR node representing a Timeout node
type MetaforClient struct {
	golang.Service
	golang.GeneratesFuncs
	golang.Instantiable

	InstanceName string
	Wrapped      golang.Service

	TimeoutValue  *ir.IRValue
	outputPackage string
	MetaforRep    *config.MetaforConfig
}

func newMetaforClient(name string, server ir.IRNode, metaforRep *config.MetaforConfig) (*MetaforClient, error) {
	serverNode, is_callable := server.(golang.Service)
	if !is_callable {
		return nil, blueprint.Errorf("metafor server wrapper requires %s to be a golang service but got %s", server.Name(), reflect.TypeOf(server).String())
	}

	node := &MetaforClient{}
	node.InstanceName = name
	node.Wrapped = serverNode
	node.outputPackage = "metafor"
	node.MetaforRep = metaforRep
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
	var methods = make(map[string]config.API)
	for methodName := range maps.Keys(iface.Methods) {

		methods[methodName] = config.API{
			ProcessingRate:     1,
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
