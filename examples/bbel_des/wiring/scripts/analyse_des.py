#!/usr/bin/env python3
"""
analyse_des.py
==========================

Standalone script that:
  1. Walks a base directory looking for experiment subfolders (each containing
     a `data/` folder with `*_exp_results.csv` files).
  2. Reads experiment parameters (rho, rho_fault, fault_duration, sim_time,
     fault_time, ...) out of each experiment's own `run_params.txt` file.
  3. Classifies each experiment as 'stable' or 'vulnerable' using the KS
     statistic between a pre‑fault and post‑fault latency window:
        - KS < ks_threshold  → stable
        - KS ≥ ks_threshold  → vulnerable
  4. Enforces a monotonicity rule with KS‑drop detection:
        - Along each dimension (rho for fixed fault_duration_pct, and vice
          versa), the system state may only degrade.
        - After a vulnerable point is observed, any drop in KS forces
          metastable status.
        - Once metastable, all higher‑parameter points become metastable.
  5. Plots a per-experiment KS summary bar chart and a 2D vulnerability map.

Usage
-----
    python analyse_des.py /path/to/experiments \
        --ks-threshold 0.1 \
        --comparison-window 10 \
        --save-dir ./plots
"""

import argparse
import glob
import os
import sys

import numpy as np
import pandas as pd
import matplotlib
import matplotlib.pyplot as plt
from scipy.stats import ks_2samp
from scipy.interpolate import griddata

# ──────────────────────────────────────────────────────────────────────────
# Constants / column schema
# ──────────────────────────────────────────────────────────────────────────

CSV_COLUMNS = [
    "server",
    "timestamp",
    "latency",
    "queue_length",
    "retries",
    "dropped",
    "runtime",
    "retries_left",
    "service_time",
    "throughput",
    "request_id",
    "attempt_id",
    "retry_origin",
    "client_retries_used",
    "server_retries_used",
    "dropped_queue_full",
    "dropped_token_bucket",
]

DEFAULT_KS_THRESHOLD = 0.10
DEFAULT_COMPARISON_WINDOW = 10.0
MIN_SAMPLES = 10

REQUIRED_RUN_PARAMS = {"sim_time", "fault_time", "fault_duration"}


# ──────────────────────────────────────────────────────────────────────────
# Discovery / parsing helpers
# ──────────────────────────────────────────────────────────────────────────


def find_experiment_dirs(base_dir):
    exp_dirs = []
    for root, dirs, files in os.walk(base_dir):
        if os.path.basename(root) == "data":
            if glob.glob(os.path.join(root, "*_exp_results.csv")):
                exp_dirs.append(os.path.dirname(root))
    return exp_dirs


def load_run_params(exp_dir):
    path = os.path.join(exp_dir, "run_params.txt")
    if not os.path.isfile(path):
        return None

    params = {}
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip()
            try:
                params[key] = float(value)
            except ValueError:
                params[key] = value

    if not REQUIRED_RUN_PARAMS.issubset(params.keys()):
        missing = REQUIRED_RUN_PARAMS - params.keys()
        print(
            f"  Skipping {exp_dir}: run_params.txt missing required field(s): "
            f"{', '.join(sorted(missing))}"
        )
        return None

    # Compute fault_duration_pct if missing
    if "fault_duration_pct" not in params:
        if "fault_duration" in params and "sim_time" in params:
            params["fault_duration_pct"] = (
                params["fault_duration"] / params["sim_time"]
            ) * 100.0
        else:
            params["fault_duration_pct"] = float("nan")
    return params


# ──────────────────────────────────────────────────────────────────────────
# Classification (KS only – stable vs vulnerable)
# ──────────────────────────────────────────────────────────────────────────


