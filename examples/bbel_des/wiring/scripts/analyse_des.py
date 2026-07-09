#!/usr/bin/env python3
"""
analyse_des.py
==========================

Standalone script that:
  1. Walks a base directory looking for experiment subfolders (each containing
     a `data/` folder with `*_exp_results.csv` files).
  2. Parses experiment parameters (rho, fault_duration_pct, retry, queue,
     timeout, ...) out of each experiment's directory name.
  3. Classifies each experiment as 'stable' / 'vulnerable' / 'metastable'
     (Bronson et al. definitions of system states -- see classify_by_ks_trend
     docstring below). There is no "recovering" state.
  4. Plots a per-experiment KS-trend grid and a 2D vulnerability map, in the
     same visual style as analyse_sweep.py's plot_ks_trends /
     plot_vulnerability_analysis.

Usage
-----
    python metastability_analysis.py /path/to/experiments \
        --ks-threshold 0.1 \
        --sim-time 1000 \
        --fault-start-ratio 0.3 \
        --n-windows 20 \
        --settling-window 3 \
        --goodput-threshold 0.5 \
        --save-dir ./plots

If --save-dir is omitted, plots are shown interactively (plt.show()).

NOTE ON DIRECTORY NAMING
-------------------------
`parse_dir_name()` below uses a generic regex that looks for tokens such as
`rho0.7`, `rho_0.7`, `fd0.05`, `fault_duration_pct_0.05`, `retry3`,
`queue10`, `timeout50`, etc. anywhere in the directory's basename. If your
experiment folders use a different naming convention, adjust the
`PARAM_PATTERNS` dict near the top of the script — everything downstream
just consumes whatever dict comes out of `parse_dir_name()`.

NOTE ON GOODPUT
----------------
Classification (like analyse_sweep.py) depends on a per-window "goodput
ratio". max_throughput is assumed unknown, so goodput can't be normalized
against any notion of system capacity -- not raw max_throughput, and not
rho * max_throughput either, since rho is only given_throughput /
max_throughput and so is anchored on the same unknown quantity.

Instead, goodput ratio is computed directly from the data as an empirical
success rate for each window:

    successes_in_window / (successes_in_window + drops_in_window)

i.e. the fraction of requests that actually arrived in that window (served
or dropped) which were served successfully. This needs no external
throughput knowledge and maps directly onto the Bronson et al. notion of a
metastable failure: a persistent collapse in the fraction of offered work
the system completes, independent of the absolute amount of that work.

A window with zero arrivals is treated as goodput_ratio = 0.0 -- a total
stall is itself a symptom of collapse, not an absence of evidence.
"""

import argparse
import glob
import os
import re
import sys

import numpy as np
import pandas as pd
import matplotlib

import matplotlib.pyplot as plt
from scipy.stats import ks_2samp, linregress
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
N_WINDOWS = 20
SETTLING_WINDOW = 3  # number of trailing windows examined for classification
DEFAULT_GOODPUT_THRESHOLD = 0.5  # fraction of arrived requests below which a
# window counts as "ultra-low goodput"

# Maps "token found in dir name" -> "key in the params dict".
# Add / edit entries here if your directories encode parameters differently.
PARAM_PATTERNS = {
    "rho": r"rho[_=]?([0-9]*\.?[0-9]+)",
    "fault_duration_pct": r"(?:fault_duration_pct|fd)[_=]?([0-9]*\.?[0-9]+)",
    "retry": r"retry[_=]?([0-9]*\.?[0-9]+)",
    "queue": r"queue[_=]?([0-9]*\.?[0-9]+)",
    "timeout": r"timeout[_=]?([0-9]*\.?[0-9]+)",
}


# ──────────────────────────────────────────────────────────────────────────
# Discovery / parsing helpers
# ──────────────────────────────────────────────────────────────────────────


