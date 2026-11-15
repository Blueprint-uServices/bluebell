# `analyse_ctmc.py`

## Purpose

The CTMC counterpart of `analyse_des.py`. It classifies every run directory the CTMC sweep produced as stable,
vulnerable or metastable, using the same definitions and the same shared `classification` parameters, and writes the
same `classification_results.csv` plus summary plots. `select_configs.py`, the real-system sweep and
`compare_results.py` therefore work on either model.

```
analyse_ctmc.py --input-dir <ctmc_sweep> --output-dir <ctmc_analysis>
                [--ks-threshold K] [--goodput-threshold G]
                [--pre-fault-baseline-window S] [--post-fault-comparison-window S]
```

## Input

A run directory holds `run_params.txt` (written by `sweep_abstract.sh`) and `ctmc_data/` (written by the generated
CTMC script): `meta.json`, `marginals.npz` (queue-length distributions and rate series over time, plus the control
run) and `timeseries.csv` (for the plots).

## What is computed

- **Goodput** of a server over the post-fault window: `1 - lost / offered`, with expected counts. `lost` are orbit
  jobs that leave without re-entering the queue plus fresh arrivals that find the queue full; `offered` is the
  source rate for the first server and the upstream completion rate for the others. Completions are not used: in a
  retry storm most are duplicates of requests that already timed out, so a completion-based ratio stays high while
  the system is collapsed.
- **KS** between the queue-length distribution averaged over the pre-fault baseline window and over the post-fault
  comparison window, worst server.
- **Label**: worst-server goodput below the threshold -> metastable; otherwise KS below the threshold -> stable;
  otherwise vulnerable. This is `analyse_des.py`'s rule.
- **Extra columns** the DES analysis cannot have: `recovery_time` (seconds after the fault ends until goodput and
  queue distribution stay healthy; empty if never within the run), `control_label` / `control_ks` /
  `control_goodput_worst_server` (the same schedule without the fault) and `trigger_attributable` (the fault made the
  label worse than the control). A degradation that also shows up without a fault is not caused by the trigger.

## Line-by-line notes

- **Lines 52–57**: a run directory is any directory whose `ctmc_data/` has the two data files.
- **Lines 60–83**: per-run plot, one per server: expected queue length with a one-sigma band, goodput against
  its threshold, the fault shaded and the comparison window marked.
- **Lines 86–151**: per-run classification. The windows are validated like `analyse_des.py` does (baseline before
  the fault, comparison after it) and an invalid run is skipped with a message. The baseline is recomputed from the
  pre-fault window with the shared window size, unless the run used the stationary baseline, in which case the
  stored distribution is used.
- **Line 37**: the summary plots and the run-parameter loader are imported from `analyse_des.py`, so both models have
  identical `ks_summary.png` and vulnerability maps.
- The classification functions live in `metafor.analysis.ctmc_experiments.metastability_experiment`, which also
  produced the data, so the generating script and this analysis cannot disagree.
