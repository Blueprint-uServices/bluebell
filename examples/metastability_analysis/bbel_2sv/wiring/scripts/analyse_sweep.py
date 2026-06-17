#!/usr/bin/env python3
"""
analyse_sweep.py  –  parse sweep_logs/, classify every run, generate per-run
queue and latency percentile plots, and plot aggregate results.

Usage:
    python3 scripts/analyse_sweep.py --logs sweep_logs [--ks-threshold 0.1]

Queue logs are discovered by globbing for queue*.log inside each run directory.
Each file is treated as an independent server: KS statistics and classification
are computed separately, and a distinct set of plots is produced for every
(run, server) pair.

Classification logic (based on the last 3 time windows of the load period):
    • Overloaded : any window has failure rate > 10 % AND KS < threshold.
    • Stable     : failure rate 0 % AND all KS < threshold,
                   OR failure rate decreasing AND all KS ≤ threshold.
    • Recovering : failure rate decreasing AND all KS > threshold.
    • Metastable : failure rate not decreasing AND all KS > threshold.
    Otherwise the run is considered stable.
"""

import argparse
import re
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from pathlib import Path
from scipy.interpolate import griddata
from scipy.stats import ks_2samp, linregress
from matplotlib.lines import Line2D
from datetime import datetime
from concurrent.futures import ProcessPoolExecutor, as_completed
from numpy.lib.stride_tricks import sliding_window_view

# ── Constants ─────────────────────────────────────────────────────────────────
DEFAULT_KS_THRESHOLD = 0.10
N_WINDOWS = 20
SETTLING_WINDOW = 3  # number of recent windows to examine
FAILURE_THRESHOLD = 0.10  # per‑window failure rate for overloaded
FAILURE_SLOPE_DOWN = -0.001  # slope considered "decreasing"


# ── Parsers ───────────────────────────────────────────────────────────────────
def parse_latency_log(path: Path) -> np.ndarray:
    """Extract latency_ms values for successful requests only."""
    values = []
    pat = re.compile(
        r"LATENCY:\s+elapsed=[\d.]+\s+latency_ms=(\d+)\s+success=(true|false)"
    )
    try:
        with open(path) as f:
            for line in f:
                m = pat.search(line)
                if m and m.group(2) == "true":
                    values.append(float(m.group(1)))
    except FileNotFoundError:
        pass
    return np.array(values)


def parse_latency_log_with_time(path: Path):
    """Return arrays of (time_since_process_start, latency_ms, success) from a wlgen log."""
    times_ok, lat_ok = [], []
    times_fail, lat_fail = [], []
    pat = re.compile(
        r"LATENCY:\s+elapsed=([\d.]+)\s+latency_ms=(\d+)\s+success=(true|false)"
    )
    try:
        with open(path) as f:
            for line in f:
                m = pat.search(line)
                if not m:
                    continue
                elapsed_str, lat_str, ok = m.groups()
                t = float(elapsed_str)
                l = float(lat_str)
                if ok == "true":
                    times_ok.append(t)
                    lat_ok.append(l)
                else:
                    times_fail.append(t)
                    lat_fail.append(l)
    except FileNotFoundError:
        pass
    return (
        np.array(times_ok),
        np.array(lat_ok),
        np.array(times_fail),
        np.array(lat_fail),
    )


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