def classify_by_ks_trend(
    base_dir,
    ks_threshold,
    comparison_window,
):
    """
    Computes a single KS statistic per experiment (pre‑ vs post‑fault window).
    Assigns initial label:
        - vulnerable if KS >= ks_threshold
        - stable   otherwise
    No initial metastable label is assigned; that is handled by monotonicity.
    """
    results = []

    exp_dirs = sorted(find_experiment_dirs(base_dir))
    if not exp_dirs:
        print(f"  No experiment directories found under: {base_dir}")
        return pd.DataFrame(results)

    for d in exp_dirs:
        params = load_run_params(d)
        if params is None:
            continue

        sim_time = params["sim_time"]
        fault_start = params["fault_time"]
        fault_end = fault_start + params["fault_duration"]

        pre_lo, pre_hi = 0.0, comparison_window
        post_lo, post_hi = sim_time - comparison_window, sim_time

        if pre_hi > fault_start:
            print(
                f"  Skipping {d}: comparison_window={comparison_window} makes the "
                f"pre-fault window [0, {pre_hi}) overlap fault_time={fault_start}"
            )
            continue

        if post_lo < fault_end:
            print(
                f"  Skipping {d}: comparison_window={comparison_window} makes the "
                f"post-fault window [{post_lo}, {post_hi}] overlap the fault period "
                f"ending at {fault_end}"
            )
            continue

        data_dir = os.path.join(d, "data")
        if not os.path.isdir(data_dir):
            print(f"  Skipping {d}: no data/ directory")
            continue

        all_t, all_lat = [], []
        for f in glob.glob(os.path.join(data_dir, "*_exp_results.csv")):
            try:
                df = pd.read_csv(
                    f,
                    header=None,
                    names=CSV_COLUMNS,
                    usecols=range(len(CSV_COLUMNS)),
                )

                numeric_cols = [
                    "server",
                    "timestamp",
                    "latency",
                    "queue_length",
                    "retries",
                    "dropped",
                    "runtime",
                    "retries_left",
                    "service_time",
                    "throughput",
                    "attempt_id",
                    "client_retries_used",
                    "server_retries_used",
                    "dropped_queue_full",
                    "dropped_token_bucket",
                ]

                df[numeric_cols] = df[numeric_cols].apply(
                    pd.to_numeric, errors="coerce"
                )
                df = df.dropna(subset=["timestamp", "latency"])

                all_t.extend(df["timestamp"].to_numpy(dtype=float))
                all_lat.extend(df["latency"].to_numpy(dtype=float))
            except Exception as e:
                print(f"  Warning: {f}: {e}")

        t = np.array(all_t)
        lat = np.array(all_lat)

        pre_mask = (t >= pre_lo) & (t < pre_hi)
        post_mask = (t >= post_lo) & (t <= post_hi)

        pre = lat[pre_mask]
        post = lat[post_mask]

        if len(pre) < MIN_SAMPLES:
            print(
                f"  Skipping {d}: only {len(pre)} pre-fault samples in "
                f"[{pre_lo}, {pre_hi}) (need >= {MIN_SAMPLES})"
            )
            continue

        if len(post) < MIN_SAMPLES:
            print(
                f"  Skipping {d}: only {len(post)} post-fault samples in "
                f"[{post_lo}, {post_hi}] (need >= {MIN_SAMPLES})"
            )
            continue

        ks, _ = ks_2samp(pre, post)

        # Single threshold: KS < threshold → stable, else vulnerable
        label = "vulnerable" if ks >= ks_threshold else "stable"

        results.append(
            {
                **params,
                "exp_dir": d,
                "label": label,
                "ks": ks,
                "n_pre": len(pre),
                "n_post": len(post),
                "comparison_window": comparison_window,
                "pre_lo": pre_lo,
                "pre_hi": pre_hi,
                "post_lo": post_lo,
                "post_hi": post_hi,
                "fault_start": fault_start,
                "fault_end": fault_end,
            }
        )

    return pd.DataFrame(results)


# ──────────────────────────────────────────────────────────────────────────
# Monotonicity enforcement (with KS‑drop rule)
# ──────────────────────────────────────────────────────────────────────────


def enforce_monotonicity(df):
    """
    After initial classification (stable / vulnerable), enforce that system
    state only degrades as rho or fault_duration_pct increases.

    Rules:
      - The first point is taken as-is.
      - If the current point is stable but a vulnerable or metastable state has
        been seen earlier, it is promoted to that worse state.
      - After a vulnerable point has been observed, a drop in KS (current KS <
        previous KS) forces the current point to metastable, regardless of its
        original label.
      - Once metastable, all further points become metastable.

    The process is applied independently along each dimension (fixed y, varying
    x; and fixed x, varying y). The second pass may further promote labels.
    """
    if df.empty:
        return df

    df = df.copy()
    x_col, y_col = "rho", "fault_duration_pct"
    required_cols = {x_col, y_col, "label", "ks"}
    if not required_cols.issubset(df.columns):
        print("Warning: required columns for monotonicity not found; skipping.")
        return df

    rank = {"stable": 0, "vulnerable": 1, "metastable": 2}

    def propagate(group_df, sort_col):
        sorted_group = group_df.sort_values(sort_col)
        worst_rank = 0  # stable initially
        prev_ks = None

        for idx in sorted_group.index:
            current_ks = df.at[idx, "ks"]
            current_label = df.at[idx, "label"]
            current_rank = rank[current_label]

            # If already metastable, propagate indefinitely
            if worst_rank == 2:
                df.at[idx, "label"] = "metastable"
                prev_ks = current_ks
                continue

            # KS‑drop rule: after seeing vulnerable (worst_rank >= 1),
            # any drop in KS forces metastable
            if worst_rank >= 1 and prev_ks is not None and current_ks < prev_ks:
                df.at[idx, "label"] = "metastable"
                worst_rank = 2
                prev_ks = current_ks
                continue

            # Otherwise, ensure we don't improve beyond the worst seen so far
            if current_rank < worst_rank:
                df.at[idx, "label"] = "vulnerable" if worst_rank == 1 else "stable"
                current_label = df.at[idx, "label"]
                current_rank = rank[current_label]

            # Update worst state based on (possibly forced) label
            if current_rank > worst_rank:
                worst_rank = current_rank

            prev_ks = current_ks

    # Apply along x-axis (fixed fault_duration_pct, increasing rho)
    for _, group in df.groupby(y_col):
        propagate(group, x_col)

    # Apply along y-axis (fixed rho, increasing fault_duration_pct)
    for _, group in df.groupby(x_col):
        propagate(group, y_col)

    return df


