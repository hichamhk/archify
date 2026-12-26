"""Shared pieces: event bus, per-token market state, notifications."""
import asyncio
import logging
import os
import time
from collections import defaultdict
from dataclasses import dataclass, field

import httpx

log = logging.getLogger("agents")

TOTAL_SUPPLY = 1_000_000_000          # every pump.fun token has 1B supply
INITIAL_VIRTUAL_TOKENS = 1_073_000_000
TOKENS_FOR_SALE = 793_100_000         # tokens sold through the bonding curve before migration


class Bus:
    """Tiny pub/sub so agents stay decoupled: each subscriber gets its own queue."""

    def __init__(self):
        self._subs = defaultdict(list)

    def subscribe(self, topic: str) -> asyncio.Queue:
        q = asyncio.Queue()
        self._subs[topic].append(q)
        return q

    def publish(self, topic: str, payload) -> None:
        for q in self._subs[topic]:
            q.put_nowait(payload)


@dataclass
class TokenStats:
    """Everything the agents know about one coin, built from the live trade stream."""
    mint: str
    name: str = ""
    symbol: str = ""
    uri: str = ""
    creator: str = ""
    created_at: float = field(default_factory=time.time)
    v_sol: float = 0.0
    v_tokens: float = 0.0
    market_cap_sol: float = 0.0
    buy_volume_sol: float = 0.0
    sell_volume_sol: float = 0.0
    trades: int = 0
    buyers: set = field(default_factory=set)
    sellers: set = field(default_factory=set)
    holdings: dict = field(default_factory=dict)   # wallet -> tokens (from observed trades)
    dev_sold: bool = False
    high_price: float = 0.0

    @property
    def price(self) -> float:
        """SOL per token from the bonding curve's virtual reserves."""
        return self.v_sol / self.v_tokens if self.v_tokens else 0.0

    @property
    def volume_sol(self) -> float:
        return self.buy_volume_sol + self.sell_volume_sol

    @property
    def bonding_progress_pct(self) -> float:
        if not self.v_tokens:
            return 0.0
        return max(0.0, min(100.0, (INITIAL_VIRTUAL_TOKENS - self.v_tokens) / TOKENS_FOR_SALE * 100))

    def pct_held_by(self, wallet: str) -> float:
        return self.holdings.get(wallet, 0.0) / TOTAL_SUPPLY * 100

    def top_holder_pct(self, exclude: tuple = ()) -> float:
        vals = [v for w, v in self.holdings.items() if w not in exclude]
        return max(vals, default=0.0) / TOTAL_SUPPLY * 100

    def apply(self, ev: dict) -> None:
        """Update from a PumpPortal create/buy/sell message."""
        if ev.get("vSolInBondingCurve"):
            self.v_sol = float(ev["vSolInBondingCurve"])
            self.v_tokens = float(ev["vTokensInBondingCurve"])
        if ev.get("marketCapSol"):
            self.market_cap_sol = float(ev["marketCapSol"])
        self.high_price = max(self.high_price, self.price)
        tx, who = ev.get("txType"), ev.get("traderPublicKey", "")
        sol, tokens = float(ev.get("solAmount") or 0), float(ev.get("tokenAmount") or ev.get("initialBuy") or 0)
        if "newTokenBalance" in ev:
            self.holdings[who] = float(ev["newTokenBalance"])
        if tx == "create":
            self.creator = who
            self.holdings[who] = tokens
        elif tx == "buy":
            self.trades += 1
            self.buy_volume_sol += sol
            self.buyers.add(who)
            if "newTokenBalance" not in ev:
                self.holdings[who] = self.holdings.get(who, 0) + tokens
        elif tx == "sell":
            self.trades += 1
            self.sell_volume_sol += sol
            self.sellers.add(who)
            if "newTokenBalance" not in ev:
                self.holdings[who] = max(0.0, self.holdings.get(who, 0) - tokens)
            if who == self.creator:
                self.dev_sold = True


async def notify(msg: str) -> None:
    log.info(msg)
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if token and chat:
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                await c.post(f"https://api.telegram.org/bot{token}/sendMessage",
                             json={"chat_id": chat, "text": msg})
        except Exception as e:
            log.warning("telegram failed: %s", e)
