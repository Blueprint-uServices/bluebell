module github.com/blueprint-uservices/bluebell/examples/bbel_des/wiring/abstract

go 1.24.0

require github.com/blueprint-uservices/blueprint/blueprint v0.0.0-20260123095431-725863e3b8fa

require github.com/blueprint-uservices/bluebell/examples/bbel_des/workflow v0.0.0 // indirect

require github.com/blueprint-uservices/bluebell/examples/bbel_des/workload v0.0.0 // indirect

require github.com/blueprint-uservices/bluebell/examples/bbel_des/wiring v0.0.0

require github.com/blueprint-uservices/bluebell/plugins/metafor v0.0.0

require github.com/blueprint-uservices/blueprint/plugins v0.0.0-20260621220031-8ce9074a5ddc

require (
	github.com/blueprint-uservices/bluebell/plugins/workerpool v0.0.0 // indirect
	github.com/blueprint-uservices/blueprint/runtime v0.0.0-20260621220031-8ce9074a5ddc // indirect
	github.com/go-logr/logr v1.4.1 // indirect
	github.com/go-logr/stdr v1.2.2 // indirect
	github.com/otiai10/copy v1.14.1 // indirect
	github.com/otiai10/mint v1.6.3 // indirect
	github.com/pkg/errors v0.9.1 // indirect
	go.mongodb.org/mongo-driver v1.15.0 // indirect
	go.opentelemetry.io/otel v1.26.0 // indirect
	go.opentelemetry.io/otel/exporters/jaeger v1.17.0 // indirect
	go.opentelemetry.io/otel/exporters/stdout/stdoutmetric v1.26.0 // indirect
	go.opentelemetry.io/otel/exporters/stdout/stdouttrace v1.26.0 // indirect
	go.opentelemetry.io/otel/metric v1.26.0 // indirect
	go.opentelemetry.io/otel/sdk v1.26.0 // indirect
	go.opentelemetry.io/otel/sdk/metric v1.26.0 // indirect
	go.opentelemetry.io/otel/trace v1.26.0 // indirect
	golang.org/x/exp v0.0.0-20260112195511-716be5621a96 // indirect
	golang.org/x/mod v0.32.0 // indirect
	golang.org/x/sync v0.19.0 // indirect
	golang.org/x/sys v0.40.0 // indirect
	golang.org/x/text v0.33.0 // indirect
	golang.org/x/tools v0.41.0 // indirect
	gonum.org/v1/gonum v0.15.1 // indirect
)

replace github.com/blueprint-uservices/bluebell/plugins/metafor => ../../../../plugins/metafor

replace github.com/blueprint-uservices/bluebell/plugins/workerpool => ../../../../plugins/workerpool

replace github.com/blueprint-uservices/bluebell/examples/bbel_des/workflow => ../../workflow

replace github.com/blueprint-uservices/bluebell/examples/bbel_des/workload => ../../workload

replace github.com/blueprint-uservices/bluebell/examples/bbel_des/wiring => ../
