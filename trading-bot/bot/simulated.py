"""Invented market for offline testing. Its results say nothing about real profit."""
import random

from .models import Safety, Snapshot


class SimulatedMarket:
    def __init__(self, seed=1, rug_rate=0.0004, size=40):
        self.rng, self.rug_rate, self.size = random.Random(seed), rug_rate, size
        self.coins, self.n, self.now = {}, 0, 0.0

    def advance(self, now):
        self.now = now
        while len(self.coins) < self.size:
            self.n += 1
            mint = f"SIM{self.n}"
            self.coins[mint] = Snapshot(
                mint, mint, 10 ** self.rng.uniform(-6, -2), self.rng.uniform(4e4, 4e5),
                volume_h24=1e6, volume_h1=self.rng.uniform(3e4, 2e5),
                created_at=now - self.rng.uniform(3, 100) * 3600)
        for mint, s in list(self.coins.items()):
            if self.rng.random() < self.rug_rate:
                if self.rng.random() < .5:
                    del self.coins[mint]
                    continue
                s.price *= .02
                s.liquidity *= .02
            s.price *= max(.5, 1 + self.rng.gauss(0, .012))
            s.change_h1, s.change_m5 = self.rng.uniform(-20, 40), self.rng.uniform(-4, 6)
            s.buys_h1, s.sells_h1 = self.rng.randint(50, 300), self.rng.randint(50, 200)

    def discover(self):
        return list(self.coins), []

    def snapshots(self, mints):
        return {m: self.coins[m] for m in mints if m in self.coins}

    def safety(self, mint):
        return Safety(6, False, False, False, 15)

    def sell_impact_pct(self, mint, tokens, decimals):
        return .1
