package metafor

import (
	"fmt"
	"os"
	"path/filepath"

	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/config"
	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/metaforparser"
	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/servicegen"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/coreplugins/pointer"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/ir"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/wiring"
)

func ParseMetaforSpec(filePath string) (config.SystemConfig, error) {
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

// func CreateWorkflow(spec wiring.WiringSpec, moduleName, outDir string, config config.SystemConfig) ([]string, error) {

// 	if err := os.MkdirAll(outDir, 0755); err != nil {
// 		return []string{}, fmt.Errorf("failed to create output directory: %w", err)
// 	}
// 	if err := servicegen.ValidateConfig(config); err != nil {
// 		return []string{}, fmt.Errorf("configuration validation failed: %w", err)
// 	}

// 	services, err := servicegen.GenerateServiceData(config, moduleName)
// 	if err != nil {
// 		return nil, fmt.Errorf("failed to parse service data: %w", err)
// 	}

// 	if err := servicegen.GenerateServicesFromData(services, outDir); err != nil {
// 		return nil, fmt.Errorf("failed to generate service files: %w", err)
// 	}

// 	if err := servicegen.GenerateGoMod(moduleName, filepath.Join(outDir, "go.mod")); err != nil {
// 		return []string{}, fmt.Errorf("failed to write go.mod: %w", err)
// 	}

// 	service_names := make([]string, 0)

// 	for _, service_spec := range services {

// 		serviceType := service_spec.InterfaceName
// 		var args []string
// 		for _, dependency := range service_spec.Dependencies {
// 			args = append(args, dependency.InterfaceName)
// 		}
// 		updated_name := addServiceToSpec(spec, service_spec, service_spec.PackageName, service_spec.ServiceName, serviceType, outDir, args...)
// 		service_names = append(service_names, updated_name)

// 	}
// 	return service_names, nil
// }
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
