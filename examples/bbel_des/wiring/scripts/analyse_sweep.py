#!/usr/bin/env python3
"""
analyse_sweep.py  –  parse sweep_logs/, classify every run, generate per-run
queue and latency percentile plots, and plot aggregate results.

Usage:
    python3 scripts/analyse_sweep.py --logs sweep_logs [--ks-threshold 0.1] \
        [--goodput-threshold 0.5]

Queue logs are discovered by globbing for queue*.log inside each run directory.
Each file is treated as an independent server: KS statistics and classification
are computed separately, and a distinct set of plots is produced for every
(run, server) pair.

Latency/failure data comes from wlgen_proc's own CSV output (Start,Duration,
IsError in nanoseconds), written by sweep.sh to baseline.csv and spike.csv in
each run directory -- not from a separate text log.

Classification logic (Bronson et al. definitions of system states, evaluated
over the last 3 time windows of the load period):

    • Metastable : ANY window has a goodput ratio (successful requests per
                   second, normalized by the request rate actually *offered*
                   to the system at that point in time -- BASELINE_RPS
                   outside the fault-injection window, SPIKE_RPS during it,
                   both read per-run from meta.env) below
                   --goodput-threshold. This is the metastable failure
                   state itself — a permanent overload with ultra-low
                   goodput that (per Bronson et al.) persists even after the
                   triggering fault has been removed.
    • Stable     : no window has ultra-low goodput, AND at least one window's
                   KS statistic is below threshold — i.e. the queueing
                   behaviour has settled back to the low-load baseline. A
                   stable system is one under a low enough load that it
                   recovers fully from temporary overloads.
    • Vulnerable : no window has ultra-low goodput, but every window's KS
                   statistic is at or above threshold — the system is
                   handling the (high) offered load without its goodput
                   collapsing, but its queueing behaviour never returns to
                   the low-load baseline. This matches the "vulnerable"
                   state: high load that is handled fine on its own, but
                   which has not been shown to be low enough to fully
                   recover, and so may be tipped into a metastable failure
                   by a future trigger.

There is no "recovering" state: whether the KS trend happens to be trending
down or not, a system that hasn't (yet) shown a stable baseline-matching
window in the observed tail is classified as vulnerable, not as
provisionally recovering.
"""

import argparse
import re
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from pathlib import Path
from scipy.interpolate import griddata
from scipy.stats import ks_2samp, linregress
from datetime import datetime
from concurrent.futures import ProcessPoolExecutor, as_completed
from numpy.lib.stride_tricks import sliding_window_view

# ── Constants ─────────────────────────────────────────────────────────────────
DEFAULT_KS_THRESHOLD = 0.10
N_WINDOWS = 20
SETTLING_WINDOW = 3  # number of recent windows to examine
DEFAULT_GOODPUT_THRESHOLD = 0.5  # fraction of the *offered* rate below which a
# window counts as "ultra-low goodput"


