package metafor

import (
	"fmt"
	"os"
	"path/filepath"

	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/config"
	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/metaforparser"
	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/servicegen"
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

func CreateWorkflow(workflowModulePath, modDir, outDir string, config config.SystemConfig) (map[string][]string, error) {
	if err := os.MkdirAll(filepath.Join(outDir, modDir), 0755); err != nil {
		return map[string][]string{}, fmt.Errorf("failed to create output directory: %w", err)
	}

	depMap, err := servicegen.GenerateServices(config, workflowModulePath, filepath.Join(outDir, modDir))
	if err != nil {
		return map[string][]string{}, fmt.Errorf("failed to generate services: %w", err)
	}

	if err := servicegen.GenerateGoMod(workflowModulePath, filepath.Join(filepath.Join(outDir, modDir), "go.mod")); err != nil {
		return map[string][]string{}, fmt.Errorf("failed to write go.mod: %w", err)
	}
	serviceDependeices := make(map[string][]string)
	for key, value := range depMap {
		for
		serviceDependeices[key]:=

	}
	return depMap, nil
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
