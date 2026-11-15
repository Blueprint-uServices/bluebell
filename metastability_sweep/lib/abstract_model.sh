#!/usr/bin/env bash

resolve_abstract_model() {
    ABSTRACT_MODEL="${1:-${ABSTRACT_MODEL:-des}}"
    ABSTRACT_MODEL="${ABSTRACT_MODEL,,}"

    case "$ABSTRACT_MODEL" in
        des)
            ABS_SWEEP_SUBDIR="des_sweep"
            ABS_ANALYSIS_SUBDIR="des_analysis"
            ABS_BUILD_SUBDIR="abstract_build"
            ABS_ARTIFACT_GLOB="*_metafor_des_dsl.py"
            ;;
        ctmc)
            ABS_SWEEP_SUBDIR="ctmc_sweep"
            ABS_ANALYSIS_SUBDIR="ctmc_analysis"
            ABS_BUILD_SUBDIR="abstract_build_ctmc"
            ABS_ARTIFACT_GLOB="*_metafor_dsl.py"
            ;;
        *)
            echo "ERROR: abstract_model must be des or ctmc, got '$ABSTRACT_MODEL'" >&2
            exit 1
            ;;
    esac
}