# ── Parsers ───────────────────────────────────────────────────────────────────
def parse_wlgen_csv(path: Path):
    """Parse a wlgen_proc stats CSV into (elapsed_s, completion_s, latency_ms, success) arrays.

    wlgen_proc (invoked with --outfile) writes one row per request with
    columns:

        Start,Duration,IsError

    Both Start and Duration are in nanoseconds. Duration is the request's
    latency; Start is treated as a per-process clock reading (either a
    monotonic elapsed value or an absolute epoch timestamp -- the two are
    indistinguishable from the CSV alone), so we normalize by subtracting
    the file's own minimum Start value. This yields an elapsed-seconds axis
    starting at 0 for the first request in *this* file, matching the
    "time since process start" semantics the rest of this script assumes.
    Rows are returned sorted by elapsed time.
    """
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
    completion_s = elapsed_s + duration_ns / 1e9  # time when request completes
    latency_ms = duration_ns / 1e6
    success = ~is_error

    order = np.argsort(elapsed_s, kind="stable")
    return elapsed_s[order], completion_s[order], latency_ms[order], success[order]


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
    request_start_s: float,
    request_end_s: float,
    load_offset_s: float = 0.0,
    n_windows: int = N_WINDOWS,
    baseline_rps: float = 0.0,
    spike_rps: float = 0.0,
    fault_duration_s: float = 0.0,
    goodput_threshold: float = DEFAULT_GOODPUT_THRESHOLD,
):
    """
    Compute the KS statistic and goodput ratio per window, then assign a
    label based on the **last 3 windows**, following the Bronson et al.
    definitions:

        metastable  – any of the last 3 windows has a goodput ratio (that
                      window's successful-requests-per-second, divided by
                      the request rate actually *offered* to the system at
                      that point in time) below goodput_threshold. This *is*
                      the metastable failure state: a permanent overload
                      with ultra-low goodput. Per Bronson et al., what makes
                      a failure "metastable" (rather than just a transient
                      response to the fault) is that a sustaining effect
                      keeps the system in this state even once the trigger
                      is gone — so we look at the tail end of the load
                      period, well past the fault, rather than at its peak.

        stable      – none of the last 3 windows has ultra-low goodput, AND
                      at least one of them has KS < threshold, i.e. the
                      queue's distribution has settled back to the pre-load
                      baseline. This is a system under low enough load to
                      fully recover from temporary overloads.

        vulnerable  – none of the last 3 windows has ultra-low goodput, but
                      all of them have KS >= threshold, i.e. the queue never
                      settles back to the baseline distribution. The system
                      is handling its current (high) load fine on its own,
                      but hasn't shown it can return to a low-load baseline,
                      so it remains a candidate for being tipped into a
                      metastable failure by a future trigger.

    There is no "recovering" label: a system with a non-decreasing or
    decreasing KS trend that still hasn't touched the baseline is treated
    identically, as vulnerable.

    KS statistics are derived exclusively from *this* queue's data; the
    function must be called once per server / queue file.

    Goodput normalization: the offered rate is baseline_rps outside the
    fault-injection window [load_offset_s, load_offset_s + fault_duration_s),
    and spike_rps (the *total* target rate during the spike, as written to
    meta.env by sweep.sh -- not the delta) inside it. A window that
    straddles the boundary is split proportionally by overlap. This means a
    fully recovered system running only its normal baseline load reads as
    goodput ~1.0, rather than reading as unhealthy simply because
    baseline_rps happens to be a small absolute number.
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

    # Use the actual request interval to define analysis windows
    analysis_start = max(load_offset_s, request_start_s)
    analysis_end = request_end_s

    if analysis_end <= analysis_start:
        return None

    edges = np.linspace(analysis_start, analysis_end, n_windows + 1)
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

    # ── Failure rate & goodput ratio per window ──────────────────────────────
    post_lat_times = np.array(
        [item[0] for item in lat_data if item[0] >= load_offset_s]
    )
    post_lat_success = np.array(
        [item[2] for item in lat_data if item[0] >= load_offset_s]
    )

    window_duration_s = edges[1] - edges[0] if n_windows > 0 else 0.0
    fault_start = load_offset_s
    fault_end = load_offset_s + fault_duration_s

    failure_rates = []
    goodput_ratios = []
    for i in range(n_windows):
        lo, hi = edges[i], edges[i + 1]
        mask = (post_lat_times >= lo) & (post_lat_times < hi)
        total = mask.sum()
        successes = np.sum(post_lat_success[mask])

        fr = (total - successes) / total if total > 0 else 0.0
        failure_rates.append(fr)

        if window_duration_s > 0:
            overlap = max(0.0, min(hi, fault_end) - max(lo, fault_start))
            overlap = min(overlap, window_duration_s)
            non_overlap = window_duration_s - overlap
            capacity = non_overlap * baseline_rps + overlap * spike_rps
            gr = successes / capacity if capacity > 0 else 0.0
        else:
            gr = 0.0
        goodput_ratios.append(gr)

    failure_rates = np.array(failure_rates)
    goodput_ratios = np.array(goodput_ratios)

    # ── Classification on the last 3 windows ─────────────────────────────────
    n = len(window_ks)
    lookback = min(3, n)
    ks_tail = window_ks[-lookback:]
    goodput_tail = goodput_ratios[-lookback:]

    # 1) Metastable failure: a permanent overload with ultra-low goodput,
    #    i.e. any recent window's successful throughput (as a fraction of
    #    the rate actually being offered at that time) drops below
    #    goodput_threshold, despite the trigger having already passed.
    if np.any(goodput_tail < goodput_threshold):
        label = "metastable"

    # 2) Goodput is healthy — the system is handling its current load.
    #    Whether it's "stable" or merely "vulnerable" depends on whether the
    #    queue has actually settled back to the baseline.
    else:
        ks_tail_valid = ks_tail[~np.isnan(ks_tail)]
        settled_to_baseline = (
            np.any(ks_tail_valid < ks_threshold) if len(ks_tail_valid) else False
        )

        if settled_to_baseline:
            label = "stable"
        else:
            label = "vulnerable"

    # Informational fields (not used for classification)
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
        window_los=edges[:-1].tolist(),
        window_his=edges[1:].tolist(),
        failure_rates=failure_rates.tolist(),
        goodput_ratios=goodput_ratios.tolist(),
        final_ks=final_ks,
        tail_slope=tail_slope_ks,
        overall_slope=overall_slope_ks,
        lookback=lookback,
        label=label,
    )


# ── Per-run worker (runs in a subprocess) ────────────────────────────────────
def _process_run(
    run_dir: Path,
    ks_threshold: float,
    goodput_threshold: float = DEFAULT_GOODPUT_THRESHOLD,
) -> list[dict] | None:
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

    # BASELINE_RPS / SPIKE_RPS / FAULT_DURATION_S are written by sweep.sh and
    # are the actual offered request rates (req/s): BASELINE_RPS is the
    # steady background rate, and SPIKE_RPS is the *total* target rate
    # during the fault window (sweep.sh separately derives SPIKE_DELTA, the
    # extra process needed on top of baseline, but the offered rate the
    # system actually sees during the spike is SPIKE_RPS, not the delta).
    # "RHO" is accepted as a legacy alias for BASELINE_RPS for older logs.
    baseline_rps = float(meta.get("BASELINE_RPS", meta.get("RHO", 0)))
    spike_rps = float(meta.get("SPIKE_RPS", 0))
    fault_duration_s = float(meta.get("FAULT_DURATION_S", 0))

    # ── Latency data (shared across all servers in this run) ─────────────────
    # wlgen_proc writes one CSV per invocation via --outfile; sweep.sh names
    # these baseline.csv (the steady background load) and spike.csv (the
    # extra load injected on top of it for FAULT_DURATION_S seconds). Each
    # file's elapsed-time axis starts at 0 for that process, so the spike
    # file's times are shifted by load_offset_s to align it with the
    # baseline's timeline.
    (
        t_base,
        c_base,
        lat_base,
        ok_base,
    ) = parse_wlgen_csv(run_dir / "baseline.csv")

    lat_data = list(
        zip(
            t_base.tolist(),
            lat_base.tolist(),
            ok_base.tolist(),
        )
    )

    (
        t_spike,
        c_spike,
        lat_spike,
        ok_spike,
    ) = parse_wlgen_csv(run_dir / "spike.csv")

    lat_data += list(
        zip(
            (t_spike + load_offset_s).tolist(),
            lat_spike.tolist(),
            ok_spike.tolist(),
        )
    )

    # Determine the interval during which requests actually existed.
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

    request_start_s = max(load_offset_s, min(starts))
    request_end_s = max(completions)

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
            request_start_s=request_start_s,
            request_end_s=request_end_s,
            load_offset_s=load_offset_s,
            baseline_rps=baseline_rps,
            spike_rps=spike_rps,
            fault_duration_s=fault_duration_s,
            goodput_threshold=goodput_threshold,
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
                "baseline_rps": baseline_rps,
                "spike_rps": spike_rps,
                "fault_duration_s": fault_duration_s,
                "retry": int(meta.get("RETRIES", 0)),
                "queue": int(meta.get("QUEUE", 0)),
                "timeout": float(meta.get("TIMEOUT", 0)),
                "threads": int(meta.get("THREADS", 0)),
                "load_offset_s": load_offset_s,
                "overall_failure_rate": overall_fr,
                **result,
            }
        )

    return records if any_valid else None


# ── Ingest all runs ───────────────────────────────────────────────────────────
def load_sweep(
    logs_dir: Path,
    ks_threshold: float,
    goodput_threshold: float = DEFAULT_GOODPUT_THRESHOLD,
) -> pd.DataFrame:
    run_dirs = [p for p in sorted(logs_dir.iterdir()) if p.is_dir()]
    records = []

    with ProcessPoolExecutor() as executor:
        futures = {
            executor.submit(
                _process_run,
                run_dir,
                ks_threshold,
                goodput_threshold,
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
    x_col="baseline_rps",
    y_col="fault_duration_s",
    timeout_col="timeout",
    xlabel="Requests per second",
    ylabel="Trigger duration (s)",
    title="Metastability Vulnerability Analysis",
    experiment_title="",
    experiment_slug="",
):
    """
    Generate one vulnerability plot per (timeout value, server) combination
    so that results from different servers are never mixed.

    Each plot renders the stable / vulnerable / metastable regions as solid
    filled blocks with dashed black boundary curves and bold labels drawn
    directly on the regions (no legend, no per-point scatter markers).

    *experiment_title* / *experiment_slug* identify which sweep-parameter
    combination (queue size, retries, timeout, thread count, ...) produced
    this data — since each combination is now run and analysed as a
    separate invocation of this script, these strings are what keep output
    files and titles distinguishable across runs. See --queue-size,
    --retries, --timeout, and --thread-count in main().
    """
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

            # Encode server, timeout, and the experiment label into the filename
            server_slug = f"_{server_val}" if server_val else ""
            timeout_slug = (
                f"_timeout{int(timeout_val)}"
                if timeout_val is not None and not experiment_slug
                else ""
            )
            exp_slug = f"_{experiment_slug}" if experiment_slug else ""
            fname = f"vuln{server_slug}{timeout_slug}{exp_slug}.png"
            plt.savefig(fname, dpi=150)
            plt.close()
            print(f"Saved {fname}")


# ── Plot: KS trends ───────────────────────────────────────────────────────────
def plot_ks_trends(
    df_results,
    ks_threshold=DEFAULT_KS_THRESHOLD,
    experiment_title="",
    experiment_slug="",
):
    """
    Produce one KS-trend grid per server so that curves from different servers
    are never overlaid or mixed.

    *experiment_title* / *experiment_slug* identify which sweep-parameter
    combination produced this data (see --queue-size, --retries, --timeout,
    --thread-count in main()), so titles and filenames stay distinguishable
    across separate per-combination runs of this script.
    """
    color_map = {
        "stable": "#2ecc71",
        "vulnerable": "#e67e22",
        "metastable": "#e74c3c",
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

            valid = ~np.isnan(ks_vals) if len(ks_vals) else np.array([], dtype=bool)

            if not valid.any():
                # Genuinely no usable KS data (empty or all-NaN windows) — this
                # can happen for any label, not just metastable.
                ax.text(
                    0.5,
                    0.5,
                    "NO KS DATA",
                    transform=ax.transAxes,
                    ha="center",
                    va="center",
                    fontsize=10,
                    color="#888888",
                )
                ax.set_title(f"{row['run_id']}\n{row['label']} (no data)")
                ax.set_xlabel("Elapsed time (s)")
                ax.set_ylabel("KS")
                continue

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
        suptitle = f"KS Trends{server_label}"
        if experiment_title:
            suptitle += f"\n{experiment_title}"
        fig.suptitle(suptitle, fontsize=11, y=1.02)
        plt.tight_layout()

        server_slug = f"_{server_val}" if server_val else ""
        exp_slug = f"_{experiment_slug}" if experiment_slug else ""
        fname = f"ks_trends{server_slug}{exp_slug}.png"
        plt.savefig(fname, dpi=150, bbox_inches="tight")
        plt.close()
        print(f"Saved {fname}")


# ── Debug: per-window metrics dump ────────────────────────────────────────────
def build_window_debug_df(
    df: pd.DataFrame,
    ks_threshold: float,
    goodput_threshold: float,
) -> pd.DataFrame:
    """
    Expand each (run, server) record's per-window arrays (window_ks,
    goodput_ratios, failure_rates, ...) into one row per window, and attach
    the same derived boolean flags classify_run() uses internally
    (ks_below_threshold, ultra_low_goodput, in_tail) so it's possible to see
    exactly *why* a run ended up with the label it got, window by window.

    This is purely for debugging/inspection; it does not feed back into
    classification, which still happens once per (run, server) inside
    classify_run().
    """
    rows = []
    for _, rec in df.iterrows():
        window_ks = rec["window_ks"]
        window_mids = rec["window_mids"]
        window_los = rec.get("window_los", [np.nan] * len(window_ks))
        window_his = rec.get("window_his", [np.nan] * len(window_ks))
        failure_rates = rec["failure_rates"]
        goodput_ratios = rec["goodput_ratios"]
        n = len(window_ks)
        lookback = rec.get("lookback", min(3, n))

        for i in range(n):
            ks = window_ks[i]
            gr = goodput_ratios[i]
            fr = failure_rates[i]
            in_tail = i >= (n - lookback)
            ks_valid = ks is not None and not (isinstance(ks, float) and np.isnan(ks))
            ks_below_threshold = bool(ks_valid and ks < ks_threshold)
            ultra_low_goodput = bool(gr < goodput_threshold)

            rows.append(
                {
                    "run_id": rec["run_id"],
                    "server": rec["server"],
                    "label": rec["label"],
                    "window": i,
                    "t_lo": window_los[i],
                    "t_mid": window_mids[i],
                    "t_hi": window_his[i],
                    "ks": ks,
                    "ks_valid": ks_valid,
                    "failure_rate": fr,
                    "goodput_ratio": gr,
                    "in_tail": in_tail,
                    "ks_below_threshold": ks_below_threshold,
                    "ultra_low_goodput": ultra_low_goodput,
                }
            )

    return pd.DataFrame(rows)


def print_window_debug(
    df: pd.DataFrame,
    ks_threshold: float,
    goodput_threshold: float,
    out_dir: Path | None = None,
):
    """
    Print a per-window metrics table for every (run, server), and optionally
    write it to a CSV in *out_dir* (one combined file: window_debug.csv).

    Columns:
      window              – window index (0-based)
      t_lo / t_mid / t_hi  – window time bounds and midpoint (s)
      ks                  – KS statistic vs pre-load baseline (NaN if too
                            few queue samples fell in this window)
      failure_rate        – fraction of requests in this window that failed
      goodput_ratio       – successful req/s in this window, normalized by
                            the rate actually offered at that time
      in_tail             – True if this window is among the last
                            `lookback` windows classify_run() looks at
      ks_below_threshold  – ks_valid and ks < ks_threshold
      ultra_low_goodput   – goodput_ratio < goodput_threshold

    Only in_tail windows can actually influence the final label; the others
    are shown for context (e.g. to see the KS/goodput trend leading up to
    the tail).
    """
    debug_df = build_window_debug_df(df, ks_threshold, goodput_threshold)

    if debug_df.empty:
        print("No window-level data to debug.")
        return

    pd.set_option("display.max_rows", None)
    pd.set_option("display.width", 160)
    pd.set_option("display.float_format", lambda v: f"{v:0.4f}")

    for (run_id, server), grp in debug_df.groupby(["run_id", "server"], sort=False):
        label = grp["label"].iloc[0]
        print(f"\n=== {run_id} [{server}]  →  label={label} ===")
        cols = [
            "window",
            "t_lo",
            "t_mid",
            "t_hi",
            "ks",
            "ks_below_threshold",
            "failure_rate",
            "goodput_ratio",
            "ultra_low_goodput",
            "in_tail",
        ]
        print(grp[cols].to_string(index=False))

    if out_dir is not None:
        out_path = Path(out_dir) / "window_debug.csv"
        debug_df.to_csv(out_path, index=False)
        print(f"\nSaved full per-window debug table to {out_path}")


# ── Main ──────────────────────────────────────────────────────────────────────
def _build_experiment_label(args) -> tuple[str, str]:
    """
    Build a human-readable title fragment and a filename-safe slug from the
    sweep-parameter labels passed on the command line. Since each
    combination of queue size / retries / timeout / thread count is now run
    and analysed as its own invocation of this script, these labels are
    what keep output titles and filenames distinguishable across runs —
    there's nothing in the log data itself to disambiguate them.
    """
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
    ap.add_argument("--logs", default="sweep_logs")
    ap.add_argument("--ks-threshold", type=float, default=DEFAULT_KS_THRESHOLD)
    ap.add_argument(
        "--goodput-threshold",
        type=float,
        default=DEFAULT_GOODPUT_THRESHOLD,
        help="Fraction of the offered request rate below which a window is 'ultra-low goodput'.",
    )
    ap.add_argument(
        "--queue-size",
        default=None,
        help="Queue size for this experiment run, used to label plot titles/filenames.",
    )
    ap.add_argument(
        "--retries",
        default=None,
        help="Retry count for this experiment run, used to label plot titles/filenames.",
    )
    ap.add_argument(
        "--timeout",
        default=None,
        help="Request timeout for this experiment run, used to label plot titles/filenames.",
    )
    ap.add_argument(
        "--thread-count",
        default=None,
        help="Thread count for this experiment run, used to label plot titles/filenames.",
    )
    ap.add_argument(
        "--debug-windows",
        action="store_true",
        help="Print per-window KS/goodput/failure-rate metrics and derived "
        "classification flags for every (run, server), and save them to "
        "window_debug.csv alongside the plots.",
    )
    args = ap.parse_args()

    logs_dir = Path(args.logs)
    if not logs_dir.is_dir():
        raise SystemExit(f"Logs directory not found: {logs_dir}")

    experiment_title, experiment_slug = _build_experiment_label(args)

    print(f"Loading runs from {logs_dir} …")
    df = load_sweep(
        logs_dir,
        ks_threshold=args.ks_threshold,
        goodput_threshold=args.goodput_threshold,
    )

    if df.empty:
        raise SystemExit("No valid runs found.")

    # Summary broken down by server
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
        print_window_debug(
            df,
            ks_threshold=args.ks_threshold,
            goodput_threshold=args.goodput_threshold,
            out_dir=Path.cwd(),
        )

    plot_vulnerability_analysis(
        df,
        ks_threshold=args.ks_threshold,
        experiment_title=experiment_title,
        experiment_slug=experiment_slug,
    )
    plot_ks_trends(
        df,
        ks_threshold=args.ks_threshold,
        experiment_title=experiment_title,
        experiment_slug=experiment_slug,
    )


if __name__ == "__main__":
    main()
