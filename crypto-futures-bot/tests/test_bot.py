import os
import sys

import numpy as np
import pandas as pd
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from bot.backtest import run_backtest  # noqa: E402
from bot.exchange import PaperBroker  # noqa: E402
from bot.risk import RiskManager  # noqa: E402
from bot.strategy import EmaTrendStrategy, Signal  # noqa: E402

CFG = yaml.safe_load(open(os.path.join(os.path.dirname(__file__), "..", "config.yaml")))


def synthetic(n=3000, seed=1):
    rng = np.random.default_rng(seed)
    trend = np.sin(np.linspace(0, 12, n)) * 0.002
    close = 30000 * np.exp(np.cumsum(trend + rng.normal(0, 0.004, n)))
    open_ = np.r_[close[0], close[:-1]]
    spread = np.abs(rng.normal(0, 0.003, n)) * close
    return pd.DataFrame({
        "ts": pd.date_range("2025-01-01", periods=n, freq="15min", tz="UTC"),
        "open": open_, "high": np.maximum(open_, close) + spread,
        "low": np.minimum(open_, close) - spread, "close": close, "volume": 1.0})


def test_position_size_respects_risk_and_cap():
    r = RiskManager(CFG["risk"])
    qty = r.size(1000, 100, 98)                     # 1% of 1000 = 10$ risk / 2$ per unit = 5
    assert abs(qty - 5) < 1e-9
    qty = r.size(1000, 100, 99.99)                  # tiny stop -> capped by max_position_pct*leverage
    assert qty * 100 <= 1000 * 0.30 * 3 + 1e-6


def test_daily_loss_limit_halts():
    r = RiskManager(CFG["risk"])
    assert r.can_open(1000, 0)[0]
    assert not r.can_open(950, 0)[0]                # -5% > 4% limit


def test_strategy_produces_valid_signals():
    s = EmaTrendStrategy(CFG["strategy"])
    df = s.prepare(synthetic())
    sigs = [x for i in range(len(df)) if (x := s.signal_at(df, i))]
    assert sigs
    for x in sigs:
        if x.side == "long":
            assert x.stop < x.entry < x.take_profit
        else:
            assert x.take_profit < x.entry < x.stop


def test_backtest_runs():
    r = run_backtest(synthetic(), CFG["strategy"], CFG["risk"], 1000)
    assert r["trades"] > 0 and r["end_balance"] > 0 and 0 <= r["max_drawdown_pct"] <= 100


def test_paper_broker_stop_loss(tmp_path):
    b = PaperBroker(1000, 0.05, 3, state_file=str(tmp_path / "s.json"))
    b.open("BTC", Signal("long", 100, 98, 104, "t"), 5)
    assert b.check_exits("BTC", 101, 99) is None
    px, reason, pnl = b.check_exits("BTC", 99, 97.5)
    assert reason == "stop" and pnl < 0 and not b.positions()


def test_trader_loop_paper_with_fake_exchange(tmp_path, monkeypatch):
    import bot.trader as tr

    data = synthetic(3000)

    class FakeEx:
        i = 400
        def fetch_ticker(self, s): return {"last": float(data["close"].iloc[self.i])}
        def fetch_ohlcv(self, s, tf, since=None, limit=500):
            d = data.iloc[max(0, self.i - limit + 1): self.i + 1]
            return [[int(t.timestamp() * 1000), o, h, l, c, v] for t, o, h, l, c, v in d.itertuples(index=False)]

    fake = FakeEx()
    monkeypatch.setattr(tr, "make_exchange", lambda n, m: fake)
    monkeypatch.chdir(tmp_path)
    cfg = {**CFG, "mode": "paper", "symbols": ["BTC/USDT:USDT"]}
    t = tr.Trader(cfg)
    for k in range(400, 3000):
        fake.i = k
        t.step()
    hist = t.broker.state["history"]
    assert hist, "expected at least one closed paper trade"
    assert t.broker.equity() > 0
