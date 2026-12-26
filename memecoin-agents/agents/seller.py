"""SellerAgent: watches every open position and decides when to take profit or cut losses."""
import logging
import time

from .common import notify
from .positions import PositionBook

log = logging.getLogger("agents.seller")


class SellerAgent:
    def __init__(self, cfg, executor, book: PositionBook, risk, mode: str):
        self.c, self.ex, self.book, self.risk, self.mode = cfg["exit"], executor, book, risk, mode
        self.busy: set[str] = set()

    def decide(self, pos, token, now=None) -> tuple[float, str] | None:
        """Return (percent_of_position_to_sell, reason) or None."""
        now = now or time.time()
        price = token.price
        if not price:
            return None
        pos.high_price = max(pos.high_price, price)
        pnl = pos.pnl_pct(price)
        if self.c["sell_if_dev_sells"] and token.dev_sold:
            return 100, "dev sold"
        if pnl <= -self.c["stop_loss_pct"]:
            return 100, f"stop loss {pnl:.0f}%"
        if pos.high_price >= pos.entry_price * 1.5:          # trailing stop is armed after +50%
            drop = (1 - price / pos.high_price) * 100
            if drop >= self.c["trailing_stop_pct"]:
                return 100, f"trailing stop (-{drop:.0f}% from top, pnl {pnl:+.0f}%)"
        levels, sizes = self.c["take_profit_pct"], self.c["take_profit_sell_pct"]
        if pos.tp_hit < len(levels) and pnl >= levels[pos.tp_hit]:
            return sizes[pos.tp_hit], f"take profit #{pos.tp_hit + 1} at {pnl:+.0f}%"
        if (now - pos.opened_at) / 60 >= self.c["max_hold_minutes"]:
            return 100, f"max hold time (pnl {pnl:+.0f}%)"
        return None

    async def sell(self, pos, token, pct: float, reason: str):
        if pos.mint in self.busy:
            return
        self.busy.add(pos.mint)
        try:
            tokens = pos.tokens * pct / 100
            fill = await self.ex.sell(token, tokens, pct)
            pos.tokens -= tokens
            pos.realized_sol += fill["sol"]
            if reason.startswith("take profit"):
                pos.tp_hit += 1
            if pct >= 100 or pos.tokens <= 1:
                pnl = pos.realized_sol - pos.cost_sol
                self.risk.record_close(pnl)
                self.book.closed.append({"mint": pos.mint, "symbol": pos.symbol, "source": pos.source,
                                         "pnl_sol": pnl, "reason": reason, "closed_at": time.time()})
                del self.book.open[pos.mint]
                await notify(f"[{self.mode}] 🔴 SELL ALL {pos.symbol} | {reason} | PnL {pnl:+.4f} SOL")
            else:
                await notify(f"[{self.mode}] 🟡 SELL {pct:.0f}% {pos.symbol} | {reason} | +{fill['sol']:.4f} SOL")
            self.book.save()
        except Exception as e:
            await notify(f"[{self.mode}] ❌ sell failed {pos.symbol}: {e}")
        finally:
            self.busy.discard(pos.mint)

    async def check(self, token):
        pos = self.book.open.get(token.mint)
        if pos:
            d = self.decide(pos, token)
            if d:
                await self.sell(pos, token, *d)
