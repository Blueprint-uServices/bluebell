module github.com/blueprint-uservices/bluebell/examples/bbel_des/workload

go 1.22

replace github.com/blueprint-uservices/bluebell/examples/bbel_des/workflow => ../workflow

require github.com/blueprint-uservices/bluebell/examples/bbel_des/workflow v0.0.0

require github.com/blueprint-uservices/blueprint/runtime v0.0.0-20260621220031-8ce9074a5ddc

require (
	golang.org/x/exp v0.0.0-20240416160154-fe59bbe5cc7f // indirect
	gonum.org/v1/gonum v0.15.1 // indirect
)
