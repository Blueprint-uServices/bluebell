#!/usr/bin/env python3
"""
analyse_sweep.py  –  parse sweep_logs/, classify every run, generate per-run
queue and latency percentile plots, and plot aggregate results.

Usage:
    python3 scripts/analyse_sweep.py --logs sweep_logs [--ks-threshold 0.1]
"""

import argparse
import re
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from pathlib import Path
from scipy.interpolate import griddata
from scipy.stats import ks_2samp, linregress
from matplotlib.lines import Line2D

# ── Constants ─────────────────────────────────────────────────────────────────

DEFAULT_KS_THRESHOLD = 0.10
N_WINDOWS = 10
SETTLING_WINDOW = 3
SLOPE_THRESHOLD = -0.005

# ── Parsers ───────────────────────────────────────────────────────────────────


def parse_latency_log(path: Path) -> np.ndarray:
    """Extract latency_ms values."""
    values = []
    pat = re.compile(r"LATENCY:\s+elapsed=[\d.]+\s+latency_ms=([\d.]+)")
    try:
        with open(path) as f:
            for line in f:
                m = pat.search(line)
                if m:
                    values.append(float(m.group(1)))
    except FileNotFoundError:
        pass
    return np.array(values)


def parse_latency_log_with_time(path: Path):
    """Extract (elapsed, latency_ms) pairs."""
    times, values = [], []
    pat = re.compile(r"LATENCY:\s+elapsed=([\d.]+)\s+latency_ms=([\d.]+)")
    try:
        with open(path) as f:
            for line in f:
                m = pat.search(line)
                if m:
                    times.append(float(m.group(1)))
                    values.append(float(m.group(2)))
    except FileNotFoundError:
        pass
    return np.array(times), np.array(values)


def parse_queue_log(path: Path):
    """Extract (elapsed, queue_size) pairs."""
    times, depths = [], []
    pat = re.compile(r"elapsed=([\d.]+)\s+queue_size=(\d+)")
    try:
        with open(path) as f:
            for line in f:
                m = pat.search(line)
                if m:
                    times.append(float(m.group(1)))
                    depths.append(int(m.group(2)))
    except FileNotFoundError:
        pass
    return np.array(times), np.array(depths)


def load_meta(meta_path: Path) -> dict:
    meta = {}
    with open(meta_path) as f:
        for line in f:
            line = line.strip()
            if "=" in line:
                k, v = line.split("=", 1)
                meta[k.strip()] = v.strip()
    return meta


# ── Per-run plotting ──────────────────────────────────────────────────────────


def plot_queue_vs_time(run_dir: Path):
    """Generate queue depth vs time plot for one run."""

    t, q = parse_queue_log(run_dir / "queue.log")

    if len(t) == 0:
        return

    fig, ax = plt.subplots(figsize=(10, 4))

    ax.plot(t, q, lw=1.5)

    ax.set_title(f"Queue Depth vs Time\n{run_dir.name}")
    ax.set_xlabel("Elapsed time (s)")
    ax.set_ylabel("Queue depth")
    ax.grid(alpha=0.3)

    plt.tight_layout()
    plt.savefig(run_dir / "queue_vs_time.png", dpi=150)
    plt.close()


def compute_latency_percentiles(times, latencies, n_bins=50):
    """
    Compute p50/p95/p99 latency in time windows.
    """

    if len(times) < 10:
        return None

    tmin = times.min()
    tmax = times.max()

    if tmax <= tmin:
        return None

    edges = np.linspace(tmin, tmax, n_bins + 1)

    mids = []
    p50 = []
    p95 = []
    p99 = []

    for i in range(n_bins):
        mask = (times >= edges[i]) & (times < edges[i + 1])
        vals = latencies[mask]

        if len(vals) < 3:
            continue

        mids.append((edges[i] + edges[i + 1]) / 2)
        p50.append(np.percentile(vals, 50))
        p95.append(np.percentile(vals, 95))
        p99.append(np.percentile(vals, 99))

    if not mids:
        return None

    return (
        np.array(mids),
        np.array(p50),
        np.array(p95),
        np.array(p99),
    )