def discover_queue_logs(run_dir: Path) -> list[Path]:
    """
    Return all queue log files in *run_dir*, sorted by name.

    Naming conventions supported (in priority order):
      queue_0.log, queue_1.log, …   (indexed)
      queue.log                     (legacy single-queue)
    Any file whose name matches queue*.log is included.
    """
    candidates = sorted(run_dir.glob("queue*.log"))
    return candidates if candidates else []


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
def plot_queue_vs_time(
    run_dir: Path,
    times: np.ndarray,
    sizes: np.ndarray,
    server_tag: str = "",
):
    """Save a queue-size-over-time plot.

    *server_tag* is appended to the filename and title so that plots from
    different queue files in the same run directory do not overwrite each
    other.  An empty string reproduces the legacy single-queue behaviour.
    """
    if len(times) == 0:
        return
    suffix = f"_{server_tag}" if server_tag else ""
    plt.figure(figsize=(10, 6))
    plt.plot(times, sizes)
    plt.xlabel("Elapsed Time (s)")
    plt.ylabel("Queue Size")
    title = "Queue Size vs Time"
    if server_tag:
        title += f"  [{server_tag}]"
    plt.title(title)
    plt.grid(True)
    plt.savefig(run_dir / f"queue_vs_time{suffix}.png", bbox_inches="tight", dpi=150)
    plt.close()


