# `lib/abstract_model.sh`

## Purpose

One place that maps the chosen abstract model (`des` or `ctmc`) to everything
that differs between them, so no script hard-codes a DES directory or file name.

## Function

```
resolve_abstract_model [MODEL]
```

`MODEL` is the `--model` value a script was given; when empty the config's
`abstract_model` is used, and when that is absent too, `des`. It sets:

| variable | des | ctmc |
| --- | --- | --- |
| `ABSTRACT_MODEL` | `des` | `ctmc` |
| `ABS_SWEEP_SUBDIR` | `des_sweep` | `ctmc_sweep` |
| `ABS_ANALYSIS_SUBDIR` | `des_analysis` | `ctmc_analysis` |
| `ABS_BUILD_SUBDIR` | `abstract_build` | `abstract_build_ctmc` |
| `ABS_ARTIFACT_GLOB` | `*_metafor_des_dsl.py` | `*_metafor_dsl.py` |

## Line-by-line notes

- **Line 4**: the precedence is CLI argument, then config, then `des`. The default keeps configs written
  before the CTMC model existed working unchanged.
- **Lines 8–13** and **14–19**: the two models. Each has its own build directory, so building both
  does not overwrite one artifact with the other, and its own sweep and analysis directories.
- **Line 18**: the CTMC artifact is the older `*_metafor_dsl.py`. The glob does not match
  `*_metafor_des_dsl.py`, so the two artifacts cannot be confused.
- **Lines 20–22**: anything other than `des` or `ctmc` stops the script.

Run both models in separate results directories: `candidate_configs.csv`, the real-system sweep and the final
report live directly under the results directory and would otherwise be overwritten by the second model.