def plot_latency_percentiles_vs_time(run_dir: Path):

    t1, l1 = parse_latency_log_with_time(run_dir / "wlgen_base.log")
    t2, l2 = parse_latency_log_with_time(run_dir / "wlgen_load.log")

    times = np.concatenate([t1, t2])
    lats = np.concatenate([l1, l2])

    if len(times) < 20:
        return

    order = np.argsort(times)
    times = times[order]
    lats = lats[order]

    edges = np.linspace(times.min(), times.max(), 50)

    mids = []
    p50s = []
    p95s = []
    p99s = []

    for lo, hi in zip(edges[:-1], edges[1:]):
        mask = (times >= lo) & (times < hi)

        if mask.sum() < 5:
            continue

        vals = lats[mask]

        mids.append((lo + hi) / 2)
        p50s.append(np.percentile(vals, 50))
        p95s.append(np.percentile(vals, 95))
        p99s.append(np.percentile(vals, 99))

    fig, ax = plt.subplots(figsize=(10, 4))

    ax.plot(mids, p50s, label="p50", linewidth=2)
    ax.plot(mids, p95s, label="p95", linewidth=2)
    ax.plot(mids, p99s, label="p99", linewidth=2)

    ax.set_title(f"Latency Percentiles vs Time\n{run_dir.name}")
    ax.set_xlabel("Elapsed time (s)")
    ax.set_ylabel("Latency (ms)")
    ax.grid(alpha=0.3)
    ax.legend()

    plt.tight_layout()
    plt.savefig(
        run_dir / "latency_percentiles_vs_time.png",
        dpi=150,
    )
    plt.close()


def generate_run_artifacts(run_dir: Path):
    """
    Generate all per-run plots.
    """

    try:
        plot_queue_vs_time(run_dir)
    except Exception as e:
        print(f"warning: queue plot failed for {run_dir.name}: {e}")

    try:
        plot_latency_percentiles_vs_time(run_dir)
    except Exception as e:
        print(f"warning: latency plot failed for {run_dir.name}: {e}")


# ── KS-based classification ───────────────────────────────────────────────────


def classify_run(
    base_log: Path,
    load_log: Path,
    ks_threshold: float,
    n_windows: int = N_WINDOWS,
    settling_window: int = SETTLING_WINDOW,
    slope_threshold: float = SLOPE_THRESHOLD,
):
    """
    Compare load latency distribution against baseline using KS statistic.
    """

    _, base_lat = parse_latency_log_with_time(base_log)
    load_times, load_lat = parse_latency_log_with_time(load_log)

    if len(base_lat) < 5 or len(load_lat) < 5:
        return None

    t_min, t_max = load_times.min(), load_times.max()

    edges = np.linspace(t_min, t_max, n_windows + 1)

    window_mids = [(edges[i] + edges[i + 1]) / 2 for i in range(n_windows)]

    window_ks = []

    for i in range(n_windows):
        mask = (load_times >= edges[i]) & (load_times < edges[i + 1])
        chunk = load_lat[mask]

        if len(chunk) < 2:
            window_ks.append(np.nan)
        else:
            stat, _ = ks_2samp(base_lat, chunk)
            window_ks.append(stat)

    window_ks = np.array(window_ks)

    valid = ~np.isnan(window_ks)

    final_ks = window_ks[valid][-1] if valid.any() else np.nan

    last_ks = window_ks[valid][-settling_window:]

    slope = (
        linregress(np.arange(len(last_ks)), last_ks)[0] if len(last_ks) >= 2 else 0.0
    )

    ov_slope = (
        linregress(np.where(valid)[0], window_ks[valid])[0] if valid.sum() >= 2 else 0.0
    )

    if final_ks < ks_threshold:
        label = "stable"
    elif slope < slope_threshold:
        label = "recovering"
    else:
        label = "metastable"

    return dict(
        window_ks=window_ks.tolist(),
        window_mids=window_mids,
        final_ks=final_ks,
        tail_slope=slope,
        overall_slope=ov_slope,
        label=label,
    )


# ── Ingest all runs ───────────────────────────────────────────────────────────


def load_sweep(logs_dir: Path, ks_threshold: float) -> pd.DataFrame:
    records = []

    for run_dir in sorted(logs_dir.iterdir()):

        if not run_dir.is_dir():
            continue

        meta_path = run_dir / "meta.env"

        if not meta_path.exists():
            continue

        generate_run_artifacts(run_dir)

        meta = load_meta(meta_path)

        result = classify_run(
            run_dir / "wlgen_base.log",
            run_dir / "wlgen_load.log",
            ks_threshold=ks_threshold,
        )

        if result is None:
            print(f"  skipping {run_dir.name} — insufficient data")
            continue

        records.append(
            {
                "run_id": run_dir.name,
                "rho": float(meta.get("RHO", 0)),
                "spike_rps": float(meta.get("SPIKE_RPS", 0)),
                "fault_duration_s": float(meta.get("FAULT_DURATION_S", 0)),
                "retry": int(meta.get("RETRIES", 0)),
                "queue": int(meta.get("QUEUE", 0)),
                "timeout": float(meta.get("TIMEOUT", 0)),
                **result,
            }
        )

    return pd.DataFrame(records)