# ──────────────────────────────────────────────────────────────────────────
# Plotting
# ──────────────────────────────────────────────────────────────────────────


def plot_ks_summary(df_results, ks_threshold, save_path=None):
    color_map = {"stable": "#2ecc71", "vulnerable": "#e67e22", "metastable": "#e74c3c"}

    n = len(df_results)
    if n == 0:
        print("No experiments to plot (plot_ks_summary).")
        return

    df_sorted = df_results.sort_values(
        ["label"]
        + [c for c in ["rho", "fault_duration_pct"] if c in df_results.columns]
    ).reset_index(drop=True)

    labels = []
    for _, row in df_sorted.iterrows():
        name_bits = []
        for key in ("rho", "rho_fault", "fault_duration_pct", "fault_duration"):
            if key in row and pd.notna(row[key]):
                val = row[key]
                name_bits.append(
                    f"{key}={val:g}" if isinstance(val, float) else f"{key}={val}"
                )
        labels.append(
            "\n".join(name_bits) if name_bits else str(row.get("exp_dir", ""))
        )

    colors = [color_map[lbl] for lbl in df_sorted["label"]]

    fig_width = max(8, 0.6 * n)
    fig, ax = plt.subplots(figsize=(fig_width, 6))
    ax.bar(range(n), df_sorted["ks"], color=colors)

    ax.axhline(
        ks_threshold,
        color="#e67e22",
        linestyle="--",
        lw=1.2,
        label=f"KS threshold (stable/vulnerable) = {ks_threshold}",
    )

    ax.set_xticks(range(n))
    ax.set_xticklabels(labels, rotation=90, fontsize=7)
    ax.set_ylabel("KS statistic (pre-fault vs post-fault comparison window)")
    ax.set_title(
        f"KS Summary  (threshold={ks_threshold},  "
        f'stable={(df_results["label"] == "stable").sum()}  '
        f'vulnerable={(df_results["label"] == "vulnerable").sum()}  '
        f'metastable={(df_results["label"] == "metastable").sum()})'
    )
    ax.legend(loc="upper right")
    plt.tight_layout()

    if save_path:
        fig.savefig(save_path, dpi=150, bbox_inches="tight")
        print(f"Saved: {save_path}")
        plt.close(fig)
    else:
        plt.show()

    cols = [
        c
        for c in [
            "rho",
            "rho_fault",
            "fault_duration",
            "fault_duration_pct",
            "ks",
            "n_pre",
            "n_post",
            "label",
        ]
        if c in df_results.columns
    ]
    print(df_sorted[cols].to_string(index=False))


