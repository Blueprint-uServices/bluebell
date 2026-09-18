# `select_configs.py`

## Purpose

Stage 2 of the metastability pipeline. Reads the `classification_results.csv`
produced by `sweep_abstract.sh` (via `analyse_des.py`) and selects every
`(rho, fault_duration)` configuration the abstract model flagged as
`vulnerable` or `metastable` — the two states worth confirming against the
real system: metastable is the failure mode itself, vulnerable is "handles
the load, but hasn't shown it recovers" and so is a candidate for tipping
into metastability under the real system's actual (imperfectly-modeled)
behavior.

`stable` configs are dropped: the abstract model already showed they
recover, so there's little reason to spend real-system runtime confirming
that.

## Usage

```
python3 select_configs.py \
    --input classification_results.csv \
    --output candidate_configs.csv \
    [--include stable,vulnerable,metastable]
```

Output columns: `rho, rho_fault, fault_duration, fault_duration_pct, label`
(sorted by label then rho then fault_duration, for readability).

## Line-by-line notes

- **Line 2**: the module docstring doubles as the `--help` description
  (line 12, `description=__doc__`) — kept intentionally minimal in-source;
  this file is where the fuller explanation lives.
- **Line 8, `DEFAULT_INCLUDE`**: `("vulnerable", "metastable")` — the two
  labels worth real-system confirmation, per "Purpose" above. `stable` is
  available via `--include` but isn't the default.
- **Lines 30–35**: validates `--include` against the three known labels
  before touching the input file, so a typo produces an immediate, clear
  error rather than silently selecting nothing.
- **Lines 37–42**: fails fast with the specific missing column name(s) if
  `classification_results.csv` doesn't have the shape this script expects
  (e.g. if it's from an incompatible version of `analyse_des.py`).
- **Lines 51–53**: sorts by label first, then rho/fault_duration, purely
  for human readability of the output CSV — doesn't affect downstream
  consumers (`sweep_real.sh`, `compare_results.py`), which don't depend on
  row order.
- **Lines 63–68**: a config file with zero selected rows is a legitimate,
  expected outcome (everything swept was stable) — this message
  distinguishes that from a silent failure.