# ── Plot: vulnerability analysis ──────────────────────────────────────────────


def plot_vulnerability_analysis(
    df,
    ks_threshold=DEFAULT_KS_THRESHOLD,
    x_col="rho",
    y_col="fault_duration_s",
    timeout_col="timeout",
    xlabel="ρ  (baseline rps)",
    ylabel="Fault Duration (s)",
    title="Metastability Vulnerability Analysis",
):

    label_map = {"stable": 0.0, "recovering": 1.0, "metastable": 2.0}

    df = df.copy()
    df["_label_num"] = df["label"].map(label_map)

    timeout_values = (
        sorted(df[timeout_col].dropna().unique())
        if timeout_col in df.columns
        else [None]
    )

    for timeout_val in timeout_values:

        plot_df = (
            df[df[timeout_col] == timeout_val].copy()
            if timeout_val is not None
            else df.copy()
        )

        if plot_df.empty:
            continue

        current_title = (
            f"{title} — timeout={timeout_val:.0f}s"
            if timeout_val is not None
            else title
        )

        rho_vals = plot_df[x_col].values
        fd_vals = plot_df[y_col].values
        lbl_vals = plot_df["_label_num"].values

        def _pad(a, frac=0.05, fallback=0.01):
            d = a.max() - a.min()
            return d * frac if d > 0 else fallback

        grid_rho = np.linspace(
            rho_vals.min() - _pad(rho_vals),
            rho_vals.max() + _pad(rho_vals),
            200,
        )

        grid_fd = np.linspace(
            fd_vals.min() - _pad(fd_vals),
            fd_vals.max() + _pad(fd_vals),
            200,
        )

        GR, GFD = np.meshgrid(grid_rho, grid_fd)

        pts = np.column_stack([rho_vals, fd_vals])

        if len(pts) == 1:
            Z = np.full(GR.shape, lbl_vals[0])
        else:
            try:
                Z = griddata(pts, lbl_vals, (GR, GFD), method="linear")
                Z_nn = griddata(pts, lbl_vals, (GR, GFD), method="nearest")
                Z = np.where(np.isnan(Z), Z_nn, Z)
            except Exception:
                Z = griddata(pts, lbl_vals, (GR, GFD), method="nearest")

        fig, ax = plt.subplots(figsize=(14, 6))

        handles_lines = []

        for level, ls, col, lbl in zip(
            [0.5, 1.5],
            ["--", ":"],
            ["#3A7CA5", "#C0392B"],
            ["stable / vulnerable boundary", "vulnerable / metastable boundary"],
        ):
            if Z.min() < level < Z.max():
                ax.contour(
                    grid_rho,
                    grid_fd,
                    Z,
                    levels=[level],
                    colors=[col],
                    linewidths=2,
                    linestyles=[ls],
                )

            handles_lines.append(Line2D([0], [0], color=col, lw=2, ls=ls, label=lbl))

        color_map = {
            "stable": "#3A7CA5",
            "recovering": "#8B7300",
            "metastable": "#C0392B",
        }

        marker_map = {
            "stable": "o",
            "recovering": "s",
            "metastable": "^",
        }

        for lbl_str, marker in marker_map.items():

            sub = plot_df[plot_df["label"] == lbl_str]

            if sub.empty:
                continue

            ax.scatter(
                sub[x_col],
                sub[y_col],
                color=color_map[lbl_str],
                marker=marker,
                s=90,
                zorder=5,
                edgecolors="white",
                linewidths=0.8,
                label=f"{lbl_str} (n={len(sub)})",
            )

        ax.legend(
            loc="upper center",
            bbox_to_anchor=(0.5, -0.15),
            ncol=3,
            fontsize=8,
        )

        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel)
        ax.set_title(current_title)

        plt.tight_layout()

        fname = (
            f"vuln_timeout{int(timeout_val) if timeout_val is not None else 'all'}.png"
        )

        plt.savefig(fname, dpi=150)
        plt.close()

        print(f"Saved {fname}")


