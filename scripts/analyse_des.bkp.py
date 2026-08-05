#!/usr/bin/env python3
"""
analyse_des.py
==========================

Standalone script that:
  1. Walks a base directory looking for experiment subfolders (each containing
     a `data/` folder with `*_exp_results.csv` files).
  2. Reads experiment parameters (rho, rho_fault, fault_duration, sim_time,
     fault_time, ...) out of each experiment's own `run_params.txt` file.
  3. Classifies each experiment as 'stable', 'vulnerable', or 'metastable'
     following the Bronson et al. definitions of system state, evaluated over
     the last 3 time windows of the post-fault load period:

        • Metastable : ANY of the last 3 windows has a goodput ratio below
                        --goodput-threshold. This is the metastable failure
                        state itself -- a permanent overload with ultra-low
                        goodput that (per Bronson et al.) persists even after
                        the triggering fault has been removed.
        • Stable     : no window has ultra-low goodput, AND at least one
                        window's KS statistic (vs. the pre-fault baseline) is
                        below --ks-threshold -- i.e. the queueing behaviour
                        has settled back to the low-load baseline at least
                        once. A stable system is one under a low enough load
                        that it recovers fully from temporary overloads.
        • Vulnerable : no window has ultra-low goodput, but every window's KS
                        statistic is at or above --ks-threshold -- the system
                        handles the (high) offered load without its goodput
                        collapsing, but its queueing behaviour never returns
                        to the low-load baseline. High load that is handled
                        fine on its own, but which has not been shown to be
                        low enough to fully recover, and so may be tipped
                        into a metastable failure by a future trigger.

  4. Plots per-experiment queue length, latency percentiles, and **goodput 
     over time** for each server.
  5. Plots a per-experiment KS/goodput summary bar chart and a 2D
     vulnerability map.  (No monotonicity enforcement is applied.)

Usage
-----
    python analyse_des.py /path/to/experiments ./plots \
        --ks-threshold 0.1 \
        --goodput-threshold 0.5 \
        --comparison-window 10

The first positional argument is the input folder to walk for experiment
subfolders; the second is the output folder that all plots and a
`classification_results.csv` are written to.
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
from numpy.lib.stride_tricks import sliding_window_view
from pathlib import Path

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
DEFAULT_GOODPUT_THRESHOLD = 0.50
DEFAULT_COMPARISON_WINDOW = 10.0
NUM_LOAD_WINDOWS = 3  # "last 3 time windows of the load period"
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


def load_experiment_events(data_dir):
    """Read and concatenate every `*_exp_results.csv` file in `data_dir` into
    a single, numeric, time-sorted DataFrame of per-event rows (see the
    column reinterpretation note above)."""
    frames = []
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

            df[numeric_cols] = df[numeric_cols].apply(pd.to_numeric, errors="coerce")
            df = df.dropna(subset=["timestamp", "latency", "dropped"])
            frames.append(df)
        except Exception as e:
            print(f"  Warning: {f}: {e}")

    if not frames:
        return pd.DataFrame(columns=CSV_COLUMNS)

    events = pd.concat(frames, ignore_index=True)
    events = events.sort_values("timestamp").reset_index(drop=True)
    return events


def get_load_windows(fault_end, sim_time, window_size, num_windows=NUM_LOAD_WINDOWS):
    """Return the last `num_windows` non-overlapping windows of length
    `window_size` that fit entirely inside the post-fault load period
    [fault_end, sim_time], in chronological order. Returns [] if the load
    period is too short to fit `num_windows` full windows."""
    windows = []
    for i in range(num_windows):
        w_hi = sim_time - i * window_size
        w_lo = w_hi - window_size
        windows.append((w_lo, w_hi))
    windows.reverse()  # chronological order, oldest -> newest

    if windows[0][0] < fault_end:
        return []  # load period too short for `num_windows` full windows
    return windows


def window_goodput_ratio(events, w_lo, w_hi):
    """Fraction of request outcomes in [w_lo, w_hi] that were NOT dropped,
    recovered from the increase in the cumulative `dropped` counter over the
    window versus the number of event rows observed in the window."""
    mask = (events["timestamp"] >= w_lo) & (events["timestamp"] <= w_hi)
    win = events.loc[mask]
    n_total = len(win)
    if n_total == 0:
        return None, 0

    dropped_before = events.loc[events["timestamp"] < w_lo, "dropped"]
    dropped_start = (
        dropped_before.iloc[-1] if len(dropped_before) else win["dropped"].iloc[0]
    )
    dropped_end = win["dropped"].iloc[-1]

    n_dropped = max(0.0, dropped_end - dropped_start)
    n_dropped = min(n_dropped, n_total)  # guard against counter resets/noise

    goodput_ratio = 1.0 - (n_dropped / n_total)
    return goodput_ratio, n_total


def window_ks_statistic(events, baseline_latency, w_lo, w_hi):
    """KS statistic between the pre-fault baseline latency distribution and
    the latency distribution observed in [w_lo, w_hi]."""
    mask = (events["timestamp"] >= w_lo) & (events["timestamp"] <= w_hi)
    win_latency = events.loc[mask, "latency"].to_numpy(dtype=float)
    if len(win_latency) < MIN_SAMPLES or len(baseline_latency) < MIN_SAMPLES:
        return None, len(win_latency)
    ks, _ = ks_2samp(baseline_latency, win_latency)
    return ks, len(win_latency)


# ──────────────────────────────────────────────────────────────────────────
# Per‑server plotting utilities
# ──────────────────────────────────────────────────────────────────────────


def plot_queue_vs_time(output_dir, events, server_tag=""):
    """Queue length over time."""
    if events.empty:
        return
    suffix = f"_{server_tag}" if server_tag else ""
    plt.figure(figsize=(10, 6))
    plt.plot(events["timestamp"], events["queue_length"])
    plt.xlabel("Simulation time (s)")
    plt.ylabel("Queue length")
    title = "Queue Size vs Time"
    if server_tag:
        title += f"  [{server_tag}]"
    plt.title(title)
    plt.grid(True)
    plt.savefig(output_dir / f"queue_vs_time{suffix}.png", bbox_inches="tight", dpi=150)
    plt.close()


def plot_latency_percentiles_vs_time(output_dir, events, server_tag=""):
    """Rolling latency percentiles over time."""
    if events.empty:
        return
    lat_data = events[["timestamp", "latency"]].copy()
    times = lat_data["timestamp"].values
    latencies = lat_data["latency"].values

    WINDOW = min(100, len(latencies))
    if WINDOW < 10:
        return

    windows = sliding_window_view(latencies, WINDOW)
    p50 = np.percentile(windows, 50, axis=1)
    p95 = np.percentile(windows, 95, axis=1)
    p99 = np.percentile(windows, 99, axis=1)
    plot_times = times[WINDOW - 1 :]

    fig, ax = plt.subplots(figsize=(10, 6))
    ax.plot(plot_times, p50, label="p50")
    ax.plot(plot_times, p95, label="p95")
    ax.plot(plot_times, p99, label="p99")
    ax.set_xlabel("Simulation time (s)")
    ax.set_ylabel("Latency (ms)")
    title = f"Rolling Latency Percentiles (window={WINDOW})"
    if server_tag:
        title += f"  [{server_tag}]"
    ax.set_title(title)
    ax.grid(True)
    ax.legend(loc="upper left")

    suffix = f"_{server_tag}" if server_tag else ""
    plt.savefig(
        output_dir / f"latency_percentiles_vs_time{suffix}.png",
        dpi=150,
        bbox_inches="tight",
    )
    plt.close()


def plot_goodput_vs_time(output_dir, events, window_size, server_tag=""):
    """Sliding‑window goodput ratio over the whole simulation.
    window_size: length of the sliding window (in seconds)."""
    if events.empty or window_size <= 0:
        return

    t_min, t_max = events["timestamp"].min(), events["timestamp"].max()
    if t_max - t_min < window_size:
        return

    step = 1.0  # one second step
    results = []
    t = t_min
    while t + window_size <= t_max:
        gp, n_total = window_goodput_ratio(events, t, t + window_size)
        if gp is not None and n_total >= MIN_SAMPLES:
            results.append((t + window_size / 2, gp))  # centre of window
        t += step

    if not results:
        return

    times, gps = zip(*results)
    suffix = f"_{server_tag}" if server_tag else ""
    plt.figure(figsize=(10, 6))
    plt.plot(times, gps)
    plt.xlabel("Simulation time (s)")
    plt.ylabel("Goodput ratio")
    plt.ylim(-0.05, 1.05)
    title = f"Goodput over time (window={window_size}s)"
    if server_tag:
        title += f"  [{server_tag}]"
    plt.title(title)
    plt.grid(True)
    plt.savefig(
        output_dir / f"goodput_vs_time{suffix}.png", bbox_inches="tight", dpi=150
    )
    plt.close()


# ──────────────────────────────────────────────────────────────────────────
# Classification (Bronson et al.: metastable / stable / vulnerable)
# ──────────────────────────────────────────────────────────────────────────


def classify_experiments(base_dir, ks_threshold, goodput_threshold, comparison_window):
    """
    For each experiment:
      1. Build the pre-fault baseline latency sample (same window definition
         as before: [0, comparison_window)).
      2. Build the last NUM_LOAD_WINDOWS windows of the post-fault load
         period, each of length `comparison_window`, ending at sim_time.
      3. For each window compute a goodput ratio and a KS statistic (vs. the
         baseline).
      4. Apply the Bronson et al. classification rule:
           - metastable  if ANY window's goodput ratio < goodput_threshold
           - stable      if no window is ultra-low-goodput AND
                            ANY window's KS < ks_threshold
           - vulnerable  if no window is ultra-low-goodput AND
                            ALL windows' KS >= ks_threshold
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
        if pre_hi > fault_start:
            print(
                f"  Skipping {d}: comparison_window={comparison_window} makes the "
                f"pre-fault window [0, {pre_hi}) overlap fault_time={fault_start}"
            )
            continue

        data_dir = os.path.join(d, "data")
        if not os.path.isdir(data_dir):
            print(f"  Skipping {d}: no data/ directory")
            continue

        events = load_experiment_events(data_dir)
        if events.empty:
            print(f"  Skipping {d}: no readable event data")
            continue

        pre_mask = (events["timestamp"] >= pre_lo) & (events["timestamp"] < pre_hi)
        baseline_latency = events.loc[pre_mask, "latency"].to_numpy(dtype=float)
        if len(baseline_latency) < MIN_SAMPLES:
            print(
                f"  Skipping {d}: only {len(baseline_latency)} pre-fault samples in "
                f"[{pre_lo}, {pre_hi}) (need >= {MIN_SAMPLES})"
            )
            continue

        windows = get_load_windows(
            fault_end, sim_time, comparison_window, NUM_LOAD_WINDOWS
        )
        if not windows:
            print(
                f"  Skipping {d}: post-fault load period [{fault_end}, {sim_time}] is too "
                f"short to fit {NUM_LOAD_WINDOWS} windows of size {comparison_window}"
            )
            continue

        ks_values, goodput_values, window_info = [], [], []
        skip = False
        for w_lo, w_hi in windows:
            ks, n_ks = window_ks_statistic(events, baseline_latency, w_lo, w_hi)
            goodput, n_gp = window_goodput_ratio(events, w_lo, w_hi)

            if ks is None:
                print(
                    f"  Skipping {d}: only {n_ks} latency samples in window "
                    f"[{w_lo}, {w_hi}] (need >= {MIN_SAMPLES})"
                )
                skip = True
                break
            if goodput is None:
                print(f"  Skipping {d}: no event rows in window [{w_lo}, {w_hi}]")
                skip = True
                break

            ks_values.append(ks)
            goodput_values.append(goodput)
            window_info.append(
                {"lo": w_lo, "hi": w_hi, "ks": ks, "goodput": goodput, "n": n_gp}
            )

        if skip:
            continue

        goodput_min = min(goodput_values)
        ks_min = min(ks_values)
        ks_max = max(ks_values)

        if goodput_min < goodput_threshold:
            label = "metastable"
        elif ks_min < ks_threshold:
            label = "stable"
        else:
            label = "vulnerable"

        # ── Per‑server processing ──────────────────────────────────────
        servers = events["server"].unique()
        for srv in servers:
            srv_events = events[events["server"] == srv]
            if srv_events.empty:
                continue

            # Per‑server baseline & classification
            srv_baseline = srv_events[
                (srv_events["timestamp"] >= pre_lo) & (srv_events["timestamp"] < pre_hi)
            ]["latency"]
            if len(srv_baseline) < MIN_SAMPLES:
                continue

            srv_ks_values, srv_goodput_values = [], []
            for w_lo, w_hi in windows:
                ks, _ = window_ks_statistic(srv_events, srv_baseline.values, w_lo, w_hi)
                goodput, _ = window_goodput_ratio(srv_events, w_lo, w_hi)
                if ks is None or goodput is None:
                    break
                srv_ks_values.append(ks)
                srv_goodput_values.append(goodput)
            else:
                # Classification for this server
                if min(srv_goodput_values) < goodput_threshold:
                    srv_label = "metastable"
                elif min(srv_ks_values) < ks_threshold:
                    srv_label = "stable"
                else:
                    srv_label = "vulnerable"

                exp_id = os.path.basename(d)
                rec = {
                    **params,
                    "exp_id": exp_id,
                    "server": int(srv),
                    "label": srv_label,
                    "ks_min": min(srv_ks_values),
                    "ks_max": max(srv_ks_values),
                    "goodput_min": min(srv_goodput_values),
                    "ks_windows": srv_ks_values,
                    "goodput_windows": srv_goodput_values,
                    "load_windows": windows,
                    "baseline_size": len(srv_baseline),
                    "comparison_window": comparison_window,
                    "pre_lo": pre_lo,
                    "pre_hi": pre_hi,
                }
                results.append(rec)

                # Per‑server output directory
                srv_out_dir = Path(args.output_dir) / exp_id
                srv_out_dir.mkdir(parents=True, exist_ok=True)
                tag = f"server{int(srv)}"
                plot_queue_vs_time(srv_out_dir, srv_events, server_tag=tag)
                plot_latency_percentiles_vs_time(
                    srv_out_dir, srv_events, server_tag=tag
                )
                plot_goodput_vs_time(
                    srv_out_dir, srv_events, comparison_window, server_tag=tag
                )

    return pd.DataFrame(results)


