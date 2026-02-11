from metrics import Metrics
from service import GGInfiniteLeafService, GGCapacityLeafService
from sample import ExponentialSampler
import simpy
import random

ARRIVAL_RATE = 0.9
SIM_TIME = 10_000

def arrival_process(env: simpy.Environment, service: GGInfiniteLeafService):
    i = 0
    while True:
        interarrival = random.expovariate(ARRIVAL_RATE)
        yield env.timeout(interarrival)
        env.process(service.submit(f"req-{i}"))
        i += 1

def infinite_leaf(retries: int = 1):
    env = simpy.Environment()
    m = Metrics(name="G/G/inf")
    sampler = ExponentialSampler(mean=1.0)
    srv = GGInfiniteLeafService(env, sampler, m, 3.0, retries)
    env.process(arrival_process(env, srv))
    env.run(until=SIM_TIME)
    m.report()

def capacity_leaf(capacity: int = 5, retries: int = 1):
    env = simpy.Environment()
    m = Metrics(name=f"G/G/c={capacity}")
    sampler = ExponentialSampler(mean=1.0)
    srv = GGCapacityLeafService(env, sampler, m, 2.0, retries, capacity)
    env.process(arrival_process(env, srv))
    env.run(until=SIM_TIME)
    m.report()

def main():
    infinite_leaf()
    for i in range(1, 11):
        capacity_leaf(capacity=i, retries=1)

if __name__ == '__main__':
    main()
