"""All tunable settings. Override any of them in config.json."""
import json
from dataclasses import dataclass, fields


@dataclass(frozen=True)
class Config:
    mode: str = "paper"
    data_dir: str = "data"
    starting_cash: float = 1000.0
    poll_seconds: float = 15
    scout_seconds: float = 120

    universe: str = "all"            # "all", or "pump" for Pump.fun coins only

    # Risk limits: no agent can bypass these.
    position_pct: float = 0.02
    pump_position_pct: float = 0.01  # Pump.fun coins are riskier, so half size
    max_open_positions: int = 4
    max_loss_pct: float = 0.15       # whole portfolio
    daily_loss_pct: float = 0.05     # booked losses per UTC day
    cooldown_hours: float = 24       # before re-buying the same token

    # Seller
    stop_loss_pct: float = 0.50
    take_profit_pct: float = 0.30
    take_profit_fraction: float = 0.5
    trail_start_pct: float = 0.15
    trail_pct: float = 0.12
    max_hold_hours: float = 12
    liquidity_drop_pct: float = 0.30
    missing_minutes: float = 10      # unpriced this long => written off at zero

    # Analyst
    min_liquidity_usd: float = 50_000
    min_volume_h24_usd: float = 100_000
    min_age_hours: float = 6
    max_age_hours: float = 24 * 30
    pump_min_liquidity_usd: float = 25_000
    pump_min_age_hours: float = 1
    min_txns_h1: int = 60
    max_h1_gain_pct: float = 60
    max_h6_drop_pct: float = 30
    min_avg_trade_usd: float = 10    # tiny average trades suggest bot-made volume
    max_fdv_to_liquidity: float = 40
    max_top10_holders_pct: float = 30
    max_exit_impact_pct: float = 3
    min_score: float = 60
    recheck_minutes: float = 15
    max_deep_checks: int = 5         # safety lookups per scout cycle
    require_sell_quote: bool = True

    # Simulated execution costs
    fee_pct: float = 0.01            # swap plus platform fee, each side
    latency_slippage_pct: float = 0.01
    network_fee_usd: float = 0.10

    wallets_file: str = "wallets.json"
    rpc_url: str = "https://api.mainnet-beta.solana.com"  # or env SOLANA_RPC_URL
    rpc_pause_seconds: float = 0.3

    jupiter_url: str = "https://lite-api.jup.ag/swap/v1"

    def __post_init__(self):
        if self.mode != "paper":
            raise ValueError("Only mode='paper' exists; live trading is not implemented.")
        if self.universe not in ("all", "pump"):
            raise ValueError("universe must be 'all' or 'pump'")
        for name in ("position_pct", "pump_position_pct", "max_loss_pct", "daily_loss_pct", "stop_loss_pct",
                     "take_profit_fraction", "trail_pct", "liquidity_drop_pct"):
            if not 0 < getattr(self, name) < 1:
                raise ValueError(f"{name} must be a fraction between 0 and 1 (0.10 = 10%)")
        for name in ("starting_cash", "poll_seconds", "max_open_positions"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        for name in ("fee_pct", "latency_slippage_pct"):
            if not 0 <= getattr(self, name) < 1:
                raise ValueError(f"{name} must be between 0 and 1")
        if self.network_fee_usd < 0:
            raise ValueError("network_fee_usd cannot be negative")


def load(path=None):
    if not path:
        return Config()
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    unknown = set(raw) - {f.name for f in fields(Config)}
    if unknown:
        raise ValueError(f"Unknown settings: {sorted(unknown)}")
    return Config(**raw)
