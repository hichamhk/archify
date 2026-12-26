"""Main trading loop (paper / demo / live)."""
import logging
import time

from .exchange import LiveBroker, PaperBroker, fetch_ohlcv, make_exchange
from .notifier import notify
from .risk import RiskManager
from .strategy import EmaTrendStrategy

log = logging.getLogger("bot")


class Trader:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.mode = cfg["mode"]
        self.ex = make_exchange(cfg["exchange"], self.mode)
        self.strat = EmaTrendStrategy(cfg["strategy"])
        self.risk = RiskManager(cfg["risk"])
        r = cfg["risk"]
        if self.mode == "paper":
            self.broker = PaperBroker(cfg["paper"]["starting_balance"], r["fee_pct"], r["leverage"])
        else:
            self.broker = LiveBroker(self.ex, r["leverage"], r["margin_mode"])
        self.last_candle = {}

    def step(self):
        symbols, tf = self.cfg["symbols"], self.cfg["timeframe"]
        prices = {s: float(self.ex.fetch_ticker(s)["last"]) for s in symbols}

        # 1) manage exits
        if isinstance(self.broker, PaperBroker):
            for s in symbols:
                res = self.broker.check_exits(s, prices[s], prices[s])
                if res:
                    px, reason, pnl = res
                    notify(f"[{self.mode}] CLOSE {s} @ {px:.4f} ({reason}) PnL={pnl:+.2f} USDT")
        positions = self.broker.positions()
        if isinstance(self.broker, LiveBroker):
            self.broker.cleanup_orphan_orders(set(positions), symbols)

        equity = self.broker.equity(prices)

        # 2) look for entries on each newly-closed candle
        for s in symbols:
            df = fetch_ohlcv(self.ex, s, tf, limit=self.strat.warmup + 100)
            df = df.iloc[:-1]                      # drop the candle still forming
            closed_ts = df["ts"].iloc[-1]
            if self.last_candle.get(s) == closed_ts:
                continue
            self.last_candle[s] = closed_ts
            if s in positions:
                continue
            df = self.strat.prepare(df).reset_index(drop=True)
            sig = self.strat.signal_at(df, len(df) - 1)
            if not sig:
                continue
            ok, why = self.risk.can_open(equity, len(positions))
            if not ok:
                log.info("signal %s %s skipped: %s", sig.side, s, why)
                continue
            qty = self.risk.size(equity, sig.entry, sig.stop)
            try:
                self.broker.open(s, sig, qty)
                positions = self.broker.positions()
                notify(f"[{self.mode}] OPEN {sig.side.upper()} {s} qty={qty:.6f} entry≈{sig.entry:.4f} "
                       f"SL={sig.stop:.4f} TP={sig.take_profit:.4f} | {sig.reason}")
            except Exception as e:
                notify(f"[{self.mode}] order failed {s}: {e}")

        log.info("equity=%.2f USDT open=%s", equity, list(positions))

    def run(self):
        notify(f"Bot started in {self.mode.upper()} mode on {self.cfg['exchange']} {self.cfg['symbols']}")
        backoff = 5
        while True:
            try:
                self.step()
                backoff = 5
                time.sleep(self.cfg["poll_seconds"])
            except KeyboardInterrupt:
                notify("Bot stopped by user")
                return
            except Exception as e:
                log.exception("loop error")
                notify(f"error: {e} — retrying in {backoff}s")
                time.sleep(backoff)
                backoff = min(backoff * 2, 300)
