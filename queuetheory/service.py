import simpy
from sample import ServiceTimeSampler
from metrics import Metrics

class LeafService:
    def __init__(self) -> None:
        pass

    def handle(self, req_id):
        raise NotImplementedError("LeafService is an abstract class")


class GGInfiniteLeafService(LeafService):
    def __init__(self, env, sampler, metrics, timeout):
        self.env = env
        self.metrics = metrics
        self.timeout = timeout
        self.sampler = sampler

    def handle(self, req_id):
        start = self.env.now

        service_time = self.sampler.sample()
        self.metrics.service_times.append(service_time)

        timeout = self.env.timeout(self.timeout)
        service = self.env.timeout(service_time)

        result = yield service | timeout

        if timeout in result:
            self.metrics.timed_out += 1
            return

        latency = self.env.now - start
        self.metrics.latencies.append(latency)
        self.metrics.completed += 1

    def submit(self, req_id):
        self.metrics.arrived += 1
        self.env.process(self.handle(req_id))


class GGCapacityLeafService(LeafService):
    def __init__(self, env: simpy.Environment, capacity: int, sampler: ServiceTimeSampler, metrics: Metrics, timeout: float) -> None:
        self.env = env
        self.res = simpy.Resource(env, capacity=capacity)
        self.sampler = sampler
        self.timeout = timeout
        self.metrics = metrics

    def handle(self, req_id):
        start = self.env.now

        with self.res.request() as req:
            result = yield req | self.env.timeout(self.timeout)

            if req not in result:
                self.metrics.timed_out += 1
                return

            service_time = self.sampler.sample()
            self.metrics.service_times.append(service_time)
            remaining_timeout = self.timeout - (self.env.now - start)
            if remaining_timeout <= 0:
                self.metrics.timed_out += 1
                return

            timeout = self.env.timeout(self.timeout)
            service = self.env.timeout(service_time)

            result = yield service | timeout

            if timeout in result:
                self.metrics.timed_out += 1
                return

            latency = self.env.now - start
            self.metrics.latencies.append(latency)
            self.metrics.completed += 1

    def submit(self, req_id):
        self.metrics.arrived += 1
        self.env.process(self.handle(req_id))