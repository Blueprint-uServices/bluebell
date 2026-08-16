# `lib/print_config_env.py`

## Purpose

Reads `<wiring_dir>/sweep.config.json` and prints shell-safe `KEY=VALUE`
lines (values shell-quoted via `shlex.quote`), one per config field,
flattening nested objects (e.g. `deploy.threads` → `THREADS`) since every
field name in `sweep.config.json` is unique across sections. Lists print as
space-separated strings (e.g. `RHO_VALUES="0.1 0.2 0.3"`), ready for
`read -a` on the bash side.

This is the **only** place that parses `sweep.config.json` — every pipeline
script gets its configuration by sourcing `lib/load_config.sh`, which
shells out to this script and `eval`s its output, rather than re-parsing
JSON (or worse, re-hardcoding defaults) itself.

## Line-by-line notes

- **Lines 7–15, `flatten`**: recursively walks the config dict, uppercasing
  every key regardless of nesting depth. This is why `sweep.config.json`'s
  schema requires every field name to be globally unique (checked below at
  lines 36–43) — `deploy.threads` and some hypothetical `other.threads`
  would collide into the same `THREADS` shell variable.
- **Lines 19–21**: requires exactly one CLI argument (the config file
  path); `lib/load_config.sh` always calls this with the resolved
  `sweep.config.json` path.
- **Lines 23–31**: distinguishes "file doesn't exist" from "file exists but
  isn't valid JSON" with separate error messages, since they're different
  failure modes a user would fix differently.
- **Lines 36–43**: the duplicate-key check. Since `flatten` uppercases and
  merges nested keys into one flat namespace, two differently-nested fields
  that happen to share a name after uppercasing (e.g. `classification.foo`
  and `sweep.foo`) would otherwise silently overwrite each other in the
  output dict with no warning. This check turns that into a hard error
  naming the offending key(s).
- **Line 46**: `shlex.quote` on every value is what makes it safe to `eval`
  the output directly in bash (line 20 of `lib/load_config.sh`) — this
  matters most for `SPEC`/other user-editable strings, which could
  otherwise contain shell metacharacters.
