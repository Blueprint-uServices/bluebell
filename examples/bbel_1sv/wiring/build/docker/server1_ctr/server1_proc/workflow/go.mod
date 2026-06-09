module github.com/blueprint-uservices/bluebell/examples/bbtomf/workflow

go 1.21

require (
	github.com/blueprint-uservices/blueprint/runtime v0.0.0-20240118214956-4c7cf2978ee5
	golang.org/x/text v0.13.0
)

replace blueprint/goproc/server1_proc => ../server1_proc