def plot_latency_percentiles_vs_time(
    run_dir: Path,
    lat_data: list,
    load_offset_s: float = 0.0,
    server_tag: str = "",
):
    """Rolling latency-percentile + failure-rate plot.

    *server_tag* disambiguates output files when multiple queue logs are
    present.  Latency data are the same for every server in a run (they come
    from the shared wlgen logs), so the tag is used only for the filename and
    title.
    """
    if not lat_data:
        return

    lat_data.sort(key=lambda x: x[0])

    times = np.array([t for t, _, _ in lat_data])
    latencies = np.array([l for _, l, _ in lat_data])
    success = np.array([s for _, _, s in lat_data])

    fail_times = times[~success]
    fail_lats = latencies[~success]

    WINDOW = min(100, len(latencies))
    if WINDOW < 10:
        return

    windows = sliding_window_view(latencies, WINDOW)
    p50 = np.percentile(windows, 50, axis=1)
    p95 = np.percentile(windows, 95, axis=1)
    p99 = np.percentile(windows, 99, axis=1)
    plot_times = times[WINDOW - 1 :]

    fig, (ax_lat, ax_fail) = plt.subplots(
        2,
        1,
        figsize=(12, 8),
        sharex=True,
        gridspec_kw={"height_ratios": [3, 1]},
    )

    ax_lat.plot(plot_times, p50, label="p50")
    ax_lat.plot(plot_times, p95, label="p95")
    ax_lat.plot(plot_times, p99, label="p99")
    if len(fail_times):
        ax_lat.scatter(
            fail_times,
            fail_lats,
            color="red",
            s=15,
            alpha=0.5,
            zorder=5,
            label="failed",
        )
    ax_lat.set_ylabel("Latency (ms)")
    title = f"Rolling Latency Percentiles (window={WINDOW})"
    if server_tag:
        title += f"  [{server_tag}]"
    ax_lat.set_title(title)
    ax_lat.grid(True)
    ax_lat.legend(loc="upper left")
    if len(fail_times):
        n_bins = min(50, max(10, len(times) // 20))
        bins = np.linspace(times[0], times[-1], n_bins + 1)
        fail_counts, _ = np.histogram(fail_times, bins=bins)
        total_counts, _ = np.histogram(times, bins=bins)
        with np.errstate(divide="ignore", invalid="ignore"):
            fail_rate = np.where(total_counts > 0, fail_counts / total_counts, 0.0)
        bin_centers = (bins[:-1] + bins[1:]) / 2
        ax_fail.bar(
            bin_centers,
            fail_rate * 100,
            width=(bins[1] - bins[0]) * 0.9,
            color="red",
            alpha=0.6,
        )
    ax_fail.set_ylabel("Fail %")
    ax_fail.set_xlabel("Elapsed Time (s)")
    ax_fail.grid(True, axis="y")
    ax_fail.set_ylim(0, 100)

    plt.tight_layout()
    suffix = f"_{server_tag}" if server_tag else ""
    plt.savefig(
        run_dir / f"latency_percentiles_vs_time{suffix}.png",
        dpi=150,
        bbox_inches="tight",
    )
    plt.close()


def generate_run_artifacts(
    run_dir: Path,
    queue_times: np.ndarray,
    queue_depths: np.ndarray,
    lat_data: list,
    load_offset_s: float = 0.0,
    server_tag: str = "",
):
    plot_queue_vs_time(run_dir, queue_times, queue_depths, server_tag=server_tag)
    plot_latency_percentiles_vs_time(
        run_dir, lat_data, load_offset_s=load_offset_s, server_tag=server_tag
    )


def classify_run(
    queue_times: np.ndarray,
    queue_depths: np.ndarray,
    ks_threshold: float,
    lat_data: list,
    load_offset_s: float = 0.0,
    n_windows: int = N_WINDOWS,
):
    """
    Compute KS statistic and failure rate per window, then assign a label
    based on the **last 3 windows** using the new simplified rules:

        overloaded  – any failure rate > 0 in the last 3 windows
        stable      – failure rate == 0 everywhere AND at least one KS < threshold
        recovering  – failure rate == 0, all KS >= threshold, and KS has a
                      consistent downward slope (linear slope < 0)
        metastable  – failure rate == 0, all KS >= threshold, and KS slope not
                      consistently downward (slope >= 0)

    KS statistics are derived exclusively from *this* queue's data; the
    function must be called once per server / queue file.
    """
    
    # ── Queue KS per window ──────────────────────────────────────────────────
    if len(queue_times) == 0:
        return None

    pre_mask = queue_times < load_offset_s
    pre_depths = queue_depths[pre_mask]
    if len(pre_depths) < 4:
        base_queue = pre_depths
    else:
        half = len(pre_depths) // 2
        base_queue = pre_depths[half:]

    if len(base_queue) < 2:
        return None

    post_mask = queue_times >= load_offset_s
    post_times = queue_times[post_mask]
    post_depths = queue_depths[post_mask]

    if len(post_depths) < 5:
        return None

    t_min, t_max = post_times.min(), post_times.max()
    edges = np.linspace(t_min, t_max, n_windows + 1)
    window_mids = [(edges[i] + edges[i + 1]) / 2 for i in range(n_windows)]

    window_ks = []
    for i in range(n_windows):
        lo, hi = edges[i], edges[i + 1]
        mask = (post_times >= lo) & (post_times < hi)
        chunk = post_depths[mask]
        if len(chunk) < 2:
            window_ks.append(np.nan)
        else:
            stat, _ = ks_2samp(base_queue, chunk)
            window_ks.append(stat)

    window_ks = np.array(window_ks)

    # ── Failure rate per window ───────────────────────────────────────────────
    post_lat_times = np.array(
        [item[0] for item in lat_data if item[0] >= load_offset_s]
    )
    post_lat_success = np.array(
        [item[2] for item in lat_data if item[0] >= load_offset_s]
    )

    failure_rates = []
    for i in range(n_windows):
        lo, hi = edges[i], edges[i + 1]
        mask = (post_lat_times >= lo) & (post_lat_times < hi)
        total = mask.sum()
        if total == 0:
            fr = 0.0
        else:
            fr = np.sum(~post_lat_success[mask]) / total
        failure_rates.append(fr)
    failure_rates = np.array(failure_rates)

    # ── Classification on the last 3 windows ─────────────────────────────────
    n = len(window_ks)
    lookback = min(3, n)
    ks_tail = window_ks[-lookback:]
    fr_tail = failure_rates[-lookback:]

    # 1) Overloaded if any recent window has failure rate > 0
    if np.any(fr_tail > 0.0):
        label = "overloaded"

    # 2) No failures – decide based on KS
    else:
        any_below = np.any(ks_tail < ks_threshold)

        if any_below:
            label = "stable"
        else:
            if lookback >= 2:
                slope, _, _, _, _ = linregress(np.arange(lookback), ks_tail)
            else:
                slope = 0.0

            if slope < 0.0:
                label = "recovering"
            else:
                label = "metastable"

    # Informational fields
    valid = ~np.isnan(window_ks)
    final_ks = window_ks[valid][-1] if valid.any() else np.nan
    last_ks_for_slope = window_ks[valid][-SETTLING_WINDOW:]
    tail_slope_ks = (
        linregress(np.arange(len(last_ks_for_slope)), last_ks_for_slope)[0]
        if len(last_ks_for_slope) >= 2
        else 0.0
    )
    overall_slope_ks = (
        linregress(np.where(valid)[0], window_ks[valid])[0] if valid.sum() >= 2 else 0.0
    )

    return dict(
        window_ks=window_ks.tolist(),
        window_mids=window_mids,
        failure_rates=failure_rates.tolist(),
        final_ks=final_ks,
        tail_slope=tail_slope_ks,
        overall_slope=overall_slope_ks,
        label=label,
    )


# ── Per-run worker (runs in a subprocess) ────────────────────────────────────
def _process_run(run_dir: Path, ks_threshold: float) -> list[dict] | None:
    """
    Process a single run directory.

    Returns a *list* of records – one per discovered queue log file – so that
    each server is treated completely independently.  Returns None (and prints
    a skip message) when the run cannot be processed at all.
    """
    meta_path = run_dir / "meta.env"
    if not meta_path.exists():
        return None

    meta = load_meta(meta_path)
    load_offset_s = float(meta.get("LOAD_OFFSET_MS", 0)) / 1000.0

    # ── Latency data (shared across all servers in this run) ─────────────────
    t_ok, lat_ok, t_fail, lat_fail = parse_latency_log_with_time(
        run_dir / "wlgen_base.log"
    )
    lat_data = [(t, l, True) for t, l in zip(t_ok, lat_ok)] + [
        (t, l, False) for t, l in zip(t_fail, lat_fail)
    ]

    t_ok, lat_ok, t_fail, lat_fail = parse_latency_log_with_time(
        run_dir / "wlgen_load.log"
    )
    lat_data += [(t + load_offset_s, l, True) for t, l in zip(t_ok, lat_ok)] + [
        (t + load_offset_s, l, False) for t, l in zip(t_fail, lat_fail)
    ]

    total_req = len(lat_data)
    failed_req = sum(1 for _, _, s in lat_data if not s)
    overall_fr = failed_req / total_req if total_req else 0.0

    # ── Discover queue log files ──────────────────────────────────────────────
    queue_logs = discover_queue_logs(run_dir)
    if not queue_logs:
        print(f"  skipping {run_dir.name} — no queue*.log files found")
        return None

    records = []
    any_valid = False
    print(queue_logs)
    for queue_path in queue_logs:
        # Derive a short tag from the filename, e.g. "queue_0" from "queue_0.log"
        server_tag = queue_path.stem  # e.g. "queue", "queue_0", "queue_1"
        queue_times, queue_depths = parse_queue_log(queue_path)
        # Classify independently for this server's queue
        result = classify_run(
            queue_times,
            queue_depths,
            ks_threshold=ks_threshold,
            lat_data=lat_data,
            load_offset_s=load_offset_s,
        )
     
        if result is None:
            print(f"  skipping {run_dir.name}/{queue_path.name} — insufficient data")
            continue

        any_valid = True

        # Per-server plots (queue plot is server-specific; latency plot is
        # duplicated per server so every output directory is self-contained)
        generate_run_artifacts(
            run_dir,
            queue_times=queue_times,
            queue_depths=queue_depths,
            lat_data=lat_data,
            load_offset_s=load_offset_s,
            server_tag=server_tag,
        )

        records.append(
            {
                "run_id": run_dir.name,
                "server": server_tag,
                "rho": float(meta.get("RHO", 0)),
                "spike_rps": float(meta.get("SPIKE_RPS", 0)),
                "fault_duration_s": float(meta.get("FAULT_DURATION_S", 0)),
                "retry": int(meta.get("RETRIES", 0)),
                "queue": int(meta.get("QUEUE", 0)),
                "timeout": float(meta.get("TIMEOUT", 0)),
                "load_offset_s": load_offset_s,
                "overall_failure_rate": overall_fr,
                **result,
            }
        )

    return records if any_valid else None


# ── Ingest all runs ───────────────────────────────────────────────────────────
def load_sweep(logs_dir: Path, ks_threshold: float) -> pd.DataFrame:
    run_dirs = [p for p in sorted(logs_dir.iterdir()) if p.is_dir()]
    records = []

    with ProcessPoolExecutor() as executor:
        futures = {
            executor.submit(_process_run, run_dir, ks_threshold): run_dir
            for run_dir in run_dirs
        }
        for future in as_completed(futures):
            run_dir = futures[future]
            try:
                result = future.result()
            except Exception as exc:
                print(f"  error in {run_dir.name}: {exc}")
                continue
            if result is None:
                # skip message already printed inside _process_run
                pass
            else:
                records.extend(result)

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
    """
    Generate one vulnerability plot per (timeout value, server) combination
    so that results from different servers are never mixed.
    """
    label_map = {"stable": 0.0, "recovering": 1.0, "metastable": 2.0, "overloaded": 3.0}
    color_map = {
        "stable": "#3A7CA5",
        "recovering": "#8B7300",
        "metastable": "#C0392B",
        "overloaded": "#6C3483",
    }
    marker_map = {
        "stable": "o",
        "recovering": "s",
        "metastable": "^",
        "overloaded": "D",
    }
    contour_levels = [0.5, 1.5, 2.5]
    contour_labels = [
        "stable / vulnerable",
        "vulnerable / metastable",
        "metastable / overloaded",
    ]

    df = df.copy()
    df["_label_num"] = df["label"].map(label_map)

    timeout_values = (
        sorted(df[timeout_col].dropna().unique())
        if timeout_col in df.columns
        else [None]
    )
    server_values = sorted(df["server"].unique()) if "server" in df.columns else [None]

    for server_val in server_values:
        for timeout_val in timeout_values:
            # Filter to this (server, timeout) slice
            mask = pd.Series([True] * len(df), index=df.index)
            if server_val is not None:
                mask &= df["server"] == server_val
            if timeout_val is not None:
                mask &= df[timeout_col] == timeout_val
            plot_df = df[mask].copy()
            if plot_df.empty:
                continue

            server_label = f" [{server_val}]" if server_val else ""
            current_title = title + server_label
            if timeout_val is not None:
                current_title += f" — timeout={timeout_val:.0f}s"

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
            for lvl, lbl in zip(contour_levels, contour_labels):
                if Z.min() < lvl < Z.max():
                    ax.contour(
                        grid_rho,
                        grid_fd,
                        Z,
                        levels=[lvl],
                        colors="black",
                        linewidths=2,
                        linestyles="--",
                    )
                    handles_lines.append(
                        Line2D([0], [0], color="black", lw=2, ls="--", label=lbl)
                    )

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
                ncol=4,
                fontsize=8,
            )
            ax.set_xlabel(xlabel)
            ax.set_ylabel(ylabel)
            ax.set_title(current_title)
            plt.tight_layout()

            # Encode both server and timeout into the filename
            server_slug = f"_{server_val}" if server_val else ""
            timeout_slug = (
                f"_timeout{int(timeout_val)}" if timeout_val is not None else ""
            )
            fname = f"vuln{server_slug}{timeout_slug}.png"
            plt.savefig(fname, dpi=150)
            plt.close()
            print(f"Saved {fname}")


# ── Plot: KS trends ───────────────────────────────────────────────────────────
def plot_ks_trends(df_results, ks_threshold=DEFAULT_KS_THRESHOLD):
    """
    Produce one KS-trend grid per server so that curves from different servers
    are never overlaid or mixed.
    """
    color_map = {
        "stable": "#2ecc71",
        "recovering": "#e67e22",
        "metastable": "#e74c3c",
        "overloaded": "#6C3483",
    }

    server_values = (
        sorted(df_results["server"].unique())
        if "server" in df_results.columns
        else [None]
    )

    for server_val in server_values:
        if server_val is not None:
            srv_df = df_results[df_results["server"] == server_val].reset_index(
                drop=True
            )
        else:
            srv_df = df_results.reset_index(drop=True)

        n = len(srv_df)
        if n == 0:
            continue

        ncols = min(3, n)
        nrows = int(np.ceil(n / ncols)) if ncols else 1

        fig, axes = plt.subplots(
            nrows,
            ncols,
            figsize=(5 * ncols, 3.5 * nrows),
            squeeze=False,
        )
        axes_flat = axes.flatten()

        for ax, (_, row) in zip(axes_flat, srv_df.iterrows()):
            ks_vals = np.array(row["window_ks"])
            mids = np.array(row["window_mids"])

            if row["label"] == "overloaded" or len(ks_vals) == 0:
                ax.text(
                    0.5,
                    0.5,
                    "OVERLOADED\n(no KS data)",
                    transform=ax.transAxes,
                    ha="center",
                    va="center",
                    fontsize=10,
                    color=color_map["overloaded"],
                )
                ax.set_title(f"{row['run_id']}\noverloaded")
                ax.set_xlabel("Elapsed time (s)")
                ax.set_ylabel("KS")
                continue

            valid = ~np.isnan(ks_vals)
            col = color_map[row["label"]]
            ax.plot(
                mids[valid],
                ks_vals[valid],
                color=col,
                lw=2,
                marker="o",
            )
            ax.axhline(ks_threshold, color="#c0392b", linestyle="--", lw=1.2)
            ax.set_title(
                f"{row['run_id']}\n{row['label']} (KS={row['final_ks']:.3f})",
                fontsize=8,
            )
            ax.set_xlabel("Elapsed time (s)")
            ax.set_ylabel("KS")

        for ax in axes_flat[n:]:
            ax.set_visible(False)

        server_label = f" [{server_val}]" if server_val else ""
        fig.suptitle(f"KS Trends{server_label}", fontsize=11, y=1.01)
        plt.tight_layout()

        server_slug = f"_{server_val}" if server_val else ""
        fname = f"ks_trends{server_slug}.png"
        plt.savefig(fname, dpi=150, bbox_inches="tight")
        plt.close()
        print(f"Saved {fname}")


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser(description="Analyse parameter sweep logs")
    ap.add_argument("--logs", default="sweep_logs")
    ap.add_argument("--ks-threshold", type=float, default=DEFAULT_KS_THRESHOLD)
    args = ap.parse_args()

    logs_dir = Path(args.logs)
    if not logs_dir.is_dir():
        raise SystemExit(f"Logs directory not found: {logs_dir}")

    print(f"Loading runs from {logs_dir} …")
    df = load_sweep(logs_dir, ks_threshold=args.ks_threshold)

    if df.empty:
        raise SystemExit("No valid runs found.")

    # Summary broken down by server
    for server_val, grp in df.groupby("server"):
        print(
            f"\nServer [{server_val}]  {len(grp)} runs – "
            f"stable={(grp['label']=='stable').sum()}  "
            f"recovering={(grp['label']=='recovering').sum()}  "
            f"metastable={(grp['label']=='metastable').sum()}  "
            f"overloaded={(grp['label']=='overloaded').sum()}"
        )

    plot_vulnerability_analysis(df, ks_threshold=args.ks_threshold)
    plot_ks_trends(df, ks_threshold=args.ks_threshold)


if __name__ == "__main__":
    main()
