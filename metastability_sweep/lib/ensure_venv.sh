#!/usr/bin/env bash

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
