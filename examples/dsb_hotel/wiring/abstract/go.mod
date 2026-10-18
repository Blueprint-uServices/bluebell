module github.com/bluebell/examples/dsb_hotel/wiring/impl

go 1.24.0

require github.com/blueprint-uservices/bluebell/plugins/metafor v0.0.0

require github.com/blueprint-uservices/bluebell/plugins/workerpool v0.0.0 // indirect

require (
	github.com/bluebell/examples/dsb_hotel/wiring v0.0.0
	github.com/blueprint-uservices/blueprint/blueprint v0.0.0-20260810164039-83c6feca6c74
	github.com/blueprint-uservices/blueprint/plugins v0.0.0-20260810164039-83c6feca6c74
)

require (
	github.com/blueprint-uservices/blueprint/examples/dsb_hotel/workflow v0.0.0-20241015110303-ca8bcf724c6d // indirect
	github.com/blueprint-uservices/blueprint/runtime v0.0.0-20260810164039-83c6feca6c74 // indirect
	github.com/blueprint-uservices/sosp_tutorial/hotel/workload v0.0.0-20241101201440-8b04e13b954e // indirect
	github.com/bradfitz/gomemcache v0.0.0-20230905024940-24af94b03874 // indirect
	github.com/go-logr/logr v1.4.1 // indirect
	github.com/go-logr/stdr v1.2.2 // indirect
	github.com/golang/snappy v0.0.4 // indirect
	github.com/hailocab/go-geoindex v0.0.0-20160127134810-64631bfe9711 // indirect
	github.com/klauspost/compress v1.17.8 // indirect
	github.com/montanaflynn/stats v0.7.1 // indirect
	github.com/otiai10/copy v1.14.1 // indirect
	github.com/otiai10/mint v1.6.3 // indirect
	github.com/pkg/errors v0.9.1 // indirect
	github.com/xdg-go/pbkdf2 v1.0.0 // indirect
	github.com/xdg-go/scram v1.1.2 // indirect
	github.com/xdg-go/stringprep v1.0.4 // indirect
	github.com/youmark/pkcs8 v0.0.0-20240424034433-3c2c7870ae76 // indirect
	go.mongodb.org/mongo-driver v1.15.0 // indirect
	go.opentelemetry.io/otel v1.26.0 // indirect
	go.opentelemetry.io/otel/exporters/jaeger v1.17.0 // indirect
	go.opentelemetry.io/otel/exporters/stdout/stdoutmetric v1.26.0 // indirect
	go.opentelemetry.io/otel/exporters/stdout/stdouttrace v1.26.0 // indirect
	go.opentelemetry.io/otel/metric v1.26.0 // indirect
	go.opentelemetry.io/otel/sdk v1.26.0 // indirect
	go.opentelemetry.io/otel/sdk/metric v1.26.0 // indirect
	go.opentelemetry.io/otel/trace v1.26.0 // indirect
	golang.org/x/crypto v0.22.0 // indirect
	golang.org/x/exp v0.0.0-20260112195511-716be5621a96 // indirect
	golang.org/x/mod v0.32.0 // indirect
	golang.org/x/sync v0.19.0 // indirect
	golang.org/x/sys v0.40.0 // indirect
	golang.org/x/text v0.33.0 // indirect
	golang.org/x/tools v0.41.0 // indirect
	gonum.org/v1/gonum v0.15.1 // indirect
)

replace github.com/bluebell/examples/dsb_hotel/wiring => ../

replace github.com/blueprint-uservices/bluebell/plugins/metafor => ../../../../plugins/metafor

replace github.com/blueprint-uservices/bluebell/plugins/workerpool => ../../../../plugins/workerpool