# ── Plot: KS trends ───────────────────────────────────────────────────────────


def plot_ks_trends(df_results, ks_threshold=DEFAULT_KS_THRESHOLD):

    n = len(df_results)

    ncols = min(3, n)
    nrows = int(np.ceil(n / ncols)) if ncols else 1

    fig, axes = plt.subplots(
        nrows,
        ncols,
        figsize=(5 * ncols, 3.5 * nrows),
        squeeze=False,
    )

    axes_flat = axes.flatten()

    color_map = {
        "stable": "#2ecc71",
        "recovering": "#e67e22",
        "metastable": "#e74c3c",
    }

    for ax, (_, row) in zip(axes_flat, df_results.iterrows()):

        ks_vals = np.array(row["window_ks"])
        mids = np.array(row["window_mids"])

        valid = ~np.isnan(ks_vals)

        col = color_map[row["label"]]

        ax.plot(
            mids[valid],
            ks_vals[valid],
            color=col,
            lw=2,
            marker="o",
        )

        ax.axhline(
            ks_threshold,
            color="#c0392b",
            linestyle="--",
            lw=1.2,
        )

        ax.set_title(
            f"{row['run_id']}\n" f"{row['label']} (KS={row['final_ks']:.3f})",
            fontsize=8,
        )

        ax.set_xlabel("Elapsed time (s)")
        ax.set_ylabel("KS")

    for ax in axes_flat[n:]:
        ax.set_visible(False)

    plt.tight_layout()

    plt.savefig("ks_trends.png", dpi=150)
    plt.close()

    print("Saved ks_trends.png")


# ── Main ──────────────────────────────────────────────────────────────────────


def main():

    ap = argparse.ArgumentParser(description="Analyse parameter sweep logs")

    ap.add_argument(
        "--logs",
        default="sweep_logs",
    )

    ap.add_argument(
        "--ks-threshold",
        type=float,
        default=DEFAULT_KS_THRESHOLD,
    )

    args = ap.parse_args()

    logs_dir = Path(args.logs)

    if not logs_dir.is_dir():
        raise SystemExit(f"Logs directory not found: {logs_dir}")

    print(f"Loading runs from {logs_dir} …")

    df = load_sweep(
        logs_dir,
        ks_threshold=args.ks_threshold,
    )

    if df.empty:
        raise SystemExit("No valid runs found.")

    print(
        f"\n{len(df)} runs loaded "
        f"(stable={(df['label']=='stable').sum()} "
        f"recovering={(df['label']=='recovering').sum()} "
        f"metastable={(df['label']=='metastable').sum()})"
    )

    plot_vulnerability_analysis(
        df,
        ks_threshold=args.ks_threshold,
    )

    plot_ks_trends(
        df,
        ks_threshold=args.ks_threshold,
    )


if __name__ == "__main__":
    main()

# #!/usr/bin/env python3
# """
# analyse_sweep.py  –  parse sweep_logs/, classify every run, plot results.

# Usage:
#     python3 scripts/analyse_sweep.py --logs sweep_logs [--ks-threshold 0.1]
# """

# import argparse
# import re
# import numpy as np
# import pandas as pd
# import matplotlib.pyplot as plt
# import matplotlib.patches as mpatches
# from pathlib import Path
# from scipy.interpolate import griddata
# from scipy.stats import ks_2samp, linregress
# from matplotlib.lines import Line2D

# # ── Constants ─────────────────────────────────────────────────────────────────
# DEFAULT_KS_THRESHOLD = 0.10
# N_WINDOWS = 10
# SETTLING_WINDOW = 3
# SLOPE_THRESHOLD = -0.005

# # ── Parsers ───────────────────────────────────────────────────────────────────


# def parse_latency_log(path: Path) -> np.ndarray:
#     """Extract latency_ms values from lines like:
#     LATENCY: elapsed=12.34 latency_ms=5.67
#     """
#     values = []
#     pat = re.compile(r"LATENCY:\s+elapsed=[\d.]+\s+latency_ms=([\d.]+)")
#     try:
#         with open(path) as f:
#             for line in f:
#                 m = pat.search(line)
#                 if m:
#                     values.append(float(m.group(1)))
#     except FileNotFoundError:
#         pass
#     return np.array(values)


