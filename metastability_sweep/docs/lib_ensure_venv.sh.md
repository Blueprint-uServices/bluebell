# `lib/ensure_venv.sh`

## Purpose (function `ensure_venv`, lines 3–19)

Bootstraps a Python venv with the dependencies `analyse_des.py` /
`analyse_sweep.py` need (`matplotlib`, `scipy`, `numpy`, `pandas`),
matching the reference `sweep.sh`'s own dependency setup. Both
`sweep_abstract.sh` and `sweep_real.sh` source this file and call
`ensure_venv` once before invoking their respective analysis script,
rather than each assuming those packages are already available in the
caller's environment.

## Signature

```
ensure_venv WIRING_DIR
```

Creates/reuses `<WIRING_DIR>/.venv` and sets `VENV_PYTHON` to its absolute
`python3` path.

## Line-by-line notes

- **Lines 7–10**: only creates the venv if it doesn't already exist
  (checked via the presence of an executable `python3` inside it) —
  re-running a stage doesn't recreate the venv from scratch every time.
- **Line 12**: `VENV_PYTHON` is the one output of this function; callers
  use it (e.g. `"$VENV_PYTHON" analyse_sweep.py ...`) instead of a bare
  `python3`, so the analysis scripts always run against the dependencies
  this function just ensured are present.
- **Lines 14–18**: skips the (slow) `pip install` if the four required
  packages already import successfully in the venv, so re-running a stage
  repeatedly doesn't reinstall every time.