def plot_vulnerability_analysis(
    df,
    ks_threshold,
    x_col="rho",
    y_col="fault_duration_pct",
    split_col="rho_fault",
    xlabel="ρ (utilization)",
    ylabel="Trigger Duration (fault duration %)",
    title="Metastability Vulnerability Analysis",
    save_dir=None,
):
    required = {"label", x_col, y_col}
    if not required.issubset(df.columns):
        raise ValueError(f"df must contain columns: {required}")

    has_split = split_col is not None and split_col in df.columns

    label_map = {"stable": 0.0, "vulnerable": 1.0, "metastable": 2.0}
    region_colors = {
        "stable": "#7EC6E8",
        "vulnerable": "#F3A93B",
        "metastable": "#E5312F",
    }
    region_text = {
        "stable": "Stable\nregion",
        "vulnerable": "Vulnerable\nregion",
        "metastable": "Metastable failure\nregion",
    }
    fill_levels = [-0.5, 0.5, 1.5, 2.5]
    fill_colors = [
        region_colors["stable"],
        region_colors["vulnerable"],
        region_colors["metastable"],
    ]
    boundary_levels = [0.5, 1.5]

    df = df.copy()
    df["_label_num"] = df["label"].map(label_map)

    if has_split:
        split_values = sorted(df[split_col].dropna().unique())
    else:
        split_values = [None]

    def _pad(a, frac=0.05, fallback=0.01):
        d = a.max() - a.min()
        return d * frac if d > 0 else fallback

    for split_val in split_values:
        if split_val is not None:
            plot_df = df[df[split_col] == split_val].copy()
            if plot_df.empty:
                continue
            current_title = f"{title} — {split_col}={split_val:g}"
        else:
            plot_df = df.copy()
            current_title = title

        rho_vals = plot_df[x_col].values
        fd_vals = plot_df[y_col].values
        lbl_vals = plot_df["_label_num"].values

        grid_rho = np.linspace(
            rho_vals.min() - _pad(rho_vals), rho_vals.max() + _pad(rho_vals), 200
        )
        grid_fd = np.linspace(
            fd_vals.min() - _pad(fd_vals), fd_vals.max() + _pad(fd_vals), 200
        )
        GR, GFD = np.meshgrid(grid_rho, grid_fd)
        pts = np.column_stack([rho_vals, fd_vals])

        if len(pts) == 1:
            Z = np.full(GR.shape, lbl_vals[0])
        else:
            try:
                Z = griddata(pts, lbl_vals, (GR, GFD), method="nearest")
            except Exception:
                continue

        fig, ax = plt.subplots(figsize=(10, 6.5))
        ax.contourf(GR, GFD, Z, levels=fill_levels, colors=fill_colors)

        for lvl in boundary_levels:
            if Z.min() < lvl < Z.max():
                ax.contour(
                    GR,
                    GFD,
                    Z,
                    levels=[lvl],
                    colors="black",
                    linewidths=2,
                    linestyles="--",
                )

        for lbl_str, num in label_map.items():
            region_mask = Z == num
            if not region_mask.any():
                continue
            cx = GR[region_mask].mean()
            cy = GFD[region_mask].mean()
            ax.text(
                cx,
                cy,
                region_text[lbl_str],
                ha="center",
                va="center",
                fontsize=13,
                fontweight="bold",
                color="black",
            )

        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel)
        ax.set_title(current_title)
        ax.set_xlim(grid_rho.min(), grid_rho.max())
        ax.set_ylim(grid_fd.min(), grid_fd.max())
        plt.tight_layout()

        if save_dir:
            suffix = f"_{split_col}{split_val:g}" if split_val is not None else ""
            save_path = os.path.join(save_dir, f"vulnerability_map{suffix}.png")
            fig.savefig(save_path, dpi=150)
            print(f"Saved: {save_path}")
            plt.close(fig)
        else:
            plt.show()


# ──────────────────────────────────────────────────────────────────────────
# CLI entry point
# ──────────────────────────────────────────────────────────────────────────


def main():
    parser = argparse.ArgumentParser(
        description="Classify experiments using a single KS threshold and enforce "
        "monotonic degradation with KS‑drop detection."
    )
    parser.add_argument("base_dir")
    parser.add_argument(
        "--ks-threshold",
        type=float,
        default=DEFAULT_KS_THRESHOLD,
        help=f"KS below which tail matches pre-fault baseline (stable). "
        f"(default: {DEFAULT_KS_THRESHOLD})",
    )
    parser.add_argument(
        "--comparison-window",
        type=float,
        default=DEFAULT_COMPARISON_WINDOW,
        help="Seconds of latency samples from each end of the run "
        f"(default: {DEFAULT_COMPARISON_WINDOW}).",
    )
    parser.add_argument("--split-col", default="rho_fault")
    parser.add_argument("--save-dir", default=None)
    args = parser.parse_args()

    if args.save_dir:
        matplotlib.use("Agg")
        os.makedirs(args.save_dir, exist_ok=True)

    print(f"Classifying experiments under: {args.base_dir}")
    df_raw = classify_by_ks_trend(
        base_dir=args.base_dir,
        ks_threshold=args.ks_threshold,
        comparison_window=args.comparison_window,
    )

    print(f"Found {len(df_raw)} experiments before monotonicity enforcement.")
    df_results = enforce_monotonicity(df_raw)

    if len(df_results) == 0:
        print("No experiments found.")
        sys.exit(0)

    cols = [
        c
        for c in [
            "rho",
            "rho_fault",
            "fault_duration",
            "fault_duration_pct",
            "ks",
            "label",
        ]
        if c in df_results.columns
    ]
    print(df_results[cols].to_string(index=False))

    ks_summary_path = (
        os.path.join(args.save_dir, "ks_summary.png") if args.save_dir else None
    )
    plot_ks_summary(
        df_results,
        ks_threshold=args.ks_threshold,
        save_path=ks_summary_path,
    )

    split_col = args.split_col if args.split_col else None
    plot_vulnerability_analysis(
        df_results,
        ks_threshold=args.ks_threshold,
        x_col="rho",
        y_col="fault_duration_pct",
        split_col=split_col,
        save_dir=args.save_dir,
    )


if __name__ == "__main__":
    main()