# def parse_latency_log_with_time(path: Path):
#     """Extract (elapsed, latency_ms) pairs from lines like:
#     LATENCY: elapsed=12.34 latency_ms=5.67
#     """
#     times, values = [], []
#     pat = re.compile(r"LATENCY:\s+elapsed=([\d.]+)\s+latency_ms=([\d.]+)")
#     try:
#         with open(path) as f:
#             for line in f:
#                 m = pat.search(line)
#                 if m:
#                     times.append(float(m.group(1)))
#                     values.append(float(m.group(2)))
#     except FileNotFoundError:
#         pass
#     return np.array(times), np.array(values)


# def parse_queue_log(path: Path):
#     """Extract (elapsed, queue_size) pairs from lines like:
#     elapsed=12.34 queue_size=7
#     """
#     times, depths = [], []
#     pat = re.compile(r"elapsed=([\d.]+)\s+queue_size=(\d+)")
#     try:
#         with open(path) as f:
#             for line in f:
#                 m = pat.search(line)
#                 if m:
#                     times.append(float(m.group(1)))
#                     depths.append(int(m.group(2)))
#     except FileNotFoundError:
#         pass
#     return np.array(times), np.array(depths)


# def load_meta(meta_path: Path) -> dict:
#     meta = {}
#     with open(meta_path) as f:
#         for line in f:
#             line = line.strip()
#             if "=" in line:
#                 k, v = line.split("=", 1)
#                 meta[k.strip()] = v.strip()
#     return meta


# # ── KS-based classification ───────────────────────────────────────────────────


# def classify_run(
#     base_log: Path,
#     load_log: Path,
#     ks_threshold: float,
#     n_windows: int = N_WINDOWS,
#     settling_window: int = SETTLING_WINDOW,
#     slope_threshold: float = SLOPE_THRESHOLD,
# ) -> dict:
#     """
#     Compare load latency distribution against baseline using KS statistic,
#     sliced into n_windows by elapsed time. Returns classification dict.
#     """
#     _, base_lat = parse_latency_log_with_time(base_log)
#     load_times, load_lat = parse_latency_log_with_time(load_log)

#     if len(base_lat) < 5 or len(load_lat) < 5:
#         return None

#     # Slice load samples into n_windows by elapsed time
#     t_min, t_max = load_times.min(), load_times.max()
#     edges = np.linspace(t_min, t_max, n_windows + 1)
#     window_mids = [(edges[i] + edges[i + 1]) / 2 for i in range(n_windows)]
#     window_ks = []

#     for i in range(n_windows):
#         mask = (load_times >= edges[i]) & (load_times < edges[i + 1])
#         chunk = load_lat[mask]
#         if len(chunk) < 2:
#             window_ks.append(np.nan)
#         else:
#             stat, _ = ks_2samp(base_lat, chunk)
#             window_ks.append(stat)

#     window_ks = np.array(window_ks)
#     valid = ~np.isnan(window_ks)
#     final_ks = window_ks[valid][-1] if valid.any() else np.nan

#     # Tail slope over last settling_window valid points
#     last_ks = window_ks[valid][-settling_window:]
#     slope = (
#         linregress(np.arange(len(last_ks)), last_ks)[0] if len(last_ks) >= 2 else 0.0
#     )

#     # Overall slope
#     ov_slope = (
#         linregress(np.where(valid)[0], window_ks[valid])[0] if valid.sum() >= 2 else 0.0
#     )

#     if final_ks < ks_threshold:
#         label = "stable"
#     elif slope < slope_threshold:
#         label = "recovering"
#     else:
#         label = "metastable"

#     return dict(
#         window_ks=window_ks.tolist(),
#         window_mids=window_mids,
#         final_ks=final_ks,
#         tail_slope=slope,
#         overall_slope=ov_slope,
#         label=label,
#     )


# # ── Ingest all runs ───────────────────────────────────────────────────────────


# def load_sweep(logs_dir: Path, ks_threshold: float) -> pd.DataFrame:
#     records = []
#     for run_dir in sorted(logs_dir.iterdir()):
#         if not run_dir.is_dir():
#             continue
#         meta_path = run_dir / "meta.env"
#         if not meta_path.exists():
#             continue

#         meta = load_meta(meta_path)
#         result = classify_run(
#             run_dir / "wlgen_base.log",
#             run_dir / "wlgen_load.log",
#             ks_threshold=ks_threshold,
#         )
#         if result is None:
#             print(f"  skipping {run_dir.name} — insufficient data")
#             continue

