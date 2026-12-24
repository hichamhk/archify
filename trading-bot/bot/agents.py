"""Scout finds, Analyst judges, Buyer sizes, Seller exits, RiskManager can veto any buy."""
from .sources import SourceError


class Scout:
    def __init__(self, cfg, market):
        self.cfg, self.market, self.checked = cfg, market, {}

    def candidates(self, state, now):
        mints, errors = self.market.discover()
        self.checked = {m: t for m, t in self.checked.items()
                        if now - t < self.cfg.recheck_minutes * 60}
        fresh = [m for m in mints if m not in self.checked and m not in state.positions
                 and state.cooldown.get(m, 0) <= now]
        return fresh, errors

    def mark(self, mint, now):
        self.checked[mint] = now


class Analyst:
    def __init__(self, cfg, market):
        self.cfg, self.market = cfg, market

    def screen(self, s, now):
        """Cheap checks. Returns a rejection reason or ''."""
        c = self.cfg
        age = (now - s.created_at) / 3600 if s.created_at else -1
        txns = s.buys_h1 + s.sells_h1
        min_liquidity = c.pump_min_liquidity_usd if s.is_pump else c.min_liquidity_usd
        min_age = c.pump_min_age_hours if s.is_pump else c.min_age_hours
        checks = [
            (c.universe == "pump" and not s.is_pump, "not a Pump.fun coin"),
            (s.liquidity < min_liquidity, "low liquidity"),
            (s.volume_h24 < c.min_volume_h24_usd, "low volume"),
            (not min_age <= age <= c.max_age_hours, "age out of range"),
            (txns < c.min_txns_h1, "too few trades"),
            (s.sells_h1 < 0.15 * txns, "almost no sells (possible honeypot)"),
            (s.volume_h1 < c.min_avg_trade_usd * txns, "tiny trades (possible fake volume)"),
            (s.fdv > c.max_fdv_to_liquidity * s.liquidity, "valuation far above liquidity"),
            (s.change_h6 < -c.max_h6_drop_pct, "crashing"),
            (s.change_h1 > c.max_h1_gain_pct, "already pumped"),
            (s.change_h1 <= 0 or s.change_m5 < -5, "no upward momentum"),
        ]
        return next((reason for failed, reason in checks if failed), "")

    def score(self, s):
        """0-100 heuristic. Unproven: paper results decide whether it has any value."""
        def scale(x, lo, hi):
            return max(0.0, min(1.0, (x - lo) / (hi - lo)))
        buy_share = s.buys_h1 / max(1, s.buys_h1 + s.sells_h1)
        surge = s.volume_h1 / max(1.0, s.volume_h24 / 24)
        return round(25 * scale(buy_share, .45, .65) + 25 * scale(surge, .5, 3)
                     + 25 * scale(s.change_h1, 0, 15) + 20 * scale(s.liquidity, 20_000, 250_000)
                     + 5 * s.has_social, 1)

    def passes(self, s, now):
        return not self.screen(s, now) and self.score(s) >= self.cfg.min_score

    def analyse(self, s, usd, now):
        """Returns (approved, score, reason)."""
        c = self.cfg
        reason = self.screen(s, now)
        if reason:
            return False, 0, reason
        score = self.score(s)
        if score < c.min_score:
            return False, score, "low score"
        try:
            safe = self.market.safety(s.mint)
            checks = [
                (safe.rugged, "flagged as rugged"),
                (safe.mint_authority, "supply can still be minted"),
                (safe.freeze_authority, "wallets can be frozen"),
                (bool(safe.dangers), "danger: " + ", ".join(safe.dangers)),
                (safe.top10_pct > c.max_top10_holders_pct, "holders too concentrated"),
            ]
            reason = next((r for failed, r in checks if failed), "")
            if not reason and c.require_sell_quote:
                impact = self.market.sell_impact_pct(s.mint, usd / s.price, safe.decimals)
                if impact > c.max_exit_impact_pct:
                    reason = "selling moves the price too much"
        except SourceError as e:
            reason = f"could not verify: {e}"
        return not reason, score, reason or "approved"


class RiskManager:
    """Keeps cash above the floor even if every open position goes to zero.

    Cash never drops below floor = (1 - max_loss) * peak book value, because a buy
    that would cross it is refused, and sells only ever add cash.
    """

    def __init__(self, cfg):
        self.cfg = cfg

    def floor(self, state):
        return state.peak_book * (1 - self.cfg.max_loss_pct)

    def veto(self, state, usd, now):
        c = self.cfg
        if state.halted:
            return state.halted
        if len(state.positions) >= c.max_open_positions:
            return "too many open positions"
        if state.day == int(now // 86400) and state.day_pnl <= -c.daily_loss_pct * state.peak_book:
            return "daily loss limit"
        if usd <= c.network_fee_usd or state.cash - usd < self.floor(state):
            return "would breach the portfolio loss limit"
        return ""

    def update_halt(self, state, usd):
        if not state.halted and not state.positions and state.cash - usd < self.floor(state):
            state.halted = "portfolio loss limit reached"


class Buyer:
    def __init__(self, cfg):
        self.cfg = cfg

    def size(self, state, s):
        pct = self.cfg.pump_position_pct if s.is_pump else self.cfg.position_pct
        return round(state.book * pct, 2)

    def smallest(self, state):
        pct = min(self.cfg.pump_position_pct, self.cfg.position_pct)
        return round(state.book * pct, 2)


class Seller:
    def __init__(self, cfg):
        self.cfg = cfg

    def decide(self, p, s, roi, now):
        """Returns (fraction to sell, reason). `roi` is net of all exit costs."""
        c = self.cfg
        if s.liquidity < p.entry_liquidity * (1 - c.liquidity_drop_pct):
            return 1, "liquidity leaving"
        if roi <= -c.stop_loss_pct:
            return 1, "stop loss"
        if p.peak_roi >= c.trail_start_pct and 1 + roi <= (1 + p.peak_roi) * (1 - c.trail_pct):
            return 1, "trailing stop"
        if now - p.opened_at >= c.max_hold_hours * 3600:
            return 1, "held too long"
        if roi >= c.take_profit_pct and not p.took_profit:
            return c.take_profit_fraction, "take profit"
        return 0, ""
