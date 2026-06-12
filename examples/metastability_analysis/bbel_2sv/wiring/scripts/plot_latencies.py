#!/usr/bin/env python3

import sys
import re
import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

pattern = re.compile(r"LATENCY:\s+elapsed=([\d.]+)\s+latency_ms=([\d.]+)")

data = []

for line in sys.stdin:
    m = pattern.search(line)
    if m:
        data.append((float(m.group(1)), float(m.group(2))))

if not data:
    raise RuntimeError("No latency data found")

# Sort by elapsed time
data.sort(key=lambda x: x[0])

times = np.array([t for t, _ in data])
latencies = np.array([l for _, l in data])

WINDOW = 100  # samples

p50 = []
p95 = []
p99 = []
plot_times = []

for i in range(WINDOW, len(latencies) + 1):
    window = latencies[i - WINDOW : i]

    plot_times.append(times[i - 1])
    p50.append(np.percentile(window, 50))
    p95.append(np.percentile(window, 95))
    p99.append(np.percentile(window, 99))

plt.figure(figsize=(12, 6))

plt.plot(plot_times, p50, label="p50")
plt.plot(plot_times, p95, label="p95")
plt.plot(plot_times, p99, label="p99")

plt.xlabel("Elapsed Time (s)")
plt.ylabel("Latency (ms)")
plt.title(f"Rolling Latency Percentiles (window={WINDOW})")
plt.grid(True)
plt.legend()

plt.savefig("latency_percentiles.png", dpi=150, bbox_inches="tight")
print("Saved latency_percentiles.png")
