import random
import math

class ServiceTimeSampler:
    def __init__(self) -> None:
        pass

    def sample(self) -> float:
        raise NotImplementedError("ServiceTimeSampler is the base class")

class LogNormSampler(ServiceTimeSampler):
    def __init__(self, mean: float, cv: float) -> None:
        sigma2 = math.log(1 + cv ** 2)
        self.sigma = math.sqrt(sigma2)
        self.mu = math.log(mean) - sigma2 / 2

    def sample(self) -> float:
        return random.lognormvariate(self.mu, self.sigma)

class ExponentialSampler(ServiceTimeSampler):
    def __init__(self, mean: float) -> None:
        self.mean = mean

    def sample(self) -> float:
        return random.expovariate(1.0 / self.mean)
        