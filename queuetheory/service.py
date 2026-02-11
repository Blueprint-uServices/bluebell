import simpy
from sample import ServiceTimeSampler
from metrics import Metrics

class LeafService:
    def __init__(self, env: simpy.Environment, sampler: ServiceTimeSampler, metrics: Metrics, timeout: float, retries: int) -> None:
        self.env = env
        self.sampler = sampler
        self.metrics = metrics
        self.timeout = timeout
        self.retries = retries

    def handle(self, req_id) -> bool:
        raise NotImplementedError("LeafService is an abstract class")

    def submit(self, req_id):
        start = self.env.now
        self.metrics.arrived += 1
        attempt = 0
        while attempt < self.retries:
            success = yield self.env.process(self.handle(req_id))
            if success:
                self.metrics.completed += 1
                break
            attempt += 1
            if attempt == self.retries:
                self.metrics.failed += 1

        latency = self.env.now - start
        self.metrics.latencies.append(latency)


class GGInfiniteLeafService(LeafService):
    def __init__(self, env: simpy.Environment, sampler: ServiceTimeSampler, metrics: Metrics, timeout: float, retries: int):
        super().__init__(env, sampler, metrics, timeout, retries)

    def handle(self, req_id) -> bool:
        service_time = self.sampler.sample()
        self.metrics.service_times.append(service_time)

        timeout = self.env.timeout(self.timeout)
        service = self.env.timeout(service_time)

        result = yield service | timeout

        if timeout in result:
            return False
        return True


class GGCapacityLeafService(LeafService):
    def __init__(self, env: simpy.Environment, sampler: ServiceTimeSampler, metrics: Metrics, timeout: float, retries: int, capacity: int) -> None:
        super().__init__(env, sampler, metrics, timeout, retries)
        self.res = simpy.Resource(env, capacity=capacity)

    def handle(self, req_id) -> bool:
        start = self.env.now

        with self.res.request() as req:
            result = yield req | self.env.timeout(self.timeout)

            if req not in result:
                return False

            service_time = self.sampler.sample()
            self.metrics.service_times.append(service_time)
            remaining_timeout = self.timeout - (self.env.now - start)
            if remaining_timeout <= 0:
                return False

            timeout = self.env.timeout(remaining_timeout)
            service = self.env.timeout(service_time)

            result = yield service | timeout

            if timeout in result:
                return False

            return True
