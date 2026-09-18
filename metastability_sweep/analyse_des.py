#!/usr/bin/env python3
"""Classify DES abstract-model experiments as stable/vulnerable/metastable."""

import argparse
import glob
import os
import sys

import numpy as np
import pandas as pd
import matplotlib
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
from scipy.stats import ks_2samp
from scipy.interpolate import griddata
from numpy.lib.stride_tricks import sliding_window_view
from pathlib import Path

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
DEFAULT_PRE_FAULT_BASELINE_WINDOW = 10.0
DEFAULT_POST_FAULT_COMPARISON_WINDOW = 10.0
MIN_SAMPLES = 10

REQUIRED_RUN_PARAMS = {"sim_time", "fault_time", "fault_duration"}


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

    if "fault_duration_pct" not in params:
        if "fault_duration" in params and "sim_time" in params:
            params["fault_duration_pct"] = (
                params["fault_duration"] / params["sim_time"]
            ) * 100.0
        else:
            params["fault_duration_pct"] = float("nan")
    return params


def load_experiment_events(data_dir):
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


def _window_drops_by_server(events, w_lo, w_hi):
    mask = (events["timestamp"] >= w_lo) & (events["timestamp"] <= w_hi)
    win = events.loc[mask]
    result = {}
    for srv, srv_win in win.groupby("server"):
        n_total = len(srv_win)
        if n_total == 0:
            continue
        srv_before = events.loc[
            (events["server"] == srv) & (events["timestamp"] < w_lo), "dropped"
        ]
        dropped_start = (
            srv_before.iloc[-1] if len(srv_before) else srv_win["dropped"].iloc[0]
        )
        dropped_end = srv_win["dropped"].iloc[-1]
        n_dropped = max(0.0, dropped_end - dropped_start)
        n_dropped = min(n_dropped, n_total)
        result[srv] = (n_dropped, n_total)
    return result


def window_goodput_ratio(events, w_lo, w_hi):
    per_server = _window_drops_by_server(events, w_lo, w_hi)
    n_total = sum(n for _, n in per_server.values())
    if n_total == 0:
        return None, 0
    n_dropped = sum(d for d, _ in per_server.values())
    goodput_ratio = 1.0 - (n_dropped / n_total)
    return goodput_ratio, n_total


def window_goodput_by_server(events, w_lo, w_hi):
    per_server = _window_drops_by_server(events, w_lo, w_hi)
    return {
        srv: (1.0 - (n_dropped / n_total))
        for srv, (n_dropped, n_total) in per_server.items()
        if n_total > 0
    }


def window_ks_statistic(events, baseline_latency, w_lo, w_hi):
    mask = (events["timestamp"] >= w_lo) & (events["timestamp"] <= w_hi)
    win_latency = events.loc[mask, "latency"].to_numpy(dtype=float)
    if len(win_latency) < MIN_SAMPLES or len(baseline_latency) < MIN_SAMPLES:
        return None, len(win_latency)
    ks, _ = ks_2samp(baseline_latency, win_latency)
    return ks, len(win_latency)


def plot_queue_vs_time(output_dir, events, server_tag=""):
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
    if events.empty or window_size <= 0:
        return

    t_min, t_max = events["timestamp"].min(), events["timestamp"].max()
    if t_max - t_min < window_size:
        return

    step = 1.0
    results = []
    t = t_min
    while t + window_size <= t_max:
        gp, n_total = window_goodput_ratio(events, t, t + window_size)
        if gp is not None and n_total >= MIN_SAMPLES:
            results.append((t + window_size / 2, gp))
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


