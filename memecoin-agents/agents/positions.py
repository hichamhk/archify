"""Open positions, shared between the buyer and seller agents, persisted to disk."""
import json
import os
import time
from dataclasses import asdict, dataclass, field


@dataclass
class Position:
    mint: str
    symbol: str
    source: str                 # "new_token" or "copy:<wallet>"
    cost_sol: float
    tokens: float
    entry_price: float
    high_price: float
    opened_at: float = field(default_factory=time.time)
    tp_hit: int = 0
    realized_sol: float = 0.0

    def pnl_pct(self, price: float) -> float:
        return (price / self.entry_price - 1) * 100 if self.entry_price else 0.0


class PositionBook:
    def __init__(self, path="state/positions.json"):
        self.path = path
        self.open: dict[str, Position] = {}
        self.closed: list[dict] = []
        if os.path.exists(path):
            data = json.load(open(path))
            self.open = {m: Position(**p) for m, p in data.get("open", {}).items()}
            self.closed = data.get("closed", [])

    def save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(self.path, "w") as f:
            json.dump({"open": {m: asdict(p) for m, p in self.open.items()}, "closed": self.closed},
                      f, indent=2)