#         records.append(
#             {
#                 "run_id": run_dir.name,
#                 "rho": float(meta.get("RHO", 0)),
#                 "spike_rps": float(meta.get("SPIKE_RPS", 0)),
#                 "fault_duration_s": float(meta.get("FAULT_DURATION_S", 0)),
#                 "retry": int(meta.get("RETRIES", 0)),
#                 "queue": int(meta.get("QUEUE", 0)),
#                 "timeout": float(meta.get("TIMEOUT", 0)),
#                 **result,
#             }
#         )

#     return pd.DataFrame(records)


# # ── Plot: vulnerability analysis ──────────────────────────────────────────────


# def plot_vulnerability_analysis(
#     df,
#     ks_threshold=DEFAULT_KS_THRESHOLD,
#     x_col="rho",
#     y_col="fault_duration_s",
#     timeout_col="timeout",
#     xlabel="ρ  (baseline rps)",
#     ylabel="Fault Duration (s)",
#     title="Metastability Vulnerability Analysis",
# ):

#     label_map = {"stable": 0.0, "recovering": 1.0, "metastable": 2.0}
#     df = df.copy()
#     df["_label_num"] = df["label"].map(label_map)

#     timeout_values = (
#         sorted(df[timeout_col].dropna().unique())
#         if timeout_col in df.columns
#         else [None]
#     )

#     for timeout_val in timeout_values:
#         plot_df = (
#             df[df[timeout_col] == timeout_val].copy()
#             if timeout_val is not None
#             else df.copy()
#         )
#         if plot_df.empty:
#             continue
#         current_title = (
#             f"{title} — timeout={timeout_val:.0f}s"
#             if timeout_val is not None
#             else title
#         )

#         rho_vals = plot_df[x_col].values
#         fd_vals = plot_df[y_col].values
#         lbl_vals = plot_df["_label_num"].values

#         def _pad(a, frac=0.05, fallback=0.01):
#             d = a.max() - a.min()
#             return d * frac if d > 0 else fallback

#         grid_rho = np.linspace(
#             rho_vals.min() - _pad(rho_vals), rho_vals.max() + _pad(rho_vals), 200
#         )
#         grid_fd = np.linspace(
#             fd_vals.min() - _pad(fd_vals), fd_vals.max() + _pad(fd_vals), 200
#         )
#         GR, GFD = np.meshgrid(grid_rho, grid_fd)
#         pts = np.column_stack([rho_vals, fd_vals])

#         if len(pts) == 1:
#             Z = np.full(GR.shape, lbl_vals[0])
#         else:
#             try:
#                 Z = griddata(pts, lbl_vals, (GR, GFD), method="linear")
#                 Z_nn = griddata(pts, lbl_vals, (GR, GFD), method="nearest")
#                 Z = np.where(np.isnan(Z), Z_nn, Z)
#             except Exception:
#                 Z = griddata(pts, lbl_vals, (GR, GFD), method="nearest")

#         def hex2rgb(h):
#             h = h.lstrip("#")
#             return tuple(int(h[i : i + 2], 16) / 255 for i in (0, 2, 4))

#         img = np.ones((*GR.shape, 3))
#         for mask, col in [
#             (Z < 0.5, "#B8D9E8"),
#             ((Z >= 0.5) & (Z < 1.5), "#FFF4B2"),
#             (Z >= 1.5, "#F4BFBF"),
#         ]:
#             img[mask] = hex2rgb(col)

#         fig, ax = plt.subplots(figsize=(14, 6))
#         # ax.imshow(
#         #     img,
#         #     extent=[grid_rho[0], grid_rho[-1], grid_fd[0], grid_fd[-1]],
#         #     origin="lower",
#         #     aspect="auto",
#         #     interpolation="bilinear",
#         # )

#         handles_lines = []
#         for level, ls, col, lbl in zip(
#             [0.5, 1.5],
#             ["--", ":"],
#             ["#3A7CA5", "#C0392B"],
#             ["stable / vulnerable boundary", "vulnerable / metastable boundary"],
#         ):
#             if Z.min() < level < Z.max():
#                 ax.contour(
#                     grid_rho,
#                     grid_fd,
#                     Z,
#                     levels=[level],
#                     colors=[col],
#                     linewidths=2,
#                     linestyles=[ls],
#                 )
#             handles_lines.append(Line2D([0], [0], color=col, lw=2, ls=ls, label=lbl))

