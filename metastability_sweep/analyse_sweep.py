#!/usr/bin/env python3
"""Classify real-system sweep runs as stable/vulnerable/metastable."""

import argparse
import re
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from pathlib import Path
from scipy.interpolate import griddata
from scipy.stats import ks_2samp
from datetime import datetime
from concurrent.futures import ProcessPoolExecutor, as_completed
from numpy.lib.stride_tricks import sliding_window_view

DEFAULT_KS_THRESHOLD = 0.10
DEFAULT_PRE_FAULT_BASELINE_WINDOW = 10.0
DEFAULT_POST_FAULT_COMPARISON_WINDOW = 10.0
DEFAULT_GOODPUT_THRESHOLD = 0.5


def parse_wlgen_csv(path: Path):
    empty = (np.array([]), np.array([]), np.array([]), np.array([], dtype=bool))
    if not path.exists():
        return empty

    try:
        df = pd.read_csv(path)
    except (pd.errors.EmptyDataError, FileNotFoundError):
        return empty

    if df.empty or not {"Start", "Duration", "IsError"}.issubset(df.columns):
        return empty

    start_ns = pd.to_numeric(df["Start"], errors="coerce").to_numpy(dtype=np.float64)
    duration_ns = pd.to_numeric(df["Duration"], errors="coerce").to_numpy(
        dtype=np.float64
    )
    is_error = df["IsError"].astype(str).str.strip().str.lower().eq("true").to_numpy()

    valid = ~(np.isnan(start_ns) | np.isnan(duration_ns))
    start_ns = start_ns[valid]
    duration_ns = duration_ns[valid]
    is_error = is_error[valid]

    if len(start_ns) == 0:
        return empty

    elapsed_s = (start_ns - start_ns.min()) / 1e9
    completion_s = elapsed_s + duration_ns / 1e9
    latency_ms = duration_ns / 1e6
    success = ~is_error

    order = np.argsort(elapsed_s, kind="stable")
    return elapsed_s[order], completion_s[order], latency_ms[order], success[order]


def parse_queue_log(path: Path):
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


def plot_queue_vs_time(
    output_dir: Path,
    times: np.ndarray,
    sizes: np.ndarray,
    server_tag: str = "",
):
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
    plt.savefig(output_dir / f"queue_vs_time{suffix}.png", bbox_inches="tight", dpi=150)
    plt.close()


def plot_latency_percentiles_vs_time(
    output_dir: Path,
    lat_data: list,
    load_offset_s: float = 0.0,
    server_tag: str = "",
):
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
        output_dir / f"latency_percentiles_vs_time{suffix}.png",
        dpi=150,
        bbox_inches="tight",
    )
    plt.close()


def generate_run_artifacts(
    output_dir: Path,
    queue_times: np.ndarray,
    queue_depths: np.ndarray,
    lat_data: list,
    load_offset_s: float = 0.0,
    server_tag: str = "",
):
    plot_queue_vs_time(output_dir, queue_times, queue_depths, server_tag=server_tag)
    plot_latency_percentiles_vs_time(
        output_dir, lat_data, load_offset_s=load_offset_s, server_tag=server_tag
    )


def classify_run(
    queue_times: np.ndarray,
    queue_depths: np.ndarray,
    ks_threshold: float,
    lat_data: list,
    total_duration_s: float,
    load_offset_s: float = 0.0,
    baseline_rps: float = 0.0,
    spike_rps: float = 0.0,
    fault_duration_s: float = 0.0,
    goodput_threshold: float = DEFAULT_GOODPUT_THRESHOLD,
    pre_fault_baseline_window: float = DEFAULT_PRE_FAULT_BASELINE_WINDOW,
    post_fault_comparison_window: float = DEFAULT_POST_FAULT_COMPARISON_WINDOW,
):
    if len(queue_times) == 0:
        return None

    fault_start = load_offset_s
    fault_end = load_offset_s + fault_duration_s

    pre_lo, pre_hi = 0.0, pre_fault_baseline_window
    if pre_hi > fault_start:
        return None

    post_lo, post_hi = total_duration_s - post_fault_comparison_window, total_duration_s
    if post_lo < fault_end:
        return None

    pre_mask = (queue_times >= pre_lo) & (queue_times < pre_hi)
    base_queue = queue_depths[pre_mask]
    if len(base_queue) < 2:
        return None

    post_mask = (queue_times >= post_lo) & (queue_times < post_hi)
    post_queue = queue_depths[post_mask]
    if len(post_queue) < 2:
        return None

    ks, _ = ks_2samp(base_queue, post_queue)

    post_lat_times = np.array([item[0] for item in lat_data])
    post_lat_success = np.array([item[2] for item in lat_data])
    win_mask = (post_lat_times >= post_lo) & (post_lat_times < post_hi)
    total = win_mask.sum()
    successes = np.sum(post_lat_success[win_mask])

    window_duration_s = post_hi - post_lo
    if window_duration_s > 0:
        overlap = max(0.0, min(post_hi, fault_end) - max(post_lo, fault_start))
        overlap = min(overlap, window_duration_s)
        non_overlap = window_duration_s - overlap
        capacity = non_overlap * baseline_rps + overlap * spike_rps
        goodput = successes / capacity if capacity > 0 else 0.0
    else:
        goodput = 0.0

    if goodput < goodput_threshold:
        label = "metastable"
    elif ks < ks_threshold:
        label = "stable"
    else:
        label = "vulnerable"

    return dict(
        ks=ks,
        goodput=goodput,
        pre_fault_baseline_window=pre_fault_baseline_window,
        post_fault_comparison_window=post_fault_comparison_window,
        pre_lo=pre_lo,
        pre_hi=pre_hi,
        post_lo=post_lo,
        post_hi=post_hi,
        baseline_size=len(base_queue),
        post_size=len(post_queue),
        request_count=int(total),
        label=label,
    )


