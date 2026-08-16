#!/usr/bin/env python3
"""Filter classification_results.csv to vulnerable/metastable configs."""
import argparse
import sys

import pandas as pd

DEFAULT_INCLUDE = ("vulnerable", "metastable")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--input",
        required=True,
        help="Path to classification_results.csv from sweep_abstract.sh",
    )
    ap.add_argument(
        "--output",
        required=True,
        help="Path to write the filtered candidate list (CSV)",
    )
    ap.add_argument(
        "--include",
        default=",".join(DEFAULT_INCLUDE),
        help=f"Comma-separated labels to keep (default: {','.join(DEFAULT_INCLUDE)})",
    )
    args = ap.parse_args()

    include = {s.strip() for s in args.include.split(",") if s.strip()}
    valid_labels = {"stable", "vulnerable", "metastable"}
    unknown = include - valid_labels
    if unknown:
        print(f"ERROR: unknown label(s) in --include: {unknown}", file=sys.stderr)
        sys.exit(1)

    df = pd.read_csv(args.input)
    required_cols = {"rho", "fault_duration", "label"}
    missing = required_cols - set(df.columns)
    if missing:
        print(f"ERROR: {args.input} is missing required column(s): {missing}", file=sys.stderr)
        sys.exit(1)

    selected = df[df["label"].isin(include)].copy()

    cols = [
        c
        for c in ["rho", "rho_fault", "fault_duration", "fault_duration_pct", "label"]
        if c in selected.columns
    ]
    selected = selected[cols].sort_values(
        ["label"] + [c for c in ["rho", "fault_duration"] if c in cols]
    )

    selected.to_csv(args.output, index=False)

    total = len(df)
    n_selected = len(selected)
    by_label = df["label"].value_counts().to_dict()
    print(f"Read {total} configs from {args.input}: {by_label}")
    print(f"Selected {n_selected} config(s) with label in {sorted(include)} -> {args.output}")

    if n_selected == 0:
        print(
            "No configs selected -- nothing to confirm on the real system. "
            "(This is a legitimate outcome: it means the abstract model found "
            "every swept config stable.)"
        )


if __name__ == "__main__":
    main()
