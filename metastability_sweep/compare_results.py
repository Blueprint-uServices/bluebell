#!/usr/bin/env python3
"""
compare_results.py

Stage 4 of the metastability pipeline. Joins:
  - the abstract model's predictions for the configs that were selected for
    real-system testing (from candidate_configs.csv, stage 2), and
  - the real system's own classification of those same configs (derived
    here by calling analyse_sweep.py's load_sweep() directly against the
    sweep_logs/ directory stage 3 produced -- analyse_sweep.py itself only
    plots and prints, it doesn't export a classification CSV, so this
    imports it as a library rather than re-implementing its classifier)

into one per-config report showing whether the real system CONFIRMED the
abstract model's vulnerable/metastable prediction, and prints a summary.

A real-system run has one label per (run, server) pair; this reduces each
run to a single worst-case label across its servers (metastable > vulnerable
> stable) before comparing against the abstract model's run-level label,
since the abstract classification is also run-level.

Usage:
    python3 compare_results.py \
        --wiring-dir /path/to/wiring \
        --candidates candidate_configs.csv \
        --real-sweep-dir sweep_logs \
        --output confirmed_metastability_report.csv

--wiring-dir points at the project's wiring directory so ks_threshold and
goodput_threshold are read from its sweep.config.json (the same single
source of truth every other stage uses) -- pass --ks-threshold /
--goodput-threshold explicitly to override just for this comparison.
"""
import argparse
import json
import sys
from pathlib import Path

import pandas as pd

SEVERITY = {"stable": 0, "vulnerable": 1, "metastable": 2}


def worst_case_label(labels):
    return max(labels, key=lambda l: SEVERITY.get(l, -1))


def load_thresholds_from_config(wiring_dir):
    config_path = Path(wiring_dir) / "sweep.config.json"
    if not config_path.is_file():
        print(f"ERROR: no config file at {config_path}", file=sys.stderr)
        sys.exit(1)
    with open(config_path) as f:
        cfg = json.load(f)
    classification = cfg.get("classification", {})
    return classification.get("ks_threshold"), classification.get("goodput_threshold")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--candidates", required=True, help="candidate_configs.csv from select_configs.py")
    ap.add_argument("--real-sweep-dir", required=True, help="sweep_logs/ directory produced by sweep_real.sh")
    ap.add_argument("--output", required=True, help="Path to write the comparison report (CSV)")
    ap.add_argument(
        "--wiring-dir",
        default=None,
        help="Project wiring directory; ks/goodput thresholds are read from "
        "<wiring-dir>/sweep.config.json unless overridden below.",
    )
    ap.add_argument("--ks-threshold", type=float, default=None, help="Overrides sweep.config.json")
    ap.add_argument("--goodput-threshold", type=float, default=None, help="Overrides sweep.config.json")
    ap.add_argument(
        "--analyse-sweep-module",
        default=None,
        help="Path to analyse_sweep.py, if not alongside this script",
    )
    args = ap.parse_args()

    ks_threshold, goodput_threshold = args.ks_threshold, args.goodput_threshold
    if args.wiring_dir and (ks_threshold is None or goodput_threshold is None):
        cfg_ks, cfg_goodput = load_thresholds_from_config(args.wiring_dir)
        ks_threshold = ks_threshold if ks_threshold is not None else cfg_ks
        goodput_threshold = goodput_threshold if goodput_threshold is not None else cfg_goodput
    if ks_threshold is None:
        ks_threshold = 0.1
    if goodput_threshold is None:
        goodput_threshold = 0.5

    module_path = Path(args.analyse_sweep_module) if args.analyse_sweep_module else Path(__file__).parent / "analyse_sweep.py"
    if not module_path.is_file():
        print(f"ERROR: analyse_sweep.py not found at {module_path}", file=sys.stderr)
        sys.exit(1)
    sys.path.insert(0, str(module_path.parent))
    import analyse_sweep  # noqa: E402  (import after sys.path manipulation, by design)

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
        real_dir, tmp_out, ks_threshold=ks_threshold, goodput_threshold=goodput_threshold
    )

    if real_df.empty:
        print(
            "No real-system runs could be classified (no queue*.log data found -- "
            "see lib/collect_queue_logs.sh and check that your servers actually log "
            "queue-depth lines tagged 'LOG' to stdout/stderr). Nothing to compare.",
            file=sys.stderr,
        )
        sys.exit(0)

    # Reduce (run, server) rows to one worst-case label per run, and recover
    # rho/fault_duration from each run's own meta.env fields (already
    # present on real_df via _process_run's baseline_rps/fault_duration_s).
    run_level = (
        real_df.groupby("run_id")
        .agg(
            real_label=("label", worst_case_label),
            baseline_rps=("baseline_rps", "first"),
            fault_duration_s=("fault_duration_s", "first"),
        )
        .reset_index()
    )

    # rho isn't stored directly in real_df, but run_id encodes it exactly
    # (sweep_real.sh names runs "rho{rho}_rf{rho_fault}_fd{fault_duration}"),
    # so match candidates to runs on that exact prefix plus fault_duration_s,
    # falling back to the first same-fault_duration run if no exact match.
    merged_rows = []
    for _, cand in candidates.iterrows():
        match = run_level[run_level["fault_duration_s"] == cand["fault_duration"]]
        if match.empty:
            merged_rows.append({**cand.to_dict(), "real_label": None, "confirmed": None, "note": "no matching real-system run found"})
            continue
        # Among runs with this fault_duration, pick the one whose run_id
        # embeds this exact rho (run names are rho{rho}_rf{...}_fd{...}).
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
