# `build_abstract.sh`

## Purpose

Stage 0b of the metastability pipeline. Builds the Metafor DES abstract
model artifact (the `*_metafor_des_dsl.py` script `sweep_abstract.sh`
drives) from the project's wiring directory. The trace file it's built from
lives at a fixed, convention-based path — `<WIRING_DIR>/abstract/ptraces.json`
— rather than being passed as an argument or read from `sweep.config.json`:
`discover_peak.sh` (stage 0) places it there automatically after capturing
and processing a Jaeger trace, so this script never needs a path handed to
it at all.

## Usage

```
build_abstract.sh -s WIRING_DIR -r RESULTS_DIR
```

Prints the path to the built `*_metafor_des_dsl.py` script on stdout.

## Line-by-line notes

- **Lines 24–27**: checked up front, since a missing `abstract/main.go`
  would otherwise surface later as a more confusing `go run` failure.
- **Lines 32–37**: verifies that the generated `ptraces.json` artifact exists
  beside `abstract/main.go`. The path is used only for validating the artifact;
  it is never passed to the Go program.
- **Lines 33–39**: if it's missing, the error names the exact expected
  path and points at `discover_peak.sh` as the way to produce it
  automatically (or place one there by hand).
- **Line 49**: the actual build — `go run abstract/main.go` is the
  `metafor.NewServiceTopologyPass` entry point from the wiring project. Only
  the spec (`-w`) and output directory (`-o`) are supplied; `main.go` loads
  `ptraces.json` from its own `abstract/` directory.
- **Lines 51–56**: after the build, searches for the generated DES script
  by its `*_metafor_des_dsl.py` naming convention rather than assuming a
  fixed path, since the exact filename depends on the app name. If none is
  found, the likely cause (DES not in the spec's requested `ModelKind`
  list) is included in the error rather than just "not found".

## Service-time sidecar

- **Lines 40–42**: warns if `<WIRING_DIR>/abstract/ptraces.service_time.json`
  is missing. The build still succeeds, but the generated DES script then uses
  observed throughput as the per-server service rate instead of the measured
  exclusive handler time.

## Model selection

- **Line 30**: `--model des|ctmc` (default: config, then `des`) decides what is built.
- **Line 48**: the model is handed to `abstract/main.go` through the `METAFOR_MODELS` environment variable. A wiring
  main reads it with `metafor.ModelKindsFromEnv("METAFOR_MODELS", metafor.DES)`, so one wiring serves both models and
  defaults to DES when the variable is unset. A main that does not call it always builds DES.
- **Lines 53–57**: the artifact is found by the model's glob. The CTMC model needs a linear chain of services; the plugin
  refuses a fan-out topology with an error, which stops the build.
