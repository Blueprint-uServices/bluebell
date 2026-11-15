#!/usr/bin/env python3
"""Classify CTMC fault-trigger experiments: stable / vulnerable / metastable.

CTMC counterpart of analyse_des.py. It reads what the generated CTMC script
wrote into each run directory (ctmc_data/) plus run_params.txt, applies the
same definitions and the same shared classification parameters as the DES
analysis, and writes the same classification_results.csv and summary plots, so
select_configs.py, the real-system sweep and compare_results.py work unchanged.

Per run it recomputes, from the saved probability series:

* goodput of each server over the post-fault comparison window,
  1 - lost / offered (expected counts, see metastability_experiment.py);
* the KS distance between the queue-length distribution in the pre-fault
  baseline window and in the post-fault comparison window (worst server);
* label: worst-server goodput < goodput threshold -> metastable; otherwise
  KS < KS threshold -> stable; otherwise vulnerable.

It adds columns the DES analysis cannot have: recovery_time (seconds after the
fault ends until the system is healthy again, empty if it never is within the
run), the label of a no-fault control run, and whether the trigger is what
caused the degradation (trigger_attributable).
"""

import argparse
import os
import sys
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from analyse_des import (  # noqa: E402
    DEFAULT_GOODPUT_THRESHOLD,
    DEFAULT_KS_THRESHOLD,
    DEFAULT_POST_FAULT_COMPARISON_WINDOW,
    DEFAULT_PRE_FAULT_BASELINE_WINDOW,
    REQUIRED_RUN_PARAMS,
    load_run_params,
    plot_ks_summary,
    plot_vulnerability_analysis,
)
from metafor.analysis.ctmc_experiments import metastability_experiment as me  # noqa: E402

DATA_DIR = "ctmc_data"


def find_experiment_dirs(base_dir):
    found = []
    for root, _dirs, files in os.walk(base_dir):
        if os.path.basename(root) == DATA_DIR and {"meta.json", "marginals.npz"} <= set(files):
            found.append(os.path.dirname(root))
    return sorted(found)


def plot_run(out_dir, run_dir, meta, fault_start, fault_end, post_lo, post_hi, goodput_threshold):
    ts = pd.read_csv(os.path.join(run_dir, DATA_DIR, "timeseries.csv"))
    for k, name in enumerate(meta["servers"]):
        s = ts[ts["server"] == k]
        fig, (a1, a2) = plt.subplots(2, 1, figsize=(9, 6), sharex=True)
        a1.plot(s["time"], s["mean_queue"], color="#2c7fb8")
        a1.fill_between(s["time"], (s["mean_queue"] - s["std_queue"]).clip(lower=0),
                        s["mean_queue"] + s["std_queue"], color="#2c7fb8", alpha=0.2)
        a1.axhline(meta["queue"][k] - 1, color="grey", ls=":", lw=1, label="queue capacity")
        a1.set_ylabel("queue length (model units)")
        a1.legend(loc="upper left")
        a2.plot(s["time"], s["goodput"], color="#31a354")
        a2.axhline(goodput_threshold, color="#e74c3c", ls="--", lw=1, label=f"goodput threshold {goodput_threshold:g}")
        a2.set_ylim(-0.02, 1.02)
        a2.set_ylabel("goodput")
        a2.set_xlabel("time (s)")
        a2.legend(loc="lower left")
        for ax in (a1, a2):
            ax.axvspan(fault_start, fault_end, color="#f0ad4e", alpha=0.25)
            ax.axvspan(post_lo, post_hi, color="#5cb85c", alpha=0.10)
        a1.set_title(f"{name}: expected queue length (shaded: fault; green: comparison window)")
        fig.tight_layout()
        fig.savefig(os.path.join(out_dir, f"server{k}_queue_goodput_vs_time.png"), dpi=120)
        plt.close(fig)


