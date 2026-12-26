"""CopyTradeAgent: follows chosen wallets and keeps a live scorecard of each one.

A wallet that keeps losing gets paused automatically, so only wallets that are actually
successful keep being copied."""
import logging
from dataclasses import dataclass, field

log = logging.getLogger("agents.copy")


@dataclass
class WalletScore:
    wins: int = 0
    losses: int = 0
    loss_streak: int = 0
    pnl_sol: float = 0.0
    open: dict = field(default_factory=dict)    # mint -> [sol_spent, sol_received]

    @property
    def trades(self):
        return self.wins + self.losses

    @property
    def win_rate(self):
        return self.wins / self.trades * 100 if self.trades else 0.0


class CopyTradeAgent:
    def __init__(self, cfg: dict):
        self.c = cfg["copy"]
        self.scores = {w: WalletScore() for w in self.c["wallets"]}

    def is_active(self, wallet: str) -> tuple[bool, str]:
        s = self.scores.get(wallet)
        if s is None:
            return False, "not followed"
        if s.loss_streak >= self.c["pause_after_losses"]:
            return False, f"paused: {s.loss_streak} losses in a row"
        if s.trades >= 5 and s.win_rate < self.c["min_win_rate_pct"]:
            return False, f"paused: win rate {s.win_rate:.0f}%"
        return True, "ok"

    def bonus(self, wallet: str) -> float:
        """Up to 30 score points, more for wallets with a proven record."""
        s = self.scores.get(wallet)
        if not s or s.trades < 3:
            return 15.0
        return 30.0 * min(1.0, s.win_rate / 70)

    def record(self, ev: dict) -> None:
        """Track each followed wallet's round trips from its own trades."""
        w, mint, sol = ev["traderPublicKey"], ev["mint"], float(ev.get("solAmount") or 0)
        s = self.scores.get(w)
        if s is None:
            return
        pos = s.open.setdefault(mint, [0.0, 0.0])
        if ev["txType"] == "buy":
            pos[0] += sol
        else:
            pos[1] += sol
            if float(ev.get("newTokenBalance", 1)) <= 0:      # fully exited -> trade closed
                pnl = pos[1] - pos[0]
                del s.open[mint]
                s.pnl_sol += pnl
                if pnl > 0:
                    s.wins, s.loss_streak = s.wins + 1, 0
                else:
                    s.losses, s.loss_streak = s.losses + 1, s.loss_streak + 1
                log.info("wallet %s… closed %s… pnl=%+.3f SOL (win rate %.0f%%, %d trades)",
                         w[:6], mint[:6], pnl, s.win_rate, s.trades)

    def wants_copy(self, ev: dict) -> tuple[bool, str]:
        if ev["txType"] != "buy":
            return False, "not a buy"
        if float(ev.get("solAmount") or 0) < self.c["min_wallet_buy_sol"]:
            return False, "buy too small"
        return self.is_active(ev["traderPublicKey"])