def _process_run(
    run_dir: Path,
    output_base: Path,
    ks_threshold: float,
    goodput_threshold: float = DEFAULT_GOODPUT_THRESHOLD,
    pre_fault_baseline_window: float = DEFAULT_PRE_FAULT_BASELINE_WINDOW,
    post_fault_comparison_window: float = DEFAULT_POST_FAULT_COMPARISON_WINDOW,
) -> list[dict] | None:
    meta_path = run_dir / "meta.env"
    if not meta_path.exists():
        return None

    meta = load_meta(meta_path)
    load_offset_s = float(meta.get("LOAD_OFFSET_MS", 0)) / 1000.0
    baseline_rps = float(meta.get("BASELINE_RPS", meta.get("RHO", 0)))
    spike_rps = float(meta.get("SPIKE_RPS", 0))
    fault_duration_s = float(meta.get("FAULT_DURATION_S", 0))
    if "TOTAL_DURATION_S" not in meta:
        print(
            f"  skipping {run_dir.name} — meta.env has no TOTAL_DURATION_S "
            f"(the total time the baseline load was run for -- this is the "
            f"experiment's end time, the same role sim_time plays in "
            f"analyse_des.py; sweep_real.sh writes this automatically)"
        )
        return None
    total_duration_s = float(meta["TOTAL_DURATION_S"])

    t_base, c_base, lat_base, ok_base = parse_wlgen_csv(run_dir / "baseline.csv")
    lat_data = list(zip(t_base.tolist(), lat_base.tolist(), ok_base.tolist()))

    t_spike, c_spike, lat_spike, ok_spike = parse_wlgen_csv(run_dir / "spike.csv")
    lat_data += list(
        zip(
            (t_spike + load_offset_s).tolist(),
            lat_spike.tolist(),
            ok_spike.tolist(),
        )
    )

    starts = []
    completions = []
    if len(t_base):
        starts.extend(t_base.tolist())
        completions.extend(c_base.tolist())
    if len(t_spike):
        starts.extend((t_spike + load_offset_s).tolist())
        completions.extend((c_spike + load_offset_s).tolist())

    if not starts:
        return None

    request_end_s = max(completions)

    if abs(request_end_s - total_duration_s) > max(2.0, 0.1 * total_duration_s):
        print(
            f"  WARNING: {run_dir.name}: TOTAL_DURATION_S={total_duration_s} from "
            f"meta.env differs substantially from the observed last request "
            f"completion ({request_end_s:.1f}s) -- the post-fault comparison "
            f"window is still sliced against TOTAL_DURATION_S as the "
            f"experiment's defined end time, but this is worth checking."
        )

    total_req = len(lat_data)
    failed_req = sum(1 for _, _, s in lat_data if not s)
    overall_fr = failed_req / total_req if total_req else 0.0

    queue_logs = discover_queue_logs(run_dir)
    if not queue_logs:
        print(f"  skipping {run_dir.name} — no queue*.log files found")
        return None

    run_output_dir = output_base / run_dir.name
    run_output_dir.mkdir(parents=True, exist_ok=True)

    records = []
    any_valid = False
    for queue_path in queue_logs:
        server_tag = queue_path.stem
        queue_times, queue_depths = parse_queue_log(queue_path)
        result = classify_run(
            queue_times,
            queue_depths,
            ks_threshold=ks_threshold,
            lat_data=lat_data,
            total_duration_s=total_duration_s,
            load_offset_s=load_offset_s,
            baseline_rps=baseline_rps,
            spike_rps=spike_rps,
            fault_duration_s=fault_duration_s,
            goodput_threshold=goodput_threshold,
            pre_fault_baseline_window=pre_fault_baseline_window,
            post_fault_comparison_window=post_fault_comparison_window,
        )

        if result is None:
            print(f"  skipping {run_dir.name}/{queue_path.name} — insufficient data")
            continue

        any_valid = True

        generate_run_artifacts(
            run_output_dir,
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
                "baseline_rps": baseline_rps,
                "spike_rps": spike_rps,
                "fault_duration_s": fault_duration_s,
                "retry": int(meta.get("RETRIES", 0)),
                "queue": int(meta.get("QUEUE", 0)),
                "timeout": float(meta.get("TIMEOUT", 0)),
                "threads": int(meta.get("THREADS", 0)),
                "load_offset_s": load_offset_s,
                "total_duration_s": total_duration_s,
                "overall_failure_rate": overall_fr,
                **result,
            }
        )

    return records if any_valid else None


