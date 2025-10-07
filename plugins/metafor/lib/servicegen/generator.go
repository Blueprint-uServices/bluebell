package servicegen

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"text/template"

	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/config"
	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/utils"
)

type ServiceData struct {
	PackageName       string
	ServiceName       string
	InterfaceName     string
	ImplName          string
	Constructor       string
	Methods           []MethodData
	Dependencies      []Dependency
	MethodDownstreams map[string][]DownstreamCall
	Imports           []string
}

type MethodData struct {
	Name          string
	SleepDuration float32
}

// Defines how a dependency is declared as an argument to constructor
type Dependency struct {
	InterfaceName string
	InstanceName  string
}

// Gives syntax for calling API in methods
type DownstreamCall struct {
	InstanceName string
	APIName      string
}

func ValidateConfig(cfg config.SystemConfig) error {

	for _, server := range cfg.Servers {

		if !utils.IsValidModulePath(server.Name) {
			return fmt.Errorf("%s is not a valid server name, valid characters for a server name: ASCII letters, digits, '-', '.', '_', '~'", server.Name)
		}

		for apiName, _ := range server.APIs {
			if !utils.IsValidExportableFuncName(apiName) {
				return fmt.Errorf("%s is not a valid Endpoint name, valid characters for a server name: ASCII letters, digits, '-', '.', '_', '~', and the first letter must be uppercase", apiName)
			}
		}
	}

	return nil
}
func GenerateServices(cfg config.SystemConfig, moduleName, outDir string) ([]ServiceData, error) {
	tmpl := template.Must(template.New("service").Parse(ServiceSpecTemplate))
	serverMap := map[string]config.Server{}
	services := []ServiceData{}
	for _, s := range cfg.Servers {
		serverMap[s.Name] = s
	}

	for _, server := range cfg.Servers {
		depMap := map[string]Dependency{}

		serviceName := server.Name
		serviceDir := outDir
		if err := os.MkdirAll(serviceDir, 0755); err != nil {
			return []ServiceData{}, err
		}

		methodDownstreams := map[string][]DownstreamCall{}
		var methods []MethodData

		for apiName, apiCfg := range server.APIs {
			methodName := utils.ToTitle(apiName)
			var downstreamCalls []DownstreamCall

			for _, ds := range apiCfg.DownstreamServices {
				targetService := ds.Target
				if targetService == "" {
					continue
				}

				instanceName := strings.ToLower(targetService)

				if _, ok := depMap[targetService]; !ok && targetService != serviceName {
					depMap[targetService] = Dependency{
						InterfaceName: fmt.Sprintf("Iface%s", utils.ToTitle(targetService)),
						InstanceName:  instanceName,
					}
				}

				downstreamCalls = append(downstreamCalls, DownstreamCall{
					InstanceName: instanceName,
					APIName:      methodName,
				})
			}

			if len(downstreamCalls) > 0 {
				methodDownstreams[methodName] = downstreamCalls
			}

			methods = append(methods, MethodData{
				Name:          methodName,
				SleepDuration: 1 / float32(apiCfg.ProcessingRate) * 1000,
			})
		}

		deps := make([]Dependency, 0, len(depMap))
		for _, d := range depMap {
			deps = append(deps, d)
		}

		serviceData := ServiceData{
			PackageName:       moduleName,
			ServiceName:       serviceName,
			InterfaceName:     fmt.Sprintf("Iface%s", utils.ToTitle(serviceName)),
			ImplName:          fmt.Sprintf("Impl%s", utils.ToTitle(serviceName)),
			Constructor:       fmt.Sprintf("New%s", utils.ToTitle(serviceName)),
			Methods:           methods,
			Dependencies:      deps,
			MethodDownstreams: methodDownstreams,
		}
		b, _ := json.MarshalIndent(serviceData, "", "  ")
		fmt.Println(string(b))
		serviceFile := filepath.Join(serviceDir, serviceName+".go")
		f, err := os.Create(serviceFile)
		if err != nil {
			return []ServiceData{}, err
		}
		defer f.Close()

		if err := tmpl.Execute(f, serviceData); err != nil {
			return []ServiceData{}, err
		}

		fmt.Println("Generated:", serviceFile)
		//Add dependency to list of dependencies for given service
		services = append(services, serviceData)

	}

	return services, nil
}

type ModFileData struct {
	ModuleName string
}

func GenerateGoMod(moduleName, path string) error {
	tmpl := template.Must(template.New("gomod").Parse(GoModTemplate))
	f, err := os.Create(path)
	if err != nil {
		return err
	}
	defer f.Close()
	if err := tmpl.Execute(f, ModFileData{
		ModuleName: moduleName,
	}); err != nil {
		return err
	}

	fmt.Println("Generated:", path)
	return nil
}
