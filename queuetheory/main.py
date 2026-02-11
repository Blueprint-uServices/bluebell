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
        service.submit(f"req-{i}")
        i += 1

def infinite_leaf():
    env = simpy.Environment()
    m = Metrics(name="G/G/inf")
    sampler = ExponentialSampler(mean=1.0)
    srv = GGInfiniteLeafService(env, sampler, m, 3.0)
    env.process(arrival_process(env, srv))
    env.run(until=SIM_TIME)
    m.report()

def capacity_leaf(capacity: int = 5):
    env = simpy.Environment()
    m = Metrics(name=f"G/G/c={capacity}")
    sampler = ExponentialSampler(mean=1.0)
    srv = GGCapacityLeafService(env, capacity, sampler, m, 2.0)
    env.process(arrival_process(env, srv))
    env.run(until=SIM_TIME)
    m.report()

def main():
    infinite_leaf()
    for i in range(1, 11):
        capacity_leaf(capacity=i)

if __name__ == '__main__':
    main()