# ──────────────────────────────────────────────────────────────────────────
# Aggregate plotting
# ──────────────────────────────────────────────────────────────────────────


def plot_ks_summary(df_results, ks_threshold, goodput_threshold, save_path=None):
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
    ax.bar(range(n), df_sorted["ks_min"], color=colors)

    ax.axhline(
        ks_threshold,
        color="#e67e22",
        linestyle="--",
        lw=1.2,
        label=f"KS threshold (stable/vulnerable) = {ks_threshold}",
    )

    ax.set_xticks(range(n))
    ax.set_xticklabels(labels, rotation=90, fontsize=7)
    ax.set_ylabel(
        "min KS statistic across last 3 load windows (vs. pre-fault baseline)"
    )
    ax.set_title(
        f"KS Summary  (ks_threshold={ks_threshold}, goodput_threshold={goodput_threshold},  "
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
            "ks_min",
            "ks_max",
            "goodput_min",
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
        description="Classify experiments using the Bronson et al. stable / "
        "vulnerable / metastable definitions (goodput + KS over the last 3 "
        "load-period windows)"
    )
    parser.add_argument(
        "--input-dir",
        type=str,
        help="Base directory to walk for experiment subfolders.",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        help="Directory to write all output files to.",
    )
    parser.add_argument(
        "--ks-threshold",
        type=float,
        default=DEFAULT_KS_THRESHOLD,
        help="KS below which a window's tail matches the pre-fault baseline "
        f"(used for the stable/vulnerable distinction). (default: {DEFAULT_KS_THRESHOLD})",
    )
    parser.add_argument(
        "--goodput-threshold",
        type=float,
        default=DEFAULT_GOODPUT_THRESHOLD,
        help="Goodput ratio below which a window is considered ultra-low-goodput "
        f"(triggers the metastable label). (default: {DEFAULT_GOODPUT_THRESHOLD})",
    )
    parser.add_argument(
        "--comparison-window",
        type=float,
        default=DEFAULT_COMPARISON_WINDOW,
        help="Seconds spanned by the pre-fault baseline window and by each of "
        f"the {NUM_LOAD_WINDOWS} post-fault load-period windows (default: "
        f"{DEFAULT_COMPARISON_WINDOW}).",
    )
    parser.add_argument("--split-col", default="rho_fault")
    global args
    args = parser.parse_args()

    matplotlib.use("Agg")
    global output_dir
    output_dir = Path(
        args.output_dir
    )  # needed inside classify_experiments for per‑server dirs
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"Classifying experiments under: {args.input_dir}")
    df_results = classify_experiments(
        base_dir=args.input_dir,
        ks_threshold=args.ks_threshold,
        goodput_threshold=args.goodput_threshold,
        comparison_window=args.comparison_window,
    )

    if len(df_results) == 0:
        print("No valid experiments found.")
        sys.exit(0)

    # Summary
    cols = [
        c
        for c in [
            "rho",
            "rho_fault",
            "fault_duration",
            "fault_duration_pct",
            "ks_min",
            "ks_max",
            "goodput_min",
            "label",
        ]
        if c in df_results.columns
    ]
    print(df_results[cols].to_string(index=False))

    results_csv_path = output_dir / "classification_results.csv"
    export_cols = [
        c
        for c in df_results.columns
        if c not in ("ks_windows", "goodput_windows", "load_windows")
    ]
    df_results[export_cols].to_csv(results_csv_path, index=False)
    print(f"Saved: {results_csv_path}")

    ks_summary_path = output_dir / "ks_summary.png"
    plot_ks_summary(
        df_results,
        ks_threshold=args.ks_threshold,
        goodput_threshold=args.goodput_threshold,
        save_path=ks_summary_path,
    )

    split_col = args.split_col if args.split_col else None
    plot_vulnerability_analysis(
        df_results,
        ks_threshold=args.ks_threshold,
        x_col="rho",
        y_col="fault_duration_pct",
        split_col=split_col,
        save_dir=output_dir,
    )


if __name__ == "__main__":
    main()
