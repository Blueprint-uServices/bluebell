#!/usr/bin/env python3
"""Compare abstract-model predictions to real-system classification."""
import argparse
import json
import sys
from pathlib import Path

import pandas as pd

SEVERITY = {"stable": 0, "vulnerable": 1, "metastable": 2}


def worst_case_label(labels):
    return max(labels, key=lambda l: SEVERITY.get(l, -1))


def load_classification_config(wiring_dir):
    config_path = Path(wiring_dir) / "sweep.config.json"
    if not config_path.is_file():
        print(f"ERROR: no config file at {config_path}", file=sys.stderr)
        sys.exit(1)
    with open(config_path) as f:
        cfg = json.load(f)
    return cfg.get("classification", {})


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--candidates", required=True, help="candidate_configs.csv from select_configs.py")
    ap.add_argument("--real-sweep-dir", required=True, help="sweep_logs/ directory produced by sweep_real.sh")
    ap.add_argument("--output", required=True, help="Path to write the comparison report (CSV)")
    ap.add_argument(
        "--wiring-dir",
        default=None,
        help="Project wiring directory; classification settings are read from "
        "<wiring-dir>/sweep.config.json unless overridden below.",
    )
    ap.add_argument("--ks-threshold", type=float, default=None, help="Overrides sweep.config.json")
    ap.add_argument("--goodput-threshold", type=float, default=None, help="Overrides sweep.config.json")
    ap.add_argument("--pre-fault-baseline-window", type=float, default=None, help="Overrides sweep.config.json")
    ap.add_argument("--post-fault-comparison-window", type=float, default=None, help="Overrides sweep.config.json")
    ap.add_argument(
        "--analyse-sweep-module",
        default=None,
        help="Path to analyse_sweep.py, if not alongside this script",
    )
    args = ap.parse_args()

    settings = {
        "ks_threshold": args.ks_threshold,
        "goodput_threshold": args.goodput_threshold,
        "pre_fault_baseline_window": args.pre_fault_baseline_window,
        "post_fault_comparison_window": args.post_fault_comparison_window,
    }
    if args.wiring_dir and any(v is None for v in settings.values()):
        cfg = load_classification_config(args.wiring_dir)
        for key in settings:
            if settings[key] is None:
                settings[key] = cfg.get(key)

    defaults = {
        "ks_threshold": 0.1,
        "goodput_threshold": 0.5,
        "pre_fault_baseline_window": 10.0,
        "post_fault_comparison_window": 10.0,
    }
    for key, default in defaults.items():
        if settings[key] is None:
            settings[key] = default

    module_path = Path(args.analyse_sweep_module) if args.analyse_sweep_module else Path(__file__).parent / "analyse_sweep.py"
    if not module_path.is_file():
        print(f"ERROR: analyse_sweep.py not found at {module_path}", file=sys.stderr)
        sys.exit(1)
    sys.path.insert(0, str(module_path.parent))
    import analyse_sweep  # noqa: E402

    candidates = pd.read_csv(args.candidates)
    required = {"rho", "fault_duration", "label"}
    missing = required - set(candidates.columns)
    if missing:
        print(f"ERROR: {args.candidates} missing column(s): {missing}", file=sys.stderr)
        sys.exit(1)
    candidates = candidates.rename(columns={"label": "abstract_label"})

    real_dir = Path(args.real_sweep_dir)
    if not real_dir.is_dir():
        print(f"ERROR: real sweep directory not found: {real_dir}", file=sys.stderr)
        sys.exit(1)

    tmp_out = Path(args.output).parent / "_compare_tmp_plots"
    tmp_out.mkdir(parents=True, exist_ok=True)
    real_df = analyse_sweep.load_sweep(
        real_dir,
        tmp_out,
        ks_threshold=settings["ks_threshold"],
        goodput_threshold=settings["goodput_threshold"],
        pre_fault_baseline_window=settings["pre_fault_baseline_window"],
        post_fault_comparison_window=settings["post_fault_comparison_window"],
    )

    if real_df.empty:
        print(
            "No real-system runs could be classified (no queue*.log data found -- "
            "see lib/collect_queue_logs.sh and check that your servers actually log "
            "queue-depth lines tagged 'LOG' to stdout/stderr). Nothing to compare.",
            file=sys.stderr,
        )
        sys.exit(0)

    run_level = (
        real_df.groupby("run_id")
        .agg(
            real_label=("label", worst_case_label),
            baseline_rps=("baseline_rps", "first"),
            fault_duration_s=("fault_duration_s", "first"),
        )
        .reset_index()
    )

    merged_rows = []
    for _, cand in candidates.iterrows():
        match = run_level[run_level["fault_duration_s"] == cand["fault_duration"]]
        if match.empty:
            merged_rows.append({**cand.to_dict(), "real_label": None, "confirmed": None, "note": "no matching real-system run found"})
            continue
        target_prefix = f"rho{cand['rho']}_"
        exact = match[match["run_id"].str.startswith(target_prefix)]
        row = exact.iloc[0] if not exact.empty else match.iloc[0]

        confirmed = row["real_label"] == cand["abstract_label"] or (
            cand["abstract_label"] in ("vulnerable", "metastable")
            and row["real_label"] in ("vulnerable", "metastable")
        )
        merged_rows.append(
            {
                **cand.to_dict(),
                "real_label": row["real_label"],
                "real_run_id": row["run_id"],
                "confirmed": confirmed,
                "note": "",
            }
        )

    report = pd.DataFrame(merged_rows)
    report.to_csv(args.output, index=False)

    n = len(report)
    n_confirmed = int(report["confirmed"].fillna(False).sum())
    n_unmatched = int(report["real_label"].isna().sum())
    print(f"Compared {n} candidate config(s):")
    print(f"  confirmed on real system   : {n_confirmed}")
    print(f"  contradicted (real=stable) : {n - n_confirmed - n_unmatched}")
    print(f"  no matching real-system run: {n_unmatched}")
    print(f"Report written to: {args.output}")


if __name__ == "__main__":
    main()
