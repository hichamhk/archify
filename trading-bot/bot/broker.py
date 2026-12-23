"""Execution. A future live broker only has to provide the same buy/sell methods."""


class PaperBroker:
    """Fills against a constant-product pool, with fees and adverse slippage."""

    def __init__(self, cfg):
        self.cfg = cfg

    def buy(self, usd, price, liquidity):
        """Tokens received for `usd` (all costs included)."""
        spend = max(0.0, usd - self.cfg.network_fee_usd) * (1 - self.cfg.fee_pct)
        impact = 1 + spend / (liquidity / 2)
        return spend / (price * impact * (1 + self.cfg.latency_slippage_pct))

    def sell(self, tokens, price, liquidity):
        """USD received after all costs; never negative."""
        if price <= 0 or liquidity <= 0:
            return 0.0
        gross = tokens * price
        gross = gross / (1 + gross / (liquidity / 2)) * (1 - self.cfg.latency_slippage_pct)
        return max(0.0, gross * (1 - self.cfg.fee_pct) - self.cfg.network_fee_usd)