def load_sweep(
    logs_dir: Path,
    output_dir: Path,
    ks_threshold: float,
    goodput_threshold: float = DEFAULT_GOODPUT_THRESHOLD,
    pre_fault_baseline_window: float = DEFAULT_PRE_FAULT_BASELINE_WINDOW,
    post_fault_comparison_window: float = DEFAULT_POST_FAULT_COMPARISON_WINDOW,
) -> pd.DataFrame:
    run_dirs = [p for p in sorted(logs_dir.iterdir()) if p.is_dir()]
    records = []

    with ProcessPoolExecutor() as executor:
        futures = {
            executor.submit(
                _process_run,
                run_dir,
                output_dir,
                ks_threshold,
                goodput_threshold,
                pre_fault_baseline_window,
                post_fault_comparison_window,
            ): run_dir
            for run_dir in run_dirs
        }
        for future in as_completed(futures):
            run_dir = futures[future]
            try:
                result = future.result()
            except Exception as exc:
                print(f"  error in {run_dir.name}: {exc}")
                continue
            if result is not None:
                records.extend(result)

    return pd.DataFrame(records)


def plot_vulnerability_analysis(
    df,
    output_dir: Path,
    ks_threshold=DEFAULT_KS_THRESHOLD,
    x_col="baseline_rps",
    y_col="fault_duration_s",
    timeout_col="timeout",
    xlabel="Requests per second",
    ylabel="Trigger duration (s)",
    title="Metastability Vulnerability Analysis",
    experiment_title="",
    experiment_slug="",
):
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

    timeout_values = (
        sorted(df[timeout_col].dropna().unique())
        if timeout_col in df.columns
        else [None]
    )
    server_values = sorted(df["server"].unique()) if "server" in df.columns else [None]

    def _pad(a, frac=0.05, fallback=0.01):
        d = a.max() - a.min()
        return d * frac if d > 0 else fallback

    for server_val in server_values:
        for timeout_val in timeout_values:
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
            if timeout_val is not None and not experiment_title:
                current_title += f" — timeout={timeout_val:.0f}s"
            if experiment_title:
                current_title += f"\n{experiment_title}"

            rho_vals = plot_df[x_col].values
            fd_vals = plot_df[y_col].values
            lbl_vals = plot_df["_label_num"].values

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

            server_slug = f"_{server_val}" if server_val else ""
            timeout_slug = (
                f"_timeout{int(timeout_val)}"
                if timeout_val is not None and not experiment_slug
                else ""
            )
            exp_slug = f"_{experiment_slug}" if experiment_slug else ""
            fname = f"vuln{server_slug}{timeout_slug}{exp_slug}.png"
            filepath = output_dir / fname
            plt.savefig(filepath, dpi=150)
            plt.close()
            print(f"Saved {filepath}")


def build_window_debug_df(df: pd.DataFrame) -> pd.DataFrame:
    cols = [
        c
        for c in [
            "run_id",
            "server",
            "label",
            "pre_lo",
            "pre_hi",
            "post_lo",
            "post_hi",
            "baseline_size",
            "post_size",
            "ks",
            "goodput",
        ]
        if c in df.columns
    ]
    return df[cols].copy() if cols else pd.DataFrame()


