from dataclasses import dataclass, field


@dataclass
class Snapshot:
    """Market state of one token, taken from its deepest trusted pool."""
    mint: str
    symbol: str
    price: float
    liquidity: float
    volume_h24: float = 0
    volume_h1: float = 0
    buys_h1: int = 0
    sells_h1: int = 0
    change_h1: float = 0
    change_m5: float = 0
    created_at: float = 0
    change_h6: float = 0
    fdv: float = 0
    is_pump: bool = False
    has_social: bool = False


@dataclass
class Safety:
    decimals: int
    mint_authority: bool
    freeze_authority: bool
    rugged: bool
    top10_pct: float
    dangers: list = field(default_factory=list)


@dataclass
class Position:
    mint: str
    symbol: str
    opened_at: float
    entry_price: float
    entry_liquidity: float
    tokens: float
    initial_cost: float
    cost: float              # cost basis of the tokens still held
    proceeds: float = 0
    peak_roi: float = 0
    took_profit: bool = False
    last_price: float = 0
    last_liquidity: float = 0
    missing_since: float = 0
    pending_price: float = 0  # large jump waiting for confirmation


@dataclass
class State:
    cash: float
    peak_book: float
    peak_equity: float
    started_at: float
    max_drawdown: float = 0
    halted: str = ""
    day: int = 0
    day_pnl: float = 0
    positions: dict = field(default_factory=dict)
    cooldown: dict = field(default_factory=dict)  # mint -> do not re-buy before

    @property
    def book(self):
        """Cash plus the cost basis of open positions (no unrealised gains)."""
        return self.cash + sum(p.cost for p in self.positions.values())
