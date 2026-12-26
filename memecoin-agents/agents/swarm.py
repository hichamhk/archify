"""The Swarm wires the agents together:

  MarketFeed ──► Analyst (volume, holders, safety) ──► Narrative ──► Risk ──► Buyer
       │                                                                        │
       ├──► CopyTrader (followed wallets) ─────────────────────────────┘        │
       └──► Seller (TP / SL / trailing / dev sold / copied wallet sold) ◄───────┘
"""
import asyncio
import logging
import time

from .analyst import AnalystAgent
from .buyer import BuyerAgent
from .common import Bus, TokenStats, notify
from .copy_trader import CopyTradeAgent
from .executor import LiveExecutor, PaperExecutor
from .market_feed import MarketFeedAgent
from .narrative import NarrativeAgent
from .positions import PositionBook
from .risk import RiskAgent
from .seller import SellerAgent

log = logging.getLogger("agents.swarm")


class Swarm:
    def __init__(self, cfg: dict, executor=None, book: PositionBook | None = None):
        self.cfg, self.mode = cfg, cfg["mode"]
        self.bus = Bus()
        self.ex = executor or (LiveExecutor(cfg) if self.mode == "live" else PaperExecutor(cfg))
        self.book = book or PositionBook()
        self.tokens: dict[str, TokenStats] = {}
        self.pending: set[str] = set()
        self.analyst = AnalystAgent(cfg)
        self.narrative = NarrativeAgent(cfg)
        self.copy = CopyTradeAgent(cfg)
        self.risk = RiskAgent(cfg)
        self.risk.bought.update(self.book.open)
        self.buyer = BuyerAgent(cfg, self.ex, self.book, self.risk, self.mode)
        self.seller = SellerAgent(cfg, self.ex, self.book, self.risk, self.mode)
        self.feed = MarketFeedAgent(self.bus, cfg, own_wallet=self.ex.public_key)
        self.q_new = self.bus.subscribe("token.new")
        self.q_trade = self.bus.subscribe("token.trade")
        self.q_wallet = self.bus.subscribe("wallet.trade")
        self.q_own = self.bus.subscribe("own.trade")

    # ---------- helpers ----------
    def _stats(self, mint: str) -> TokenStats:
        if mint not in self.tokens:
            self.tokens[mint] = TokenStats(mint=mint)
        return self.tokens[mint]

    def _watch(self, mint):
        self.bus.publish("feed.cmd", {"watch": mint})

    def _unwatch(self, mint):
        if mint not in self.book.open:
            self.bus.publish("feed.cmd", {"unwatch": mint})
            self.tokens.pop(mint, None)

    async def evaluate(self, mint: str, source: str, delay: float, copy_wallet: str | None = None):
        """Wait while trades accumulate, then let the analyst + narrative agents judge the coin."""
        try:
            await asyncio.sleep(delay)
            t = self.tokens.get(mint)
            if t is None or mint in self.book.open:
                return
            nar = await self.narrative.analyze(t)
            ncfg = self.cfg["narrative"]
            if ncfg["require_socials"] and not nar.has_socials:
                log.info("skip %s: no socials", t.symbol or mint[:6])
                return self._unwatch(mint)
            copy_bonus = self.copy.bonus(copy_wallet) if copy_wallet else 0.0
            v = self.analyst.evaluate(t, narrative_bonus=nar.bonus(ncfg["bonus_points"]),
                                      copy_bonus=copy_bonus, relaxed=copy_wallet is not None)
            label = t.symbol or mint[:6]
            if not v.ok:
                log.info("skip %s [%s]: %s", label, source, v.text())
                return self._unwatch(mint)
            why = f"{v.text()} | narrative: {nar.summary()}"
            if await self.buyer.buy(t, source, why) is None:
                self._unwatch(mint)
        finally:
            self.pending.discard(mint)

    # ---------- agent loops ----------
    async def on_new_tokens(self):
        a = self.cfg["analyst"]
        pools = set(self.cfg["sources"].get("pools", ["pump"]))
        while True:
            ev = await self.q_new.get()
            # free pre-filters BEFORE subscribing to the coin's trades (trade streams are billed)
            if ev.get("pool", "pump") not in pools:
                continue
            dev_pct = float(ev.get("initialBuy") or 0) / 1e9 * 100
            if dev_pct > a["max_dev_hold_pct"]:
                log.debug("skip %s: dev bought %.1f%% at launch", ev.get("symbol"), dev_pct)
                continue
            if len(self.pending) >= a.get("max_watched", 20):
                log.debug("skip %s: already watching %d coins", ev.get("symbol"), len(self.pending))
                continue
            t = self._stats(ev["mint"])
            t.name, t.symbol, t.uri = ev.get("name", ""), ev.get("symbol", ""), ev.get("uri", "")
            t.apply(ev)
            self._watch(ev["mint"])
            self.pending.add(ev["mint"])
            asyncio.create_task(self.evaluate(ev["mint"], "new_token", a["observe_seconds"]))

    async def on_trades(self):
        while True:
            ev = await self.q_trade.get()
            t = self.tokens.get(ev["mint"])
            if t is None:
                continue
            t.apply(ev)
            await self.seller.check(t)

    async def on_wallet_trades(self):
        while True:
            ev = await self.q_wallet.get()
            self.copy.record(ev)
            mint, wallet = ev["mint"], ev["traderPublicKey"]
            pos = self.book.open.get(mint)
            if ev["txType"] == "sell" and pos and pos.source == f"copy:{wallet}" and self.cfg["copy"]["follow_sells"]:
                t = self._stats(mint)
                t.apply(ev)
                await self.seller.sell(pos, t, 100, f"copied wallet {wallet[:6]}… sold")
                continue
            ok, why = self.copy.wants_copy(ev)
            if not ok or mint in self.pending or mint in self.book.open:
                if ev["txType"] == "buy" and not ok:
                    log.info("not copying %s… on %s…: %s", wallet[:6], mint[:6], why)
                continue
            t = self._stats(mint)
            t.apply(ev)
            self._watch(mint)
            self.pending.add(mint)
            await notify(f"👀 followed wallet {wallet[:6]}… bought {mint[:6]}… "
                         f"({float(ev.get('solAmount', 0)):.2f} SOL) — analysing")
            asyncio.create_task(self.evaluate(mint, f"copy:{wallet}", 3, copy_wallet=wallet))

    async def on_own_trades(self):
        """Live mode: correct our token balance with the real on-chain fill."""
        while True:
            ev = await self.q_own.get()
            pos = self.book.open.get(ev["mint"])
            if pos and "newTokenBalance" in ev:
                pos.tokens = float(ev["newTokenBalance"])
                if ev["txType"] == "buy" and float(ev.get("tokenAmount") or 0):
                    pos.entry_price = pos.cost_sol / float(ev["tokenAmount"])
                self.book.save()

    async def timer(self):
        """Exits that do not need a new trade (max hold time) + periodic status."""
        last_status = 0
        while True:
            await asyncio.sleep(5)
            for mint in list(self.book.open):
                t = self.tokens.get(mint)
                if t is None:
                    t = self._stats(mint)
                    self._watch(mint)
                await self.seller.check(t)
            if time.time() - last_status > 300:
                last_status = time.time()
                bal = await self.ex.get_balance()
                closed = self.book.closed
                pnl = sum(c["pnl_sol"] for c in closed)
                wins = sum(1 for c in closed if c["pnl_sol"] > 0)
                log.info("STATUS balance=%.3f SOL open=%d closed=%d wins=%d total_pnl=%+.4f SOL today=%+.4f",
                         bal, len(self.book.open), len(closed), wins, pnl, self.risk.day_pnl)

    async def run(self):
        await notify(f"🤖 memecoin swarm started in {self.mode.upper()} mode "
                     f"(copying {len(self.cfg['copy']['wallets'])} wallets)")
        for mint in self.book.open:
            self._watch(mint)
        await asyncio.gather(self.feed.run(), self.on_new_tokens(), self.on_trades(),
                             self.on_wallet_trades(), self.on_own_trades(), self.timer())