def print_window_debug(df: pd.DataFrame, out_dir: Path):
    debug_df = build_window_debug_df(df)

    if debug_df.empty:
        print("No run-level data to debug.")
        return

    pd.set_option("display.max_rows", None)
    pd.set_option("display.width", 160)
    pd.set_option("display.float_format", lambda v: f"{v:0.4f}")
    print(debug_df.to_string(index=False))

    out_path = out_dir / "window_debug.csv"
    debug_df.to_csv(out_path, index=False)
    print(f"\nSaved per-run window debug table to {out_path}")


def _build_experiment_label(args) -> tuple[str, str]:
    fields = [
        ("queue", args.queue_size),
        ("retries", args.retries),
        ("timeout", args.timeout),
        ("threads", args.thread_count),
    ]
    provided = [(name, val) for name, val in fields if val is not None]
    title = "  |  ".join(f"{name}={val}" for name, val in provided)
    slug = "_".join(f"{name}{val}" for name, val in provided)
    return title, slug


def main():
    ap = argparse.ArgumentParser(description="Analyse parameter sweep logs")
    ap.add_argument(
        "--input-dir",
        default="sweep_logs",
        help="Directory containing run subdirectories (default: sweep_logs). "
    )
    ap.add_argument(
        "--output-dir",
        default=".",
        help="Directory where all output files (per-run plots and aggregate plots) will be saved. "
        "Default is the current working directory.",
    )
    ap.add_argument("--ks-threshold", type=float, default=DEFAULT_KS_THRESHOLD)
    ap.add_argument(
        "--goodput-threshold",
        type=float,
        default=DEFAULT_GOODPUT_THRESHOLD,
        help="Fraction of the offered request rate below which a window is 'ultra-low goodput'.",
    )
    ap.add_argument(
        "--queue-size", default=None, help="Queue size for this experiment run."
    )
    ap.add_argument(
        "--retries", default=None, help="Retry count for this experiment run."
    )
    ap.add_argument(
        "--timeout", default=None, help="Request timeout for this experiment run."
    )
    ap.add_argument(
        "--thread-count", default=None, help="Thread count for this experiment run."
    )
    ap.add_argument(
        "--debug-windows",
        action="store_true",
        help="Print the per-run baseline/comparison window summary and save window_debug.csv.",
    )
    ap.add_argument(
        "--pre-fault-baseline-window",
        type=float,
        default=DEFAULT_PRE_FAULT_BASELINE_WINDOW,
        help="Length in seconds of the pre-fault baseline window, always "
        f"[0, this) (default: {DEFAULT_PRE_FAULT_BASELINE_WINDOW}). Same "
        "meaning as analyse_des.py's flag of the same name.",
    )
    ap.add_argument(
        "--post-fault-comparison-window",
        type=float,
        default=DEFAULT_POST_FAULT_COMPARISON_WINDOW,
        help="Length in seconds of the post-fault comparison window, always "
        "[total_duration_s - this, total_duration_s) -- i.e. always ending "
        "at the run's end time, where total_duration_s is read from each "
        f"run's meta.env (default: {DEFAULT_POST_FAULT_COMPARISON_WINDOW}). "
        "Same meaning as analyse_des.py's flag of the same name.",
    )
    args = ap.parse_args()

    input_dir = Path(args.input_dir)
    if not input_dir.is_dir():
        raise SystemExit(f"Input directory not found: {input_dir}")

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    experiment_title, experiment_slug = _build_experiment_label(args)

    print(f"Loading runs from {input_dir} …")
    df = load_sweep(
        input_dir,
        output_dir,
        ks_threshold=args.ks_threshold,
        goodput_threshold=args.goodput_threshold,
        pre_fault_baseline_window=args.pre_fault_baseline_window,
        post_fault_comparison_window=args.post_fault_comparison_window,
    )

    if df.empty:
        raise SystemExit("No valid runs found.")

    if experiment_title:
        print(f"\nExperiment: {experiment_title}")
    for server_val, grp in df.groupby("server"):
        print(
            f"\nServer [{server_val}]  {len(grp)} runs – "
            f"stable={(grp['label']=='stable').sum()}  "
            f"vulnerable={(grp['label']=='vulnerable').sum()}  "
            f"metastable={(grp['label']=='metastable').sum()}"
        )

    if args.debug_windows:
        print_window_debug(df, out_dir=output_dir)

    plot_vulnerability_analysis(
        df,
        output_dir=output_dir,
        ks_threshold=args.ks_threshold,
        experiment_title=experiment_title,
        experiment_slug=experiment_slug,
    )


if __name__ == "__main__":
    main()
