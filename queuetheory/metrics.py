import statistics

class Metrics:
    def __init__(self, name="") -> None:
        self.arrived = 0
        self.completed = 0
        self.timed_out = 0
        self.name = name

        self.service_times = []
        self.latencies = []

    def report(self):
        print(f"\n=== Results {self.name}===")
        print(f"Arrived: {self.arrived}")
        print(f"Completed: {self.completed}")
        print(f"Timed out: {self.timed_out}")

        if self.completed > 0:
            print(f"\nLatency (mean): {statistics.mean(self.latencies):.3f}")
            print(f"Latency (p95):  {statistics.quantiles(self.latencies, n=20)[18]:.3f}")
            print(f"Service time (mean): {statistics.mean(self.service_times):.3f}")