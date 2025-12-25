// Package metafor provides a plugin to generate and include a metafor analyzer instance in a Blueprint application.
//
// # Wiring Spec Usage
//
// To instantiate a metafor container:
//
//	service_name := metafor.Convert(spec, <service_name>)
//
// # Artifacts Generated
//
//  1. The package generates a metafor .
//
// [metafor]: github.com/blueprint-uservices/bluebell/plugins/metafor
package metafor

import (
	"encoding/json"
	"fmt"
	"log/slog"
	"os"
	"path/filepath"

	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/config"
	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/metaforparser"
	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/servicegen"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/blueprint"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/coreplugins/pointer"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/ir"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/wiring"
	"github.com/blueprint-uservices/blueprint/plugins/golang"
)

var metaforRep config.MetaforConfig

func ParseMetaforSpec(filePath string) (config.MetaforConfig, error) {
	return metaforparser.ParseIntoConfig(filePath)
}

func addServiceToSpec(spec wiring.WiringSpec, dynSpec servicegen.ServiceData, pkgName, serviceName, serviceType, output_dir string, serviceArgs ...string) string {
	handlerName := serviceName + ".handler"

	spec.Define(handlerName, &dynamicWorkflowHandler{}, func(ns wiring.Namespace) (ir.IRNode, error) {
		// Create the IR node for the handler
		handler := &dynamicWorkflowHandler{}
		handler.Spec = &dynSpec
		if err := handler.Init(pkgName, serviceName, serviceType, output_dir); err != nil {
			return nil, err
		}

		// Derive constructorArgs from spec dependencies

		handler.Args = make([]ir.IRNode, len(dynSpec.Dependencies))
		i := 0
		ordered_deps := dynSpec.Dependencies
		for _, arg := range ordered_deps {
			if err := ns.Get(arg.InstanceName+".client", &handler.Args[i]); err != nil {
				return nil, err
			}
			i++
		}

		return handler, nil
	})

	ptr := pointer.CreatePointer[*dynamicWorkflowNode](spec, serviceName, handlerName)

	// Add a "service.client" node for convenience
	clientName := serviceName + ".client"
	clientNext := ptr.AddSrcModifier(spec, clientName)
	spec.Define(clientName, &dynamicWorkflowClient{}, func(ns wiring.Namespace) (ir.IRNode, error) {
		client := &dynamicWorkflowClient{}
		client.Spec = &dynSpec
		if err := client.Init(pkgName, clientName, serviceType, output_dir); err != nil {
			return nil, err
		}
		return client, ns.Get(clientNext, &client.Wrapped)
	})
	return serviceName
}

func CreateWorkflow(
	spec wiring.WiringSpec,
	moduleName, outDir string,
	services []servicegen.ServiceData,
) ([]string, error) {

	// Ensure output directory exists
	if err := os.MkdirAll(outDir, 0755); err != nil {
		return nil, fmt.Errorf("failed to create output directory: %w", err)
	}

	// Generate code for provided services
	if err := servicegen.GenerateServicesFromData(services, outDir); err != nil {
		return nil, fmt.Errorf("failed to generate service files: %w", err)
	}

	// Generate go.mod
	if err := servicegen.GenerateGoMod(moduleName, filepath.Join(outDir, "go.mod")); err != nil {
		return nil, fmt.Errorf("failed to write go.mod: %w", err)
	}

	// Build wiring spec for each service
	serviceNames := make([]string, 0, len(services))
	for _, serviceSpec := range services {
		serviceType := serviceSpec.InterfaceName
		var args []string
		for _, dep := range serviceSpec.Dependencies {
			args = append(args, dep.InterfaceName)
		}

		updatedName := addServiceToSpec(
			spec,
			serviceSpec,
			serviceSpec.PackageName,
			serviceSpec.ServiceName,
			serviceType,
			outDir,
			args...,
		)

		serviceNames = append(serviceNames, updatedName)
	}

	return serviceNames, nil
}

func Convert(spec wiring.WiringSpec, serviceName, traceFile string) string {

	clientWrapper := serviceName + ".client.metafor"

	ptr := pointer.GetPointer(spec, serviceName)
	if ptr == nil {
		slog.Error("Unable to add metafor to " + serviceName + " as it is not a pointer")
	}

	clientNext := ptr.AddDstModifier(spec, clientWrapper)
	spec.Define(clientWrapper, &MetaforClient{}, func(ns wiring.Namespace) (ir.IRNode, error) {
		var wrapped golang.Service

		if err := ns.Get(clientNext, &wrapped); err != nil {
			return nil, blueprint.Errorf("Metafor %s expected %s to be a golang.Service, but encountered %s", clientWrapper, clientNext, err)
		}

		return newMetaforClient(clientWrapper, wrapped, &metaforRep, traceFile)
	})
	return serviceName
}

func PrintMetaforRep() {
	b, _ := json.MarshalIndent(metaforRep, "", " ")
	fmt.Println(string(b))
}
