#!/usr/bin/env bash

ensure_venv() {
        VENV_PYTHON=$(which python3)

    if ! "$VENV_PYTHON" -c "import matplotlib, scipy, numpy, pandas,torch" 2>/dev/null; then
        echo "Installing analysis dependencies " >&2
        "$VENV_PYTHON" -m pip install -q --upgrade pip
        "$VENV_PYTHON" -m pip install -q matplotlib scipy numpy pandas torch
    fi
}
