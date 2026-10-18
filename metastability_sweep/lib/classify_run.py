#!/usr/bin/env python3
"""Classify ONE real-system run directory (as written by sweep_real.sh).

Used by sweep_real.sh's stop_on_first_metastable option, which has to know a
run's verdict right after the run finishes rather than after the whole sweep.

It deliberately reuses the exact same logic as the full analysis, so the
verdict here can never disagree with the final report:
  * per-server classification  -> analyse_sweep._process_run
  * run-level (worst-case) label across servers -> compare_results.worst_case_label

Prints exactly one line to stdout: stable | vulnerable | metastable | unclassified
(everything else, including analyse_sweep's own progress messages, goes to stderr).
"""
import argparse
import contextlib
import sys
import tempfile
from pathlib import Path

# analyse_sweep.py / compare_results.py live one directory up from lib/.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run-dir", required=True, help="One run directory under sweep_logs/")
    ap.add_argument("--ks-threshold", type=float, required=True)
    ap.add_argument("--goodput-threshold", type=float, required=True)
    ap.add_argument("--pre-fault-baseline-window", type=float, required=True)
    ap.add_argument("--post-fault-comparison-window", type=float, required=True)
    args = ap.parse_args()

    run_dir = Path(args.run_dir)
    if not run_dir.is_dir():
        print(f"ERROR: run directory not found: {run_dir}", file=sys.stderr)
        sys.exit(2)

    # Imported here (not at the top) so --help works without the analysis deps.
    import analyse_sweep
    from compare_results import worst_case_label

    # _process_run prints progress/skip messages to stdout; keep stdout clean
    # for the single result line by sending them to stderr.
    with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(sys.stderr):
        records = analyse_sweep._process_run(
            run_dir,
            Path(tmp),  # per-run plots are discarded; the full analysis regenerates them
            args.ks_threshold,
            args.goodput_threshold,
            args.pre_fault_baseline_window,
            args.post_fault_comparison_window,
        )

    if not records:
        print("unclassified")
        return
    print(worst_case_label([r["label"] for r in records]))


if __name__ == "__main__":
    main()