#         color_map = {
#             "stable": "#3A7CA5",
#             "recovering": "#8B7300",
#             "metastable": "#C0392B",
#         }
#         marker_map = {"stable": "o", "recovering": "s", "metastable": "^"}
#         for lbl_str, marker in marker_map.items():
#             sub = plot_df[plot_df["label"] == lbl_str]
#             if sub.empty:
#                 continue
#             ax.scatter(
#                 sub[x_col],
#                 sub[y_col],
#                 color=color_map[lbl_str],
#                 marker=marker,
#                 s=90,
#                 zorder=5,
#                 edgecolors="white",
#                 linewidths=0.8,
#                 label=f"{lbl_str} (n={len(sub)})",
#             )
#             for _, row in sub.iterrows():
#                 ann = (
#                     f"ks={row['final_ks']:.2f}"
#                     f"  r={int(row['retry'])}"
#                     f"  q={int(row['queue'])}"
#                 )
#                 ax.annotate(
#                     ann,
#                     (row[x_col], row[y_col]),
#                     textcoords="offset points",
#                     xytext=(5, 4),
#                     fontsize=6.5,
#                     color=color_map[lbl_str],
#                 )

#         patch_handles = [
#             mpatches.Patch(color="#B8D9E8", label="Stable region"),
#             mpatches.Patch(color="#FFF4B2", label="Vulnerable / recovering"),
#             mpatches.Patch(color="#F4BFBF", label="Metastable failure region"),
#         ]
#         all_handles = patch_handles + handles_lines + ax.get_legend_handles_labels()[0]
#         ax.legend(
#             handles=all_handles,
#             loc="upper center",
#             bbox_to_anchor=(0.5, -0.15),
#             ncol=3,
#             fontsize=8,
#             framealpha=0.9,
#         )
#         ax.set_xlabel(xlabel, fontsize=11)
#         ax.set_ylabel(ylabel, fontsize=11)
#         ax.set_title(current_title, fontsize=13, pad=12)
#         ax.set_xlim(grid_rho[0], grid_rho[-1])
#         ax.set_ylim(grid_fd[0], grid_fd[-1])
#         plt.subplots_adjust(bottom=0.25)
#         plt.tight_layout(rect=[0, 0, 1, 0.95])

#         fname = (
#             f"vuln_timeout{int(timeout_val) if timeout_val is not None else 'all'}.png"
#         )
#         plt.savefig(fname, dpi=150, bbox_inches="tight")
#         print(f"Saved {fname}")


# # ── Plot: KS trends ───────────────────────────────────────────────────────────


# def plot_ks_trends(df_results, ks_threshold=DEFAULT_KS_THRESHOLD):
#     n = len(df_results)
#     ncols = min(3, n)
#     nrows = int(np.ceil(n / ncols)) if ncols else 1
#     fig, axes = plt.subplots(
#         nrows, ncols, figsize=(5 * ncols, 3.5 * nrows), squeeze=False
#     )
#     axes_flat = axes.flatten()

#     color_map = {"stable": "#2ecc71", "recovering": "#e67e22", "metastable": "#e74c3c"}
#     label_map = {
#         "stable": "Stable ✓",
#         "recovering": "Recovering ~",
#         "metastable": "Metastable ✗",
#     }

#     for ax, (_, row) in zip(axes_flat, df_results.iterrows()):
#         ks_vals = np.array(row["window_ks"])
#         mids = np.array(row["window_mids"])
#         valid = ~np.isnan(ks_vals)
#         col = color_map[row["label"]]

#         ax.plot(
#             mids[valid],
#             ks_vals[valid],
#             color=col,
#             lw=2,
#             marker="o",
#             markersize=5,
#             zorder=3,
#         )
#         ax.fill_between(mids[valid], 0, ks_vals[valid], color=col, alpha=0.12)
#         ax.axhline(
#             ks_threshold,
#             color="#c0392b",
#             lw=1.2,
#             linestyle="--",
#             label=f"threshold={ks_threshold}",
#         )

#         last_ks = ks_vals[valid][-SETTLING_WINDOW:]
#         last_mid = mids[valid][-SETTLING_WINDOW:]
#         if len(last_ks) >= 2:
#             slope, intercept, *_ = linregress(np.arange(len(last_ks)), last_ks)
#             ax.plot(
#                 last_mid,
#                 intercept + slope * np.arange(len(last_ks)),
#                 color="#2c3e50",
#                 lw=1.5,
#                 linestyle=":",
#                 label=f"slope={slope:+.4f}",
#             )

