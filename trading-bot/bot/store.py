import json
import os
from dataclasses import asdict

from .models import Position, State


class Store:
    def __init__(self, directory):
        self.dir = directory
        self.state_path = os.path.join(directory, "state.json")
        self.trades_path = os.path.join(directory, "trades.jsonl")
        self.events_path = os.path.join(directory, "events.jsonl")

    def load(self):
        try:
            with open(self.state_path, encoding="utf-8") as f:
                raw = json.load(f)
        except FileNotFoundError:
            return None
        raw["positions"] = {m: Position(**p) for m, p in raw["positions"].items()}
        return State(**raw)

    def save(self, state):
        os.makedirs(self.dir, exist_ok=True)
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(asdict(state), f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.state_path)

    def _append(self, path, row):
        os.makedirs(self.dir, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def trade(self, row):
        self._append(self.trades_path, row)

    def event(self, row):
        self._append(self.events_path, row)

    def trades(self):
        try:
            with open(self.trades_path, encoding="utf-8") as f:
                return [json.loads(line) for line in f if line.strip()]
        except FileNotFoundError:
            return []
