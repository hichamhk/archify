"""BuyerAgent: executes approved buys and opens positions."""
import logging

from .common import notify
from .positions import Position, PositionBook

log = logging.getLogger("agents.buyer")


class BuyerAgent:
    def __init__(self, cfg, executor, book: PositionBook, risk, mode: str):
        self.cfg, self.ex, self.book, self.risk, self.mode = cfg, executor, book, risk, mode

    async def buy(self, token, source: str, why: str) -> Position | None:
        balance = await self.ex.get_balance()
        ok, reason = self.risk.approve(token.mint, len(self.book.open), balance)
        if not ok:
            log.info("risk blocked %s: %s", token.symbol or token.mint[:6], reason)
            return None
        sol = self.cfg["risk"]["buy_sol"]
        try:
            fill = await self.ex.buy(token, sol)
        except Exception as e:
            await notify(f"[{self.mode}] ❌ buy failed {token.symbol}: {e}")
            return None
        self.risk.bought.add(token.mint)
        entry = sol / fill["tokens"] if fill["tokens"] else token.price
        pos = Position(mint=token.mint, symbol=token.symbol or token.mint[:6], source=source,
                       cost_sol=sol, tokens=fill["tokens"], entry_price=entry, high_price=entry)
        self.book.open[token.mint] = pos
        self.book.save()
        await notify(f"[{self.mode}] 🟢 BUY {pos.symbol} {sol} SOL | {source} | {why}\n"
                     f"https://pump.fun/coin/{token.mint}")
        return pos