def find_experiment_dirs(base_dir):
    """
    Recursively find experiment directories: any directory that contains a
    'data' subfolder with at least one '*_exp_results.csv' file.
    Returns the *experiment* directory (the parent of 'data'), not the
    'data' folder itself.
    """
    exp_dirs = []
    for root, dirs, files in os.walk(base_dir):
        if os.path.basename(root) == "data":
            if glob.glob(os.path.join(root, "*_exp_results.csv")):
                exp_dirs.append(os.path.dirname(root))
    return exp_dirs


def parse_dir_name(name):
    """
    Extract experiment parameters from a directory's basename using the
    regex patterns in PARAM_PATTERNS. Returns None if nothing matched
    (dir is presumably not an experiment dir).
    """
    params = {}
    for key, pattern in PARAM_PATTERNS.items():
        m = re.search(pattern, name, flags=re.IGNORECASE)
        if m:
            params[key] = float(m.group(1))

    if not params:
        return None

    # sensible default so downstream code (which divides by fault_duration_pct)
    # doesn't blow up if it wasn't present in the name
    params.setdefault("fault_duration_pct", 0.01)

    return params


# ──────────────────────────────────────────────────────────────────────────
# Classification
# ──────────────────────────────────────────────────────────────────────────


def classify_by_ks_trend(
    base_dir,
    ks_threshold,
    sim_time,
    fault_start_ratio,
    n_windows=N_WINDOWS,
    settling_window=SETTLING_WINDOW,
    goodput_threshold=DEFAULT_GOODPUT_THRESHOLD,
):
    """
    Splits post-fault time into n_windows equal slices. For each slice,
    computes the KS statistic between the pre-fault and that slice's latency
    distribution, and a goodput ratio (empirical success rate, see below).

    GOODPUT RATIO (capacity-free):
    -------------------------------
    max_throughput is assumed unknown, so goodput cannot be normalized
    against any notion of system capacity (neither raw max_throughput, nor
    rho * max_throughput, since rho itself is only given_throughput /
    max_throughput -- both anchor on the same unknown quantity).

    Instead, goodput ratio is defined directly from the data as the
    empirical success rate within the window:

        successes_in_window / (successes_in_window + drops_in_window)

    i.e. the fraction of requests that *arrived* in that window (whether
    served or dropped) which were actually served successfully. This
    requires no external throughput knowledge -- it's computed purely from
    each window's own arrivals -- and it maps directly onto the Bronson et
    al. notion of metastable failure: a persistent collapse in the fraction
    of offered work the system is able to complete, independent of how much
    work that happens to be in absolute terms.

    A window with zero arrivals (no requests at all in that slice) is
    treated as goodput_ratio = 0.0 -- a total stall is itself a sign of
    collapse, not an absence of evidence.

    Classification (Bronson et al. definitions of system states, evaluated
    over the last `settling_window` post-fault windows):

        - metastable : ANY of the last `settling_window` windows has a
                       goodput ratio below goodput_threshold. This is the
                       metastable failure state itself -- a permanent
                       overload with ultra-low goodput that (per Bronson et
                       al.) persists even after the triggering fault has
                       been removed. That's why we look at the tail end of
                       the post-fault period rather than at its peak.

        - stable     : no window in the tail has ultra-low goodput, AND at
                       least one of those windows' KS statistic is below
                       ks_threshold -- i.e. the latency distribution has
                       settled back to the pre-fault baseline. A stable
                       system is one under a low enough load that it
                       recovers fully from temporary overloads.

        - vulnerable : no window in the tail has ultra-low goodput, but
                       every one of those windows' KS statistic is at or
                       above ks_threshold -- the system is handling the
                       (post-fault) load without its goodput collapsing,
                       but its latency distribution never returns to the
                       pre-fault baseline, so it remains a candidate for
                       being tipped into a metastable failure by a future
                       trigger.

    There is no "recovering" state: whether the KS trend happens to be
    trending down or not, a system that hasn't (yet) shown a
    baseline-matching window in the observed tail is classified as
    vulnerable, not as provisionally recovering.
    """
    results = []

    exp_dirs = sorted(find_experiment_dirs(base_dir))
    if not exp_dirs:
        print(f"  No experiment directories found under: {base_dir}")
        return pd.DataFrame(results)

    for d in exp_dirs:
        params = parse_dir_name(os.path.basename(d))
        if params is None:
            continue

        fd_pct = params.get("fault_duration_pct", 0.01)
        fault_start = fault_start_ratio * sim_time
        fault_end = fault_start + fd_pct * sim_time
        post_total = sim_time - fault_end

        if post_total <= 0:
            print(f"  Skipping {d}: fault window covers entire sim_time")
            continue

        window_size = post_total / n_windows

        data_dir = os.path.join(d, "data")
        if not os.path.isdir(data_dir):
            continue

        all_t, all_lat, all_dropped = [], [], []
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
                    pd.to_numeric,
                    errors="coerce",
                )

                df = df.dropna(subset=["timestamp", "latency"])

                all_t.extend(df["timestamp"].to_numpy(dtype=float))
                all_lat.extend(df["latency"].to_numpy(dtype=float))
                all_dropped.extend(df["dropped"].fillna(0).to_numpy(dtype=float))
            except Exception as e:
                print(f"  Warning: {f}: {e}")

        t = np.array(all_t)
        lat = np.array(all_lat)
        dropped = (
            pd.to_numeric(pd.Series(all_dropped), errors="coerce").fillna(0).to_numpy()
            > 0
        )
        success = ~dropped

        pre = lat[t < fault_start]

        if len(pre) < 10:
            continue

        # ── compute KS + goodput for each post-fault window ─────────────
        window_ks = []
        window_mids = []
        goodput_ratios = []
        for i in range(n_windows):
            w_start = fault_end + i * window_size
            w_end = fault_end + (i + 1) * window_size
            mask = (t >= w_start) & (t < w_end)
            post_w = lat[mask]

            if len(post_w) < 10:
                window_ks.append(np.nan)
            else:
                ks, _ = ks_2samp(pre, post_w)
                window_ks.append(ks)
            window_mids.append((w_start + w_end) / 2)

            successes = success[mask].sum()
            drops = dropped[mask].sum()
            arrivals = successes + drops
            gr = (successes / arrivals) if arrivals > 0 else 0.0
            goodput_ratios.append(gr)

        window_ks = np.array(window_ks)
        window_mids = np.array(window_mids)
        goodput_ratios = np.array(goodput_ratios)
        valid = ~np.isnan(window_ks)

        if valid.sum() < 2:
            continue

        # ── classify on the last `settling_window` windows ──────────────
        lookback = min(settling_window, len(window_ks))
        ks_tail = window_ks[-lookback:]
        goodput_tail = goodput_ratios[-lookback:]

        if np.any(goodput_tail < goodput_threshold):
            label = "metastable"
        else:
            ks_tail_valid = ks_tail[~np.isnan(ks_tail)]
            settled_to_baseline = (
                np.any(ks_tail_valid < ks_threshold) if len(ks_tail_valid) else False
            )
            label = "stable" if settled_to_baseline else "vulnerable"

        # Informational fields (not used for classification)
        final_ks = window_ks[valid][-1]
        last_ks_for_slope = window_ks[valid][-settling_window:]
        tail_slope = (
            linregress(np.arange(len(last_ks_for_slope)), last_ks_for_slope)[0]
            if len(last_ks_for_slope) >= 2
            else 0.0
        )
        overall_slope = (
            linregress(np.where(valid)[0], window_ks[valid])[0]
            if valid.sum() >= 2
            else 0.0
        )

        results.append(
            {
                **params,
                "label": label,
                "final_ks": final_ks,
                "tail_slope": tail_slope,
                "overall_slope": overall_slope,
                "window_ks": window_ks.tolist(),
                "window_mids": window_mids.tolist(),
                "goodput_ratios": goodput_ratios.tolist(),
                "fault_start": fault_start,
                "fault_end": fault_end,
            }
        )

    return pd.DataFrame(results)


