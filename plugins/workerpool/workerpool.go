package workerpool

import (
	"fmt"
	"path/filepath"
	"reflect"

	"github.com/blueprint-uservices/blueprint/blueprint/pkg/blueprint"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/coreplugins/pointer"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/coreplugins/service"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/ir"
	"github.com/blueprint-uservices/blueprint/blueprint/pkg/wiring"
	"github.com/blueprint-uservices/blueprint/plugins/golang"
	"github.com/blueprint-uservices/blueprint/plugins/golang/gocode"
	"github.com/blueprint-uservices/blueprint/plugins/golang/gogen"
	"golang.org/x/exp/slog"
)

var PROP_WORKERPOOL = "Workerpool"
var PROP_QUEUESIZE = "QueueSize"
var IRNODE_WORKERPOOL_SUFFIX = ".workerpool.server"

type serverArgs struct {
	Package         golang.PackageInfo
	Service         *gocode.ServiceInterface
	Iface           *gocode.ServiceInterface
	Name            string
	IfaceName       string
	Imports         *gogen.Imports
	ServerIfaceName string
	QueueSize       uint
	ThreadCount     uint
}

// [Instrument] can be called from the wiring specification to add logging statements to every method in both the server and client side code of Service with `serviceName`.
func Instrument(spec wiring.WiringSpec, serviceName string, threadCount, queueSize uint) {
	// Define the names for the wrapper nodes we are adding to the Blueprint IR
	wrapper_name := serviceName + IRNODE_WORKERPOOL_SUFFIX
	spec.AddProperty(wrapper_name, PROP_WORKERPOOL, threadCount)
	spec.AddProperty(wrapper_name, PROP_QUEUESIZE, queueSize)

	// Get the pointer for the serviceName to ensure that the newly defined wrapper IR node will be attached to the node chain of the desired service
	ptr := pointer.GetPointer(spec, serviceName)
	if ptr == nil {
		slog.Error("Unable to add instrument " + serviceName + " as it is not a pointer. Did you forget to define " + serviceName + "? You can define serviceName using `workflow.Service`")
		return
	}

	serverNext := ptr.AddDstModifier(spec, wrapper_name)

	// Define the IRNode for the wrapper node and add it to the wiring specification
	spec.Define(wrapper_name, &WorkerPoolServerWrapper{}, func(ns wiring.Namespace) (ir.IRNode, error) {
		var server golang.Service
		if err := ns.Get(serverNext, &server); err != nil {
			return nil, blueprint.Errorf("Worker Pool Plugin %s expected %s to be a golang.Service, but encountered %s", wrapper_name, serverNext, err)
		}

		// Instantiate the IRNode
		return newWorkerPoolServerWrapper(wrapper_name, server, threadCount, queueSize)
	})
}

// Blueprint IRNode for representing the wrapper node that instruments every server-side method in the node that gets wrapped
type WorkerPoolServerWrapper struct {
	golang.Service
	golang.GeneratesFuncs
	golang.Instantiable

	InstanceName string
	Wrapped      golang.Service

	outputPackage string
	QueueSize     uint
	ThreadCount   uint
}

// Implements ir.IRNode
func (node *WorkerPoolServerWrapper) ImplementsGolangNode() {}

// Implements ir.IRNode
func (node *WorkerPoolServerWrapper) Name() string {
	return node.InstanceName
}

// Implements ir.IRNode
func (node *WorkerPoolServerWrapper) String() string {
	return node.Name() + " = WorkerPoolServerWrapper(" + node.Wrapped.Name() + ")"
}

// Implements golang.ProvidesInterface
func (node *WorkerPoolServerWrapper) AddInterfaces(builder golang.ModuleBuilder) error {
	return node.Wrapped.AddInterfaces(builder)
}

func newWorkerPoolServerWrapper(name string, server ir.IRNode, threadCount, queueSize uint) (*WorkerPoolServerWrapper, error) {
	serverNode, ok := server.(golang.Service)
	if !ok {
		return nil, blueprint.Errorf("Worker pool server wrapper requires %s to be a golang service but got %s", server.Name(), reflect.TypeOf(server).String())
	}

	node := &WorkerPoolServerWrapper{}
	node.InstanceName = name
	node.Wrapped = serverNode
	node.QueueSize = queueSize
	node.ThreadCount = threadCount
	node.outputPackage = "workerpool"

	return node, nil
}

