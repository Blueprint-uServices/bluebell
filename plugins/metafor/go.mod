module github.com/blueprint-uservices/bluebell/plugins/metafor

go 1.24.0

require (
	github.com/blueprint-uservices/bluebell/plugins/workerpool v0.0.0
	github.com/blueprint-uservices/blueprint/blueprint v0.0.0-20260123095431-725863e3b8fa
	github.com/blueprint-uservices/blueprint/plugins v0.0.0-20260123095431-725863e3b8fa
	golang.org/x/exp v0.0.0-20260112195511-716be5621a96
	golang.org/x/text v0.33.0
)

require (
	github.com/otiai10/copy v1.14.1 // indirect
	github.com/otiai10/mint v1.6.3 // indirect
	golang.org/x/mod v0.32.0 // indirect
	golang.org/x/sync v0.19.0 // indirect
	golang.org/x/sys v0.40.0 // indirect
	golang.org/x/tools v0.41.0 // indirect
)

replace github.com/blueprint-uservices/bluebell/plugins/workerpool => ../workerpool