# ──────────────────────────────────────────────────────────────────────────
# Plot 1: per-experiment KS trend grid
# ──────────────────────────────────────────────────────────────────────────


def plot_ks_trends(df_results, ks_threshold, save_path=None):
    """
    One subplot per experiment showing the KS trajectory over post-fault
    windows. Coloured by classification: green=stable, orange=vulnerable,
    red=metastable. The real KS curve is plotted regardless of label --
    including for experiments classified metastable, since a metastable
    label is driven by collapsed goodput, not by the absence of a KS trend,
    and that trend is still informative to see. A "METASTABLE FAILURE
    (no KS data)" placeholder is shown only when there's no usable KS data
    at all (e.g. every window had too few samples).
    """
    color_map = {"stable": "#2ecc71", "vulnerable": "#e67e22", "metastable": "#e74c3c"}

    n = len(df_results)
    if n == 0:
        print("No experiments to plot (plot_ks_trends).")
        return

    ncols = min(3, n)
    nrows = int(np.ceil(n / ncols))
    fig, axes = plt.subplots(
        nrows, ncols, figsize=(5 * ncols, 3.5 * nrows), squeeze=False
    )
    axes_flat = axes.flatten()

    for ax, (_, row) in zip(axes_flat, df_results.iterrows()):
        ks_vals = np.array(row["window_ks"])
        mids = np.array(row["window_mids"])

        name_bits = []
        for key in ("rho", "fault_duration_pct", "retry", "timeout", "queue"):
            if key in row and pd.notna(row[key]):
                name_bits.append(f"{key}={row[key]}")
        exp_name = "  ".join(name_bits)

        col = color_map[row["label"]]
        valid = ~np.isnan(ks_vals) if len(ks_vals) else np.array([], dtype=bool)

        if valid.sum() == 0:
            ax.text(
                0.5,
                0.5,
                "METASTABLE FAILURE\n(no KS data)",
                transform=ax.transAxes,
                ha="center",
                va="center",
                fontsize=10,
                color=color_map["metastable"],
            )
            ax.set_title(f"{exp_name}\n{row['label']}", fontsize=8)
        else:
            ax.plot(mids[valid], ks_vals[valid], color=col, lw=2, marker="o")
            ax.axhline(ks_threshold, color="#c0392b", linestyle="--", lw=1.2)
            ax.set_title(
                f"{exp_name}\n{row['label']} (KS={row['final_ks']:.3f})",
                fontsize=8,
            )

        ax.set_xlabel("Simulation time")
        ax.set_ylabel("KS statistic")

    for ax in axes_flat[n:]:
        ax.set_visible(False)

    fig.suptitle(
        f"KS Trends  (threshold={ks_threshold},  "
        f'stable={(df_results["label"] == "stable").sum()}  '
        f'vulnerable={(df_results["label"] == "vulnerable").sum()}  '
        f'metastable={(df_results["label"] == "metastable").sum()})',
        fontsize=11,
        y=1.02,
    )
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
            "fault_duration_pct",
            "retry",
            "timeout",
            "queue",
            "final_ks",
            "tail_slope",
            "overall_slope",
            "label",
        ]
        if c in df_results.columns
    ]
    print(
        df_results[cols]
        .sort_values(
            ["label"] + [c for c in ["rho", "fault_duration_pct"] if c in cols]
        )
        .to_string(index=False)
    )


