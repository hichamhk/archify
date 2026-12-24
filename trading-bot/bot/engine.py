import time

from .agents import Analyst, Buyer, RiskManager, Scout, Seller
from .broker import PaperBroker
from .models import Position, State
from .sources import SourceError

MAX_JUMP = 3  # a price this many times higher than the last must be seen twice


class Engine:
    def __init__(self, cfg, market, store, now, log=print):
        self.cfg, self.market, self.store, self.log = cfg, market, store, log
        self.broker = PaperBroker(cfg)
        self.scout, self.analyst = Scout(cfg, market), Analyst(cfg, market)
        self.buyer, self.seller, self.risk = Buyer(cfg), Seller(cfg), RiskManager(cfg)
        self.last_scout = float("-inf")
        cash = cfg.starting_cash
        self.state = store.load() or State(cash, cash, cash, now)

    def event(self, now, kind, **data):
        self.store.event({"t": round(now), "kind": kind, **data})
        if kind != "reject":
            stamp = time.strftime("%m-%d %H:%M:%S", time.gmtime(now))
            self.log(f"{stamp} {kind:<6} " + " ".join(f"{k}={v}" for k, v in data.items()))

    def equity(self):
        """What we would hold if everything were sold at the last seen prices."""
        return self.state.cash + sum(self.broker.sell(p.tokens, p.last_price, p.last_liquidity)
                                     for p in self.state.positions.values())

    def tick(self, now):
        st = self.state
        if st.day != int(now // 86400):
            st.day, st.day_pnl = int(now // 86400), 0
        self.manage(now)
        usd = self.buyer.smallest(st)
        self.risk.update_halt(st, usd)
        if now - self.last_scout >= self.cfg.scout_seconds and not self.risk.veto(st, usd, now):
            self.last_scout = now
            self.hunt(now)
        equity = self.equity()
        st.peak_equity = max(st.peak_equity, equity)
        st.max_drawdown = max(st.max_drawdown, 1 - equity / st.peak_equity)
        self.store.save(st)

    # --- selling -----------------------------------------------------------
    def manage(self, now):
        positions = self.state.positions
        if not positions:
            return
        try:
            snaps = self.market.snapshots(positions)
        except SourceError as e:
            self.event(now, "error", message=str(e))
            return  # outage: we know nothing, so do not guess
        for mint, p in list(positions.items()):
            s = snaps.get(mint)
            if s is None:
                p.missing_since = p.missing_since or now
                if now - p.missing_since >= self.cfg.missing_minutes * 60:
                    p.last_price = 0
                    self.sell(p, 1, "pool disappeared", now)
                continue
            p.missing_since = 0
            if s.price > p.last_price * MAX_JUMP and not (
                    p.pending_price and s.price > p.pending_price / MAX_JUMP):
                p.pending_price = s.price
                continue
            p.pending_price = 0
            p.last_price, p.last_liquidity = s.price, s.liquidity
            roi = self.broker.sell(p.tokens, s.price, s.liquidity) / p.cost - 1
            p.peak_roi = max(p.peak_roi, roi)
            fraction, reason = self.seller.decide(p, s, roi, now)
            if fraction:
                self.sell(p, fraction, reason, now)

    def sell(self, p, fraction, reason, now):
        st = self.state
        got = self.broker.sell(p.tokens * fraction, p.last_price, p.last_liquidity)
        cost = p.cost * fraction
        st.cash += got
        st.day_pnl += got - cost
        p.proceeds += got
        p.tokens -= p.tokens * fraction
        p.cost -= cost
        self.event(now, "sell", symbol=p.symbol, part=f"{fraction:.0%}",
                   usd=round(got, 2), pnl=f"{got / cost - 1:+.1%}", reason=reason)
        if fraction < 1:
            p.took_profit = True
        else:
            del st.positions[p.mint]
            st.cooldown = {m: t for m, t in st.cooldown.items() if t > now}
            st.cooldown[p.mint] = now + self.cfg.cooldown_hours * 3600
            self.store.trade({
                "mint": p.mint, "symbol": p.symbol, "opened": p.opened_at, "closed": now,
                "cost": p.initial_cost, "pnl": p.proceeds - p.initial_cost, "reason": reason})
        st.peak_book = max(st.peak_book, st.book)
        self.store.save(st)

    # --- buying ------------------------------------------------------------
    def hunt(self, now):
        st = self.state
        try:
            mints, errors = self.scout.candidates(st, now)
            for message in errors:
                self.event(now, "error", message=message)
            snaps = self.market.snapshots(mints) if mints else {}
        except SourceError as e:
            self.event(now, "error", message=str(e))
            return
        # Best score first, so limited slots go to the strongest candidates.
        deep = 0
        for s in sorted(snaps.values(), key=self.analyst.score, reverse=True):
            usd = self.buyer.size(st, s)
            if self.risk.veto(st, usd, now):
                continue  # a smaller position may still fit
            if self.analyst.passes(s, now):
                if deep >= self.cfg.max_deep_checks:
                    continue  # stays unmarked, so it is considered next cycle
                deep += 1
            self.scout.mark(s.mint, now)
            approved, score, reason = self.analyst.analyse(s, usd, now)
            if not approved:
                self.event(now, "reject", symbol=s.symbol, mint=s.mint, score=score, reason=reason)
                continue
            tokens = self.broker.buy(usd, s.price, s.liquidity)
            st.cash -= usd
            st.positions[s.mint] = Position(
                s.mint, s.symbol, now, s.price, s.liquidity, tokens, usd, usd,
                last_price=s.price, last_liquidity=s.liquidity)
            self.event(now, "buy", symbol=s.symbol, mint=s.mint, usd=usd, score=score)
            self.store.save(st)
