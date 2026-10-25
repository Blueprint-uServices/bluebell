# `lib/ensure_venv.sh`

## Purpose (function `ensure_venv`, lines 3–19)

Bootstraps a Python venv with the dependencies `analyse_des.py` /
`analyse_sweep.py` need (`matplotlib`, `scipy`, `numpy`, `pandas`),
matching the reference `sweep.sh`'s own dependency setup. Both
`sweep_abstract.sh` and `sweep_real.sh` source this file and call
`ensure_venv` once before invoking their respective analysis script,
rather than each assuming those packages are already available in the
caller's environment.