#         ax.set_ylim(
#             0, max(ks_vals[valid].max() * 1.2 if valid.any() else 1, ks_threshold * 1.5)
#         )
#         ax.set_xlabel("Elapsed time (s)", fontsize=8)
#         ax.set_ylabel("KS statistic", fontsize=8)
#         ax.tick_params(labelsize=7)

#         exp_name = (
#             f"rho={row['rho']}  fd={row['fault_duration_s']}s"
#             f"  t={row['timeout']}s  r={int(row['retry'])}  q={int(row['queue'])}"
#         )
#         ax.set_title(
#             f"{exp_name}\n{label_map[row['label']]}"
#             f"  (final KS={row['final_ks']:.3f})",
#             fontsize=8,
#             color=col,
#             fontweight="bold",
#         )
#         ax.legend(fontsize=6, loc="upper right")

#     for ax in axes_flat[n:]:
#         ax.set_visible(False)

#     stable_n = (df_results["label"] == "stable").sum()
#     recovering_n = (df_results["label"] == "recovering").sum()
#     meta_n = (df_results["label"] == "metastable").sum()
#     fig.suptitle(
#         f"KS trend classification  (threshold={ks_threshold},  "
#         f"stable={stable_n}  recovering={recovering_n}  metastable={meta_n})",
#         fontsize=11,
#         y=1.01,
#     )
#     plt.tight_layout()
#     plt.savefig("ks_trends.png", dpi=150, bbox_inches="tight")
#     print("Saved ks_trends.png")

#     print("\n── Summary ──────────────────────────────────────────────────────────")
#     print(
#         df_results[
#             [
#                 "rho",
#                 "fault_duration_s",
#                 "retry",
#                 "queue",
#                 "timeout",
#                 "final_ks",
#                 "tail_slope",
#                 "overall_slope",
#                 "label",
#             ]
#         ]
#         .sort_values(["label", "rho", "fault_duration_s"])
#         .to_string(index=False)
#     )


# # ── Main ──────────────────────────────────────────────────────────────────────


# def main():
#     ap = argparse.ArgumentParser(description="Analyse parameter sweep logs")
#     ap.add_argument(
#         "--logs",
#         default="sweep_logs",
#         help="Directory produced by sweep.sh (default: sweep_logs)",
#     )
#     ap.add_argument(
#         "--ks-threshold",
#         type=float,
#         default=DEFAULT_KS_THRESHOLD,
#         help=f"KS statistic threshold for stable classification "
#         f"(default: {DEFAULT_KS_THRESHOLD})",
#     )
#     args = ap.parse_args()

#     logs_dir = Path(args.logs)
#     if not logs_dir.is_dir():
#         raise SystemExit(f"Logs directory not found: {logs_dir}")

#     print(f"Loading runs from {logs_dir} …")

#     # Debug: show first run's log samples so parser issues are obvious
#     for run_dir in sorted(logs_dir.iterdir()):
#         if not run_dir.is_dir():
#             continue
#         print(f"\nSample lines from first run: {run_dir.name}")
#         for fname in ("wlgen_base.log", "wlgen_load.log", "queue.log", "meta.env"):
#             fpath = run_dir / fname
#             if not fpath.exists():
#                 print(f"  {fname}: MISSING")
#                 continue
#             lines = fpath.read_text().splitlines()
#             print(f"  {fname} ({len(lines)} lines):")
#             for l in lines[:2]:
#                 print(f"    {l}")
#         break

#     df = load_sweep(logs_dir, ks_threshold=args.ks_threshold)

#     if df.empty:
#         raise SystemExit(
#             "\nNo valid runs found — check the sample lines above.\n"
#             "Update parse_latency_log_with_time() / parse_queue_log() "
#             "regexes to match your actual log format."
#         )

#     print(
#         f"\n{len(df)} runs loaded  "
#         f"(stable={(df['label']=='stable').sum()}  "
#         f"recovering={(df['label']=='recovering').sum()}  "
#         f"metastable={(df['label']=='metastable').sum()})"
#     )

#     plot_vulnerability_analysis(df, ks_threshold=args.ks_threshold)
#     plot_ks_trends(df, ks_threshold=args.ks_threshold)


# if __name__ == "__main__":
#     main()
