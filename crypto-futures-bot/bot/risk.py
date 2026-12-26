"""Position sizing and account-level risk guards."""
from datetime import datetime, timezone


class RiskManager:
    def __init__(self, cfg: dict):
        self.c = cfg
        self.day = None
        self.day_start_equity = None
        self.halted = False

    def size(self, equity: float, entry: float, stop: float) -> float:
        """Quantity so that hitting the stop loses ~risk_per_trade_pct of equity,
        capped so margin used <= max_position_pct of equity."""
        per_unit_risk = abs(entry - stop)
        if per_unit_risk <= 0 or equity <= 0:
            return 0.0
        qty = equity * self.c["risk_per_trade_pct"] / 100 / per_unit_risk
        max_notional = equity * self.c["max_position_pct"] / 100 * self.c["leverage"]
        return max(0.0, min(qty, max_notional / entry))

    def update_day(self, equity: float, now: datetime | None = None) -> None:
        today = (now or datetime.now(timezone.utc)).date()
        if today != self.day:
            self.day, self.day_start_equity, self.halted = today, equity, False

    def can_open(self, equity: float, open_positions: int, now: datetime | None = None) -> tuple[bool, str]:
        self.update_day(equity, now)
        loss_pct = (self.day_start_equity - equity) / self.day_start_equity * 100 if self.day_start_equity else 0
        if loss_pct >= self.c["daily_loss_limit_pct"]:
            self.halted = True
        if self.halted:
            return False, f"daily loss limit hit ({loss_pct:.2f}%)"
        if open_positions >= self.c["max_open_positions"]:
            return False, "max open positions reached"
        return True, "ok"
