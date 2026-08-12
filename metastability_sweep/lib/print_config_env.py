#!/usr/bin/env python3
"""
print_config_env.py

Reads <wiring_dir>/sweep.config.json and prints shell-safe KEY=VALUE lines
(values shell-quoted via shlex.quote), one per config field, flattening
nested objects (e.g. deploy.threads -> THREADS) since every field name in
sweep.config.json is unique across sections. Lists print as space-separated
strings (e.g. RHO_VALUES="0.1 0.2 0.3"), ready for `read -a` on the bash
side.

This is the ONLY place that parses sweep.config.json -- every pipeline
script gets its configuration by sourcing lib/load_config.sh, which shells
out to this script and evals its output, rather than re-parsing JSON (or
worse, re-hardcoding defaults) itself.
"""
import json
import shlex
import sys


def flatten(d, out, path=()):
    for k, v in d.items():
        key = k.upper()
        if isinstance(v, dict):
            flatten(v, out, path + (k,))
        elif isinstance(v, list):
            out[key] = " ".join(str(x) for x in v)
        else:
            out[key] = str(v)


def main():
    if len(sys.argv) != 2:
        print("usage: print_config_env.py <path-to-sweep.config.json>", file=sys.stderr)
        sys.exit(2)
    path = sys.argv[1]
    try:
        with open(path) as f:
            cfg = json.load(f)
    except FileNotFoundError:
        print(f"ERROR: config file not found: {path}", file=sys.stderr)
        sys.exit(1)
    except json.JSONDecodeError as e:
        print(f"ERROR: {path} is not valid JSON: {e}", file=sys.stderr)
        sys.exit(1)

    out = {}
    flatten(cfg, out)

    seen = {}
    for k in out:
        seen.setdefault(k, 0)
        seen[k] += 1
    dupes = [k for k, n in seen.items() if n > 1]
    if dupes:
        print(f"ERROR: {path} has ambiguous/duplicate field name(s) after flattening: {dupes}", file=sys.stderr)
        sys.exit(1)

    for k, v in out.items():
        print(f"{k}={shlex.quote(v)}")


if __name__ == "__main__":
    main()
