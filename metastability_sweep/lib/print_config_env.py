#!/usr/bin/env python3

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
