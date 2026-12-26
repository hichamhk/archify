"""RiskAgent: the last gate before any buy. It can only say no."""
import os
from datetime import datetime, timezone


class RiskAgent:
    def __init__(self, cfg: dict):
        self.c = cfg["risk"]
        self.day = None
        self.day_pnl = 0.0
        self.bought: set[str] = set()

    def _roll_day(self):
        today = datetime.now(timezone.utc).date()
        if today != self.day:
            self.day, self.day_pnl = today, 0.0

    def record_close(self, pnl_sol: float):
        self._roll_day()
        self.day_pnl += pnl_sol

    def approve(self, mint: str, open_positions: int, balance_sol: float) -> tuple[bool, str]:
        self._roll_day()
        if os.path.exists("STOP"):
            return False, "STOP file present (kill switch)"
        if -self.day_pnl >= self.c["daily_loss_limit_sol"]:
            return False, f"daily loss limit hit ({self.day_pnl:+.3f} SOL)"
        if open_positions >= self.c["max_open_positions"]:
            return False, "max open positions"
        if self.c["no_rebuy"] and mint in self.bought:
            return False, "already traded this coin"
        if balance_sol - self.c["buy_sol"] < self.c["min_reserve_sol"]:
            return False, f"balance too low ({balance_sol:.3f} SOL)"
        return True, "ok"