// Implements service.ServiceNode
func (node *WorkerPoolServerWrapper) GetInterface(ctx ir.BuildContext) (service.ServiceInterface, error) {
	return node.Wrapped.GetInterface(ctx)
}

// Implements golang.GeneratesFuncs
func (node *WorkerPoolServerWrapper) GenerateFuncs(builder golang.ModuleBuilder) error {
	iface, err := golang.GetGoInterface(builder, node)
	if err != nil {
		return err
	}
	return generateServerInstrumentHandler(builder, iface, node.outputPackage, node.ThreadCount, node.QueueSize)
}

// Implements golang.Instantiable
func (node *WorkerPoolServerWrapper) AddInstantiation(builder golang.NamespaceBuilder) error {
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
			Name: fmt.Sprintf("New_%v_WorkerPoolServerWrapper", iface.BaseName),
			Arguments: []gocode.Variable{
				{Name: "ctx", Type: &gocode.UserType{Package: "context", Name: "Context"}},
				{Name: "service", Type: iface},
			},
		},
	}

	return builder.DeclareConstructor(node.InstanceName, constructor, []ir.IRNode{node.Wrapped})
}

func generateServerInstrumentHandler(builder golang.ModuleBuilder, wrapped *gocode.ServiceInterface, outputPackage string, threadCount, queueSize uint) error {
	pkg, err := builder.CreatePackage(outputPackage)
	if err != nil {
		return err
	}

	server := &serverArgs{
		Package:     pkg,
		Service:     wrapped,
		Iface:       wrapped,
		Name:        wrapped.BaseName + "_WorkerPoolServerWrapper",
		IfaceName:   wrapped.Name,
		Imports:     gogen.NewImports(pkg.Name),
		ThreadCount: threadCount,
		QueueSize:   queueSize,
	}

	server.Imports.AddPackages("context", "log", "fmt", "errors", "time")

	slog.Info(fmt.Sprintf("Generating %v/%v", server.Package.PackageName, wrapped.BaseName+"_WorkerPoolServerWrapper"))
	outputFile := filepath.Join(server.Package.Path, wrapped.BaseName+"_WorkerPoolServerWrapper.go")
	return gogen.ExecuteTemplateToFile("WorkerPool", serverWrapperTemplate, server, outputFile)
}

var serverWrapperTemplate = `// Blueprint: Auto-generated by Worker Pool Plugin
package {{.Package.ShortName}}

{{.Imports}}


type Job struct {
	Method          func (context.Context) error
	Context        	context.Context
	Done            chan struct{} 
}

func logQsize(Q chan Job){
	ticker := time.NewTicker(10 * time.Millisecond)
 	defer ticker.Stop()

    start := time.Now()
	for{
		select{
				case <-ticker.C:
					log.Printf("LOG: elapsed=%v queue_size=%d",
					time.Since(start).Seconds(),
					len(Q),
            )
			}
		}
}

func StartWorkerPool(workerCount, queueSize int) chan Job {
	jobQueue := make(chan Job, queueSize)
	
	go logQsize(jobQueue)
	
	for i := 1; i <= workerCount; i++ {
		go func(id int, jobs <-chan Job) { //Read-only channel using <-chan Job instead of chan Job
			for job := range jobs {
				err:=job.Method(job.Context)
				if err!=nil {
					fmt.Println("Error when executing job:",err)
				} else {
                    fmt.Println("Job executed successfully")
                }
				close(job.Done)
			}
		}(i, jobQueue)
	}

	return jobQueue
}
type {{.Name}} struct {
	Service {{.Imports.NameOf .Service.UserType}}
	Queue chan Job
}

func New_{{.Name}}(ctx context.Context, service {{.Imports.NameOf .Service.UserType}}) (*{{.Name}}, error) {
	handler := &{{.Name}}{}
	handler.Service = service
	handler.Queue = StartWorkerPool({{.ThreadCount}},{{.QueueSize}})
	return handler, nil
}

{{$service := .Service.Name -}}
{{$receiver := .Name -}}
{{ range $_, $f := .Service.Methods }}
func (handler *{{$receiver}}) {{$f.Name -}} ({{ArgVarsAndTypes $f "ctx context.Context"}}) ({{RetTypes $f "error"}}) {

	done := make(chan struct{})
	job := Job{Method: handler.Service.{{$f.Name}}, Context:{{ArgVars $f "ctx"}}, Done:done}

	select {
	case handler.Queue <- job:
		<-done // Wait for job to complete
		return nil
	default:
		return errors.New("Job count not be executed successfully")
	}
}
{{end}}
`