def classify_experiments(
    base_dir,
    ks_threshold,
    goodput_threshold,
    pre_fault_baseline_window,
    post_fault_comparison_window,
    output_dir,
):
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

        pre_lo, pre_hi = 0.0, pre_fault_baseline_window
        if pre_hi > fault_start:
            print(
                f"  Skipping {d}: pre_fault_baseline_window={pre_fault_baseline_window} "
                f"makes the pre-fault window [0, {pre_hi}) overlap fault_time={fault_start}"
            )
            continue

        post_lo, post_hi = sim_time - post_fault_comparison_window, sim_time
        if post_lo < fault_end:
            print(
                f"  Skipping {d}: post_fault_comparison_window={post_fault_comparison_window} "
                f"makes the post-fault window [{post_lo}, {post_hi}) overlap the fault "
                f"itself (fault ends at {fault_end})"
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

        goodput, n_gp = window_goodput_ratio(events, post_lo, post_hi)
        if goodput is None:
            print(f"  Skipping {d}: no event rows in window [{post_lo}, {post_hi}]")
            continue

        per_server_goodput = window_goodput_by_server(events, post_lo, post_hi)
        if per_server_goodput:
            worst_server_id = min(per_server_goodput, key=per_server_goodput.get)
            worst_server_goodput = per_server_goodput[worst_server_id]
        else:
            worst_server_id, worst_server_goodput = None, goodput

        ks, n_ks = window_ks_statistic(events, baseline_latency, post_lo, post_hi)
        if ks is None:
            print(
                f"  Skipping {d}: only {n_ks} latency samples in comparison window "
                f"[{post_lo}, {post_hi}] (need >= {MIN_SAMPLES})"
            )
            continue

        if worst_server_goodput < goodput_threshold:
            label = "metastable"
        elif ks < ks_threshold:
            label = "stable"
        else:
            label = "vulnerable"

        exp_id = os.path.basename(d)
        rec = {
            **params,
            "exp_id": exp_id,
            "label": label,
            "ks": ks,
            "goodput": goodput,
            "goodput_worst_server": worst_server_goodput,
            "goodput_worst_server_id": worst_server_id,
            "baseline_size": len(baseline_latency),
            "pre_fault_baseline_window": pre_fault_baseline_window,
            "post_fault_comparison_window": post_fault_comparison_window,
            "pre_lo": pre_lo,
            "pre_hi": pre_hi,
            "post_lo": post_lo,
            "post_hi": post_hi,
        }
        results.append(rec)

        servers = events["server"].unique()
        srv_out_dir = output_dir / exp_id
        srv_out_dir.mkdir(parents=True, exist_ok=True)
        for srv in servers:
            srv_events = events[events["server"] == srv]
            if srv_events.empty:
                continue
            tag = f"server{int(srv)}"
            plot_queue_vs_time(srv_out_dir, srv_events, server_tag=tag)
            plot_latency_percentiles_vs_time(srv_out_dir, srv_events, server_tag=tag)
            plot_goodput_vs_time(
                srv_out_dir, srv_events, post_fault_comparison_window, server_tag=tag
            )

    return pd.DataFrame(results)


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
        labels.append("\n".join(name_bits) if name_bits else str(row.get("exp_id", "")))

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
    ax.set_ylabel(
        "KS statistic, post-fault comparison window vs. pre-fault baseline"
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
            "ks",
            "goodput",
            "goodput_worst_server",
            "goodput_worst_server_id",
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
    region_legend_labels = {
        "stable": "Stable region",
        "vulnerable": "Vulnerable region",
        "metastable": "Metastable failure region",
    }
    fill_levels = [-0.5, 0.5, 1.5, 2.5]
    fill_colors = [
        region_colors["stable"],
        region_colors["vulnerable"],
        region_colors["metastable"],
    ]
    boundary_levels = [0.5, 1.5]

    legend_handles = [
        Patch(
            facecolor=region_colors[lbl],
            edgecolor="black",
            label=region_legend_labels[lbl],
        )
        for lbl in ("stable", "vulnerable", "metastable")
    ]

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

        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel)
        ax.set_title(current_title)
        ax.set_xlim(grid_rho.min(), grid_rho.max())
        ax.set_ylim(grid_fd.min(), grid_fd.max())
        ax.legend(
            handles=legend_handles,
            loc="upper left",
            bbox_to_anchor=(1.02, 1.0),
            borderaxespad=0.0,
            frameon=True,
        )
        plt.tight_layout()

        if save_dir:
            suffix = f"_{split_col}{split_val:g}" if split_val is not None else ""
            save_path = os.path.join(save_dir, f"vulnerability_map{suffix}.png")
            fig.savefig(save_path, dpi=150, bbox_inches="tight")
            print(f"Saved: {save_path}")
            plt.close(fig)
        else:
            plt.show()


def main():
    parser = argparse.ArgumentParser(
        description="Classify experiments using the Bronson et al. stable / "
        "vulnerable / metastable definitions (goodput + KS, pre-fault baseline "
        "window vs. post-fault comparison window). Run‑level classification; "
        "per‑server diagnostic plots."
    )
    parser.add_argument(
        "--input-dir",
        type=str,
        required=True,
        help="Base directory to walk for experiment subfolders.",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        required=True,
        help="Directory to write all output files to.",
    )
    parser.add_argument(
        "--ks-threshold",
        type=float,
        default=DEFAULT_KS_THRESHOLD,
        help=f"KS threshold (default: {DEFAULT_KS_THRESHOLD})",
    )
    parser.add_argument(
        "--goodput-threshold",
        type=float,
        default=DEFAULT_GOODPUT_THRESHOLD,
        help=f"Goodput threshold (default: {DEFAULT_GOODPUT_THRESHOLD})",
    )
    parser.add_argument(
        "--pre-fault-baseline-window",
        type=float,
        default=DEFAULT_PRE_FAULT_BASELINE_WINDOW,
        help="Length in seconds of the pre-fault baseline window, always "
        f"[0, this) (default: {DEFAULT_PRE_FAULT_BASELINE_WINDOW})",
    )
    parser.add_argument(
        "--post-fault-comparison-window",
        type=float,
        default=DEFAULT_POST_FAULT_COMPARISON_WINDOW,
        help="Length in seconds of the post-fault comparison window, always "
        "[sim_time - this, sim_time) -- i.e. always ending at the "
        f"experiment's end time (default: {DEFAULT_POST_FAULT_COMPARISON_WINDOW})",
    )
    parser.add_argument(
        "--split-col",
        default="rho_fault",
        help="Column to split vulnerability maps on (use 'none' to disable).",
    )
    args = parser.parse_args()

    matplotlib.use("Agg")
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"Classifying experiments under: {args.input_dir}")
    df_results = classify_experiments(
        base_dir=args.input_dir,
        ks_threshold=args.ks_threshold,
        goodput_threshold=args.goodput_threshold,
        pre_fault_baseline_window=args.pre_fault_baseline_window,
        post_fault_comparison_window=args.post_fault_comparison_window,
        output_dir=output_dir,
    )

    if len(df_results) == 0:
        print("No valid experiments found.")
        sys.exit(0)

    cols = [
        c
        for c in [
            "rho",
            "rho_fault",
            "fault_duration",
            "fault_duration_pct",
            "ks",
            "goodput",
            "goodput_worst_server",
            "goodput_worst_server_id",
            "label",
        ]
        if c in df_results.columns
    ]
    print(df_results[cols].to_string(index=False))

    results_csv_path = output_dir / "classification_results.csv"
    df_results.to_csv(results_csv_path, index=False)
    print(f"Saved: {results_csv_path}")

    ks_summary_path = output_dir / "ks_summary.png"
    plot_ks_summary(
        df_results,
        ks_threshold=args.ks_threshold,
        goodput_threshold=args.goodput_threshold,
        save_path=ks_summary_path,
    )

    split_col = args.split_col if args.split_col.lower() != "none" else None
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
