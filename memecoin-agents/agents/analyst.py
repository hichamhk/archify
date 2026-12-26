"""AnalystAgent: "reads" a coin — volume, buyers, buy/sell pressure, dev and whale holdings —
and turns it into hard safety checks plus a 0-100 score."""
from dataclasses import dataclass, field

from .common import TokenStats


@dataclass
class Verdict:
    ok: bool
    score: float
    reasons: list = field(default_factory=list)

    def text(self):
        return f"score={self.score:.0f} " + "; ".join(self.reasons)


class AnalystAgent:
    def __init__(self, cfg: dict):
        self.c = cfg["analyst"]

    def evaluate(self, t: TokenStats, narrative_bonus: float = 0.0, copy_bonus: float = 0.0,
                 relaxed: bool = False) -> Verdict:
        """relaxed=True for copy trades: a proven wallet bought, so volume rules are softer,
        but anti-rug rules (dev / whale / mcap) still apply."""
        c, fails, notes = self.c, [], []
        dev_pct = t.pct_held_by(t.creator)
        top_pct = t.top_holder_pct(exclude=(t.creator,))
        ratio = t.buy_volume_sol / t.sell_volume_sol if t.sell_volume_sol else float("inf")

        if c["reject_if_dev_sold"] and t.dev_sold:
            fails.append("dev sold")
        if dev_pct > c["max_dev_hold_pct"]:
            fails.append(f"dev holds {dev_pct:.1f}%")
        if top_pct > c["max_top_buyer_pct"]:
            fails.append(f"whale holds {top_pct:.1f}%")
        if not (c["min_mcap_sol"] <= t.market_cap_sol <= c["max_mcap_sol"]):
            fails.append(f"mcap {t.market_cap_sol:.0f} SOL out of range")
        if not relaxed:
            if t.volume_sol < c["min_volume_sol"]:
                fails.append(f"volume {t.volume_sol:.1f} SOL too low")
            if len(t.buyers) < c["min_unique_buyers"]:
                fails.append(f"only {len(t.buyers)} buyers")
            if ratio < c["min_buy_sell_ratio"]:
                fails.append(f"buy/sell {ratio:.2f} too low")

        # score: 4 market components (max 85) + bonuses
        vol = min(1.0, t.volume_sol / (c["min_volume_sol"] * 3)) * 25
        buyers = min(1.0, len(t.buyers) / (c["min_unique_buyers"] * 3)) * 25
        pressure = min(1.0, (min(ratio, 4) - 1) / 3) * 20 if ratio > 1 else 0
        progress = 15 if 10 <= t.bonding_progress_pct <= 70 else 5
        score = max(0.0, min(100.0, vol + buyers + pressure + progress + narrative_bonus + copy_bonus))
        notes.append(f"vol={t.volume_sol:.1f}SOL buyers={len(t.buyers)} b/s={ratio:.2f} "
                     f"mcap={t.market_cap_sol:.0f}SOL curve={t.bonding_progress_pct:.0f}% dev={dev_pct:.1f}%")
        # copy trades are judged mostly on the wallet's record: we only see trades after it bought
        min_score = c.get("min_score_copy", 40) if relaxed else c["min_score"]
        if score < min_score:
            fails.append(f"score {score:.0f} < {min_score}")
        return Verdict(ok=not fails, score=score, reasons=fails or notes)