# ──────────────────────────────────────────────────────────────────────────
# Plot 2: 2D vulnerability map
# ──────────────────────────────────────────────────────────────────────────


def plot_vulnerability_analysis(
    df,
    ks_threshold,
    x_col="rho",
    y_col="fault_duration_pct",
    timeout_col="timeout",
    xlabel="ρ (utilization)",
    ylabel="Trigger Duration (fault duration %)",
    title="Metastability Vulnerability Analysis",
    save_dir=None,
):
    """
    Renders the stable / vulnerable / metastable regions as solid filled
    blocks with dashed black boundary curves and bold labels drawn directly
    on the regions (no legend, no per-point scatter markers) -- one plot per
    distinct timeout value found in the data.
    """
    required = {"label", x_col, y_col}
    if not required.issubset(df.columns):
        raise ValueError(f"df must contain columns: {required}")

    has_timeout = timeout_col in df.columns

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

    if has_timeout:
        timeout_values = sorted(df[timeout_col].dropna().unique())
    else:
        timeout_values = [None]

    def _pad(a, frac=0.05, fallback=0.01):
        d = a.max() - a.min()
        return d * frac if d > 0 else fallback

    for timeout_val in timeout_values:

        if timeout_val is not None:
            plot_df = df[df[timeout_col] == timeout_val].copy()
            if plot_df.empty:
                continue
            current_title = f"{title} — timeout={timeout_val:.0f}"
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

        # Bold region labels placed at each region's centroid.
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
            suffix = f"_timeout{timeout_val:.0f}" if timeout_val is not None else ""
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
        description="Classify experiments by post-fault KS-statistic/goodput trend and "
        "plot a metastability vulnerability map."
    )
    parser.add_argument(
        "base_dir", help="Directory to recursively search for experiments."
    )
    parser.add_argument(
        "--ks-threshold",
        type=float,
        default=DEFAULT_KS_THRESHOLD,
        help=f"KS statistic below which a window matches the pre-fault baseline "
        f"(default: {DEFAULT_KS_THRESHOLD})",
    )
    parser.add_argument(
        "--sim-time",
        type=float,
        default=1000.0,
        help="Total simulation time per experiment, in the same units as 'timestamp' (default: 1000)",
    )
    parser.add_argument(
        "--fault-start-ratio",
        type=float,
        default=0.3,
        help="Fraction of sim_time at which the fault begins (default: 0.3)",
    )
    parser.add_argument(
        "--n-windows",
        type=int,
        default=N_WINDOWS,
        help=f"Number of equal post-fault time slices (default: {N_WINDOWS})",
    )
    parser.add_argument(
        "--settling-window",
        type=int,
        default=SETTLING_WINDOW,
        help=f"Number of trailing windows examined for classification (default: {SETTLING_WINDOW})",
    )
    parser.add_argument(
        "--goodput-threshold",
        type=float,
        default=DEFAULT_GOODPUT_THRESHOLD,
        help=f"Fraction of arrived requests below which a window is 'ultra-low goodput' "
        f"(default: {DEFAULT_GOODPUT_THRESHOLD})",
    )
    parser.add_argument(
        "--save-dir",
        default=None,
        help="If given, save plots as PNGs here instead of showing them interactively.",
    )
    args = parser.parse_args()

    if args.save_dir:
        matplotlib.use("Agg")
        os.makedirs(args.save_dir, exist_ok=True)

    print(f"Classifying experiments under: {args.base_dir}")
    df_trends = classify_by_ks_trend(
        base_dir=args.base_dir,
        ks_threshold=args.ks_threshold,
        sim_time=args.sim_time,
        fault_start_ratio=args.fault_start_ratio,
        n_windows=args.n_windows,
        settling_window=args.settling_window,
        goodput_threshold=args.goodput_threshold,
    )

    print(f"Found {len(df_trends)} experiments.")
    if len(df_trends) == 0:
        print(
            "No experiments found. Check base_dir and PARAM_PATTERNS / parse_dir_name()."
        )
        sys.exit(0)

    cols = [
        c
        for c in [
            "rho",
            "fault_duration_pct",
            "timeout",
            "queue",
            "final_ks",
            "tail_slope",
            "label",
        ]
        if c in df_trends.columns
    ]
    print(df_trends[cols].to_string(index=False))

    ks_trend_path = (
        os.path.join(args.save_dir, "ks_trends.png") if args.save_dir else None
    )
    plot_ks_trends(df_trends, ks_threshold=args.ks_threshold, save_path=ks_trend_path)

    plot_vulnerability_analysis(
        df_trends,
        ks_threshold=args.ks_threshold,
        x_col="rho",
        y_col="fault_duration_pct",
        xlabel="ρ (utilization)",
        ylabel="Trigger Duration (fault duration %)",
        title="Metastability Vulnerability Analysis — varying timeout",
        save_dir=args.save_dir,
    )


if __name__ == "__main__":
    main()
