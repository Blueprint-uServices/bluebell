#!/usr/bin/env python3

import sys
import re
import matplotlib

matplotlib.use("Agg")  # no display required
import matplotlib.pyplot as plt

pattern = re.compile(r"elapsed=([\d.]+) queue_size=(\d+)")

times = []
sizes = []

for line in sys.stdin:
    m = pattern.search(line)
    if m:
        times.append(float(m.group(1)))
        sizes.append(int(m.group(2)))

if not times:
    print("No queue data found.", file=sys.stderr)
    sys.exit(1)

plt.figure(figsize=(10, 6))
plt.plot(times, sizes)
plt.xlabel("Elapsed Time (s)")
plt.ylabel("Queue Size")
plt.title("Queue Size vs Time")
plt.grid(True)

from datetime import datetime

outfile = f"queue_size_{datetime.now():%Y%m%d_%H%M%S}.png"
plt.savefig(outfile, bbox_inches="tight", dpi=150)
print(outfile)
