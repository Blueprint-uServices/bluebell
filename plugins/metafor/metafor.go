package metafor

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"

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
func RunWiringGeneration(configPath, rootModuleName, workflowModulePath, outputDir string, config config.SystemConfig) error {
	// if err := wiringgen.GenerateWiringSpec(config, workflowModulePath, outputDir+"/wiring"); err != nil {
	// 	return fmt.Errorf("failed to generate wiring spec: %w", err)
	// }
	// fmt.Println("Wiring spec generated at", filepath.Join(outputDir, "wiring", "specs", "docker.go"))

	// // Also generate wiring/main.go
	// err := wiringgen.GenerateBlueprintMainFile(
	// 	outputDir+"/wiring",            // directory to write main.go
	// 	rootModuleName,                 // app name
	// 	workflowModulePath,             // workflow spec module path
	// 	rootModuleName+"/wiring/specs", // wiring spec import path
	// 	"Docker",                       // spec variable name
	// )
	// if err != nil {
	// 	return fmt.Errorf("failed to generate main.go: %w", err)
	// }
	// fmt.Println("main.go generated at", filepath.Join(outputDir, "main.go"))
	// if err := wiringgen.GenerateGoMod(rootModuleName+"/wiring", workflowModulePath, filepath.Join(outputDir, "wiring", "go.mod")); err != nil {
	// 	return fmt.Errorf("failed to generate go.mod: %w", err)
	// }
	// fmt.Println("go.mod generated at", filepath.Join(outputDir, "go.mod"))

	return nil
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
			if err := ns.Get(strings.Split(arg.InterfaceName, ".")[0], &handler.Args[i]); err != nil {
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

func CreateWorkflow(spec wiring.WiringSpec, packagePath, moduleName, outDir string, config config.SystemConfig) ([]string, error) {

	if err := os.MkdirAll(filepath.Join(outDir, moduleName), 0755); err != nil {
		return []string{}, fmt.Errorf("failed to create output directory: %w", err)
	}

	all_services, err := servicegen.GenerateServices(config, packagePath+"/"+moduleName, filepath.Join(outDir, moduleName))
	if err != nil {
		return []string{}, fmt.Errorf("failed to generate services: %w", err)
	}

	if err := servicegen.GenerateGoMod(packagePath+"/"+moduleName, filepath.Join(filepath.Join(outDir, moduleName), "go.mod")); err != nil {
		return []string{}, fmt.Errorf("failed to write go.mod: %w", err)
	}

	service_names := make([]string, 0)

	b, _ := json.MarshalIndent(all_services, "", "  ")
	fmt.Println(string(b))
	for _, service_spec := range all_services {
		serviceType := service_spec.InterfaceName
		var args []string
		for _, dependency := range service_spec.Dependencies {
			args = append(args, strings.Split(dependency.InterfaceName, ".")[1]) //TODO: Fix naming conventions, and add checks to reject service generation if service name contains fullstops.
		}
		updated_name := addServiceToSpec(spec, service_spec, service_spec.PackageName, service_spec.ServiceName, serviceType, filepath.Join(outDir, moduleName), args...)
		service_names = append(service_names, updated_name)

	}
	return service_names, nil
}

// func InstrumentMetaforSpec(outputPath string, configPath string) error {

// 	// Validate the config path
// 	if _, err := os.Stat(configPath); os.IsNotExist(err) {
// 		return fmt.Errorf("config file not found: %s", configPath)
// 	}

// 	workflowModuleName := "workflow"
// 	outputDir := "output"
// 	rootModuleName := "metaforsim"
// 	fmt.Println("Starting service generation...")
// 	if err := genservices.RunServiceGeneration(rootModuleName+"/"+workflowModuleName, configPath, workflowModuleName, outputDir); err != nil {
// 		return fmt.Errorf("service generation failed: %w", err)
// 	}
// 	fmt.Println("Service generation complete.")

// 	fmt.Println("Starting wiring spec generation...")
// 	if err := genwiring.RunWiringGeneration(configPath, rootModuleName, rootModuleName+"/"+workflowModuleName, outputDir); err != nil {
// 		return fmt.Errorf("wiring generation failed: %w", err)
// 	}

// 	return nil
// }
