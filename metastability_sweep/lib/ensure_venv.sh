#!/usr/bin/env bash
#
# lib/ensure_venv.sh
#
# Bootstraps a python venv with the dependencies analyse_des.py /
# analyse_sweep.py need (matplotlib, scipy, numpy, pandas), matching the
# reference sweep.sh's dependency setup. Both sweep_abstract.sh and
# sweep_real.sh source this and call ensure_venv once before invoking their
# respective analysis script, rather than each assuming those packages are
# already available in the caller's environment.
#
# ensure_venv WIRING_DIR
#
# Creates/reuses "<WIRING_DIR>/.venv" and sets VENV_PYTHON to its absolute
# python3 path. Skips the (slow) pip install if the venv already has these
# packages, so re-running a stage repeatedly doesn't reinstall every time.
ensure_venv() {
    local wiring_dir="$1"
    local venv_dir="${wiring_dir}/.venv"

    if [[ ! -x "${venv_dir}/bin/python3" ]]; then
        echo "Creating venv at ${venv_dir} ..." >&2
        python3 -m venv "$venv_dir"
    fi

    VENV_PYTHON="${venv_dir}/bin/python3"

    if ! "$VENV_PYTHON" -c "import matplotlib, scipy, numpy, pandas" 2>/dev/null; then
        echo "Installing analysis dependencies into ${venv_dir} ..." >&2
        "$VENV_PYTHON" -m pip install -q --upgrade pip
        "$VENV_PYTHON" -m pip install -q matplotlib scipy numpy pandas
    fi
}
