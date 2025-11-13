module github.com/blueprint-uservices/bluebell/examples/bbtomf/wiring

go 1.24.6

require github.com/blueprint-uservices/blueprint/blueprint v0.0.0-20250815220819-bcd4a51069cb
require github.com/blueprint-uservices/bluebell/examples/bbtomf/workflow v0.0.0
require (
	github.com/blueprint-uservices/blueprint/runtime v0.0.0-20250815220819-bcd4a51069cb // indirect
	github.com/go-logr/logr v1.4.3 // indirect
	github.com/go-logr/stdr v1.2.2 // indirect
	github.com/google/uuid v1.6.0 // indirect
	github.com/otiai10/copy v1.14.1 // indirect
	github.com/otiai10/mint v1.6.3 // indirect
	github.com/pkg/errors v0.9.1 // indirect
	go.mongodb.org/mongo-driver v1.17.4 // indirect
	go.opentelemetry.io/auto/sdk v1.1.0 // indirect
	go.opentelemetry.io/otel v1.38.0 // indirect
	go.opentelemetry.io/otel/exporters/stdout/stdoutmetric v1.38.0 // indirect
	go.opentelemetry.io/otel/exporters/stdout/stdouttrace v1.38.0 // indirect
	go.opentelemetry.io/otel/metric v1.38.0 // indirect
	go.opentelemetry.io/otel/sdk v1.38.0 // indirect
	go.opentelemetry.io/otel/sdk/metric v1.38.0 // indirect
	go.opentelemetry.io/otel/trace v1.38.0 // indirect
	golang.org/x/sync v0.17.0 // indirect
	golang.org/x/sys v0.36.0 // indirect
	golang.org/x/tools v0.37.0 // indirect
)

require (
	github.com/blueprint-uservices/bluebell/plugins/metafor v0.0.0-00010101000000-000000000000
	github.com/blueprint-uservices/bluebell/plugins/workerpool v0.0.0-00010101000000-000000000000
	github.com/blueprint-uservices/blueprint/plugins v0.0.0-20250815220819-bcd4a51069cb
	golang.org/x/exp v0.0.0-20251002181428-27f1f14c8bb9 // indirect
	golang.org/x/mod v0.28.0 // indirect
	golang.org/x/text v0.29.0 // indirect
)

replace github.com/blueprint-uservices/bluebell/plugins/metafor => ../../../plugins/metafor

replace github.com/blueprint-uservices/bluebell/plugins/workerpool => ../../../plugins/workerpool
replace github.com/blueprint-uservices/bluebell/examples/bbtomf/workflow => ../workflow