def classify_experiments(base_dir, ks_threshold, goodput_threshold, pre_window, post_window, output_dir):
    rows = []
    for d in find_experiment_dirs(base_dir):
        params = load_run_params(d)
        if params is None:
            continue
        sim_time, fault_start = params["sim_time"], params["fault_time"]
        fault_end = fault_start + params["fault_duration"]
        w = me.Windows(sim_time, fault_start, params["fault_duration"], pre_window, post_window)
        try:
            w.validate()
        except ValueError as e:
            print(f"  Skipping {d}: {e}")
            continue

        run = me.load_run(os.path.join(d, DATA_DIR))
        meta, arrays = run["meta"], run["arrays"]
        K = len(meta["servers"])
        ev = me.evolution_from_arrays(arrays, K)
        stationary = meta["params"].get("baseline") == "stationary" and f"baseline_pmf_0" in arrays.files
        base = [arrays[f"baseline_pmf_{k}"] for k in range(K)] if stationary else None
        try:
            res = me.classify_evolution(ev, w, ks_threshold, goodput_threshold, base)
            base_for_recovery = base or [me.window_pmf(ev.queue_pmf[k], ev.times, 0.0, pre_window) for k in range(K)]
            recovery = me.recovery_time(ev, w, ks_threshold, goodput_threshold, base_for_recovery)
        except ValueError as e:
            print(f"  Skipping {d}: {e}")
            continue

        rec = {
            **params,
            "exp_id": os.path.basename(d),
            "label": res["label"],
            "ks": res["ks"],
            "goodput": res["goodput"],
            "goodput_worst_server": res["goodput_worst_server"],
            "goodput_worst_server_id": res["goodput_worst_server_id"],
            "recovery_time": recovery if np.isfinite(recovery) else np.nan,
            "recovered": bool(np.isfinite(recovery)),
            "pre_fault_baseline_window": pre_window,
            "post_fault_comparison_window": post_window,
            "pre_lo": 0.0,
            "pre_hi": pre_window,
            "post_lo": sim_time - post_window,
            "post_hi": sim_time,
            "model": "ctmc",
            "n_states": meta["params"].get("n_states"),
            "ctmc_request_scale": meta["params"].get("request_scale"),
            "baseline": meta["params"].get("baseline"),
        }
        if "control_times" in arrays.files:
            cev = me.evolution_from_arrays(arrays, K, prefix="control_")
            cres = me.classify_evolution(cev, w, ks_threshold, goodput_threshold, base)
            rec["control_label"] = cres["label"]
            rec["control_ks"] = cres["ks"]
            rec["control_goodput_worst_server"] = cres["goodput_worst_server"]
            rec["trigger_attributable"] = bool(me.LABELS.index(res["label"]) > me.LABELS.index(cres["label"]))
        for tag in ("relaxation_time_base", "stationary_goodput_base", "stationary_goodput_fault"):
            if tag in meta.get("model", {}):
                rec[tag] = meta["model"][tag]
        rows.append(rec)

        run_out = output_dir / rec["exp_id"]
        run_out.mkdir(parents=True, exist_ok=True)
        plot_run(run_out, d, meta, fault_start, fault_end, sim_time - post_window, sim_time, goodput_threshold)
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser(
        description="Classify CTMC experiments (stable / vulnerable / metastable) with the same "
                    "definitions and shared thresholds as analyse_des.py."
    )
    ap.add_argument("--input-dir", required=True, help="Base directory to walk for experiment subfolders.")
    ap.add_argument("--output-dir", required=True, help="Directory to write all output files to.")
    ap.add_argument("--ks-threshold", type=float, default=DEFAULT_KS_THRESHOLD)
    ap.add_argument("--goodput-threshold", type=float, default=DEFAULT_GOODPUT_THRESHOLD)
    ap.add_argument("--pre-fault-baseline-window", type=float, default=DEFAULT_PRE_FAULT_BASELINE_WINDOW)
    ap.add_argument("--post-fault-comparison-window", type=float, default=DEFAULT_POST_FAULT_COMPARISON_WINDOW)
    ap.add_argument("--split-col", default="rho_fault",
                    help="Column to split vulnerability maps on (use 'none' to disable).")
    args = ap.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    print(f"Classifying CTMC experiments under: {args.input_dir}")
    df = classify_experiments(args.input_dir, args.ks_threshold, args.goodput_threshold,
                              args.pre_fault_baseline_window, args.post_fault_comparison_window, output_dir)
    if len(df) == 0:
        print("No valid experiments found.")
        sys.exit(0)

    cols = [c for c in ["rho", "rho_fault", "fault_duration", "fault_duration_pct", "ks", "goodput",
                        "goodput_worst_server", "goodput_worst_server_id", "recovery_time",
                        "control_label", "label"] if c in df.columns]
    print(df[cols].to_string(index=False))
    csv_path = output_dir / "classification_results.csv"
    df.to_csv(csv_path, index=False)
    print(f"Saved: {csv_path}")

    plot_ks_summary(df, ks_threshold=args.ks_threshold, goodput_threshold=args.goodput_threshold,
                    save_path=output_dir / "ks_summary.png")
    split_col = args.split_col if args.split_col.lower() != "none" else None
    plot_vulnerability_analysis(df, ks_threshold=args.ks_threshold, x_col="rho", y_col="fault_duration_pct",
                                split_col=split_col, save_dir=output_dir)


if __name__ == "__main__":
    main()
