# `compare_results.py`

## Purpose

Stage 4 of the metastability pipeline. Joins:

- the abstract model's predictions for the configs that were selected for
  real-system testing (from `candidate_configs.csv`, stage 2), and
- the real system's own classification of those same configs (derived here
  by calling `analyse_sweep.py`'s `load_sweep()` directly against the
  `sweep_logs/` directory stage 3 produced — `analyse_sweep.py` itself only
  plots and prints, it doesn't export a classification CSV, so this imports
  it as a library rather than re-implementing its classifier)

into one per-config report showing whether the real system **confirmed**
the abstract model's vulnerable/metastable prediction, and prints a
summary.

A real-system run has one label per `(run, server)` pair; this reduces each
run to a single worst-case label across its servers (metastable >
vulnerable > stable) before comparing against the abstract model's
run-level label, since the abstract classification is also run-level (see
`worst_case_label`, lines 13–14).

## Usage

```
python3 compare_results.py \
    --wiring-dir /path/to/wiring \
    --candidates candidate_configs.csv \
    --real-sweep-dir sweep_logs \
    --output confirmed_metastability_report.csv
```

`--wiring-dir` points at the project's wiring directory so `ks_threshold`,
`goodput_threshold`, `pre_fault_baseline_window`, and
`post_fault_comparison_window` are all read from its `sweep.config.json`
(the same single source of truth every other stage uses, and the same
window definitions `sweep_real.sh` itself used to produce this data) — pass
the corresponding `--xxx` flag explicitly to override just for this
comparison.

## Line-by-line notes

- **Lines 17–24, `load_classification_config`**: reads only the
  `classification` block of `sweep.config.json`, returning `{}` if it's
  missing entirely (rather than erroring) so the per-key fallback logic in
  `main` (lines 55–69) can still apply.
- **Lines 49–69**: three-tier resolution for each of the four
  classification settings — explicit CLI flag, then `sweep.config.json`
  (if `--wiring-dir` given), then a final hardcoded default (matching
  `analyse_sweep.py`'s own defaults) if neither was given.
- **Lines 71–76**: imports `analyse_sweep.py` as a Python module (via
  `sys.path` manipulation) rather than shelling out to it, so
  `load_sweep()` can be called directly and its DataFrame used in-process.
- **Lines 78–84**: validates `candidate_configs.csv`'s shape before use,
  and renames its `label` column to `abstract_label` to disambiguate it
  from the real system's own `label` once both are joined.
- **Lines 93–100**: the actual call into `analyse_sweep.load_sweep()` —
  note all four classification settings are threaded through explicitly
  here, rather than relying on that function's own defaults, since they
  must match what `sweep_real.sh` itself used (see `docs/sweep_real.sh.md`)
  for the comparison to be meaningful.
- **Lines 102–109**: an empty result here specifically means no
  `queue*.log` data was found for any run — a distinct, actionable failure
  mode worth calling out (points at `lib/collect_queue_logs.sh`) rather
  than a generic "no data".
- **Lines 111–119**: reduces the real system's per-`(run, server)` rows to
  one row per `run_id`, taking the worst-case label across servers and
  carrying along `baseline_rps`/`fault_duration_s` for matching.
- **Lines 121–143**: matches each abstract candidate to its corresponding
  real run. Matching is two-step: filter to runs with the same
  `fault_duration_s` (line 123), then prefer an exact `run_id` prefix match
  on `rho` (lines 127–129) — `sweep_real.sh` names runs
  `rho{rho}_rf{rho_fault}_fd{fault_duration}` (see `docs/sweep_real.sh.md`,
  line 130), so this is matching on that exact convention rather than
  re-deriving rho from `baseline_rps` and risking float-precision mismatches.
  A candidate with no matching real run at all gets a `None` label and an
  explanatory note (line 125) instead of being silently dropped.
- **Lines 131–134, `confirmed`**: true if the real label matches the
  abstract label exactly, *or* if both are in `{vulnerable, metastable}` —
  i.e. the abstract model doesn't need to have predicted the exact same
  failure mode, just that *some* form of non-recovery was correctly
  anticipated.
- **Lines 148–155**: the final summary distinguishes three outcomes per
  candidate — confirmed, contradicted (real system was actually stable),
  and unmatched (no corresponding real run found) — rather than collapsing
  them into a single pass/fail count.
