import asyncio
import copy
import os
import sys

import pytest
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from agents.analyst import AnalystAgent  # noqa: E402
from agents.common import TokenStats  # noqa: E402
from agents.copy_trader import CopyTradeAgent  # noqa: E402
from agents.narrative import NarrativeResult  # noqa: E402
from agents.positions import PositionBook  # noqa: E402
from agents.swarm import Swarm  # noqa: E402

BASE = yaml.safe_load(open(os.path.join(os.path.dirname(__file__), "..", "config.yaml"), encoding="utf-8"))
DEV, MINT = "DevWallet111", "Mint111pump"


class Curve:
    """Simulated pump.fun bonding curve producing PumpPortal-shaped messages."""

    def __init__(self, mint=MINT):
        self.mint, self.vs, self.vt, self.bal = mint, 30.0, 1_073_000_000.0, {}

    def _msg(self, tx, who, sol, tokens):
        return {"signature": "x", "mint": self.mint, "traderPublicKey": who, "txType": tx,
                "solAmount": sol, "tokenAmount": tokens, "newTokenBalance": self.bal.get(who, 0),
                "vSolInBondingCurve": self.vs, "vTokensInBondingCurve": self.vt,
                "marketCapSol": self.vs / self.vt * 1e9}

    def buy(self, who, sol):
        k = self.vs * self.vt
        tokens = self.vt - k / (self.vs + sol)
        self.vs, self.vt = self.vs + sol, self.vt - tokens
        self.bal[who] = self.bal.get(who, 0) + tokens
        return self._msg("buy", who, sol, tokens)

    def sell(self, who, frac=1.0):
        tokens = self.bal.get(who, 0) * frac
        k = self.vs * self.vt
        sol = self.vs - k / (self.vt + tokens)
        self.vs, self.vt = self.vs - sol, self.vt + tokens
        self.bal[who] = self.bal.get(who, 0) - tokens
        return self._msg("sell", who, sol, tokens)

    def create(self, name="Grok Cat", symbol="GCAT", dev_buy=0.5):
        m = self.buy(DEV, dev_buy)
        m.update(txType="create", name=name, symbol=symbol, uri="", initialBuy=m["tokenAmount"])
        return m


def cfg(**over):
    c = copy.deepcopy(BASE)
    c["analyst"]["observe_seconds"] = 0.2
    c["narrative"]["use_claude"] = False
    for path, v in over.items():
        a, b = path.split("__")
        c[a][b] = v
    return c


async def run_swarm(swarm, script):
    tasks = [asyncio.create_task(f()) for f in (swarm.on_new_tokens, swarm.on_trades,
                                                swarm.on_wallet_trades, swarm.on_own_trades)]
    try:
        await script()
    finally:
        for t in tasks:
            t.cancel()


def make(tmp_path, c):
    os.chdir(tmp_path)
    return Swarm(c, book=PositionBook(str(tmp_path / "pos.json")))


def test_buys_hot_coin_then_takes_profit(tmp_path):
    s = make(tmp_path, cfg())
    cv = Curve()

    async def script():
        s.feed.handle(cv.create())
        for i in range(20):
            s.feed.handle(cv.buy(f"buyer{i}", 1.0))
        await asyncio.sleep(0.4)                     # analyst decides after observe window
        assert MINT in s.book.open, "should have bought"
        for i in range(60):                          # strong pump -> take profits
            s.feed.handle(cv.buy(f"late{i}", 2.0))
        await asyncio.sleep(0.2)

    asyncio.run(run_swarm(s, script))
    pos = s.book.open.get(MINT)
    assert (pos and pos.tp_hit >= 1) or s.book.closed
    assert s.ex.balance > 0


def test_rejects_when_dev_dumps(tmp_path):
    s = make(tmp_path, cfg())
    cv = Curve()

    async def script():
        s.feed.handle(cv.create(dev_buy=1.0))
        for i in range(20):
            s.feed.handle(cv.buy(f"buyer{i}", 1.0))
        s.feed.handle(cv.sell(DEV))
        await asyncio.sleep(0.4)

    asyncio.run(run_swarm(s, script))
    assert not s.book.open


def test_rejects_low_volume(tmp_path):
    s = make(tmp_path, cfg())
    cv = Curve()

    async def script():
        s.feed.handle(cv.create())
        for i in range(3):
            s.feed.handle(cv.buy(f"b{i}", 0.1))
        await asyncio.sleep(0.4)

    asyncio.run(run_swarm(s, script))
    assert not s.book.open


def test_stop_loss_after_dump(tmp_path):
    s = make(tmp_path, cfg())
    cv = Curve()

    async def script():
        s.feed.handle(cv.create())
        for i in range(20):
            s.feed.handle(cv.buy(f"buyer{i}", 1.0))
        await asyncio.sleep(0.4)
        assert MINT in s.book.open
        for i in range(20):
            s.feed.handle(cv.sell(f"buyer{i}"))
        await asyncio.sleep(0.2)

    asyncio.run(run_swarm(s, script))
    assert not s.book.open and s.book.closed[0]["pnl_sol"] < 0


def test_copy_trade_follows_buy_and_sell(tmp_path):
    w = "SmartWallet999"
    c = cfg(copy__wallets=[w])
    c["sources"]["new_tokens"] = False
    s = make(tmp_path, c)
    s.copy.c["min_wallet_buy_sol"] = 0.5
    cv = Curve()
    for i in range(8):
        cv.buy(f"early{i}", 1.0)

    async def script():
        s.feed.handle(cv.buy(w, 2.0))
        await asyncio.sleep(3.3)
        assert MINT in s.book.open and s.book.open[MINT].source == f"copy:{w}"
        s.feed.handle(cv.sell(w))
        await asyncio.sleep(0.2)

    asyncio.run(run_swarm(s, script))
    assert not s.book.open
    assert s.book.closed[0]["reason"].startswith("copied wallet")


def test_wallet_gets_paused_after_losses():
    c = cfg(copy__wallets=["W"])
    ct = CopyTradeAgent(c)
    for n in range(3):
        m = f"m{n}"
        ct.record({"traderPublicKey": "W", "mint": m, "txType": "buy", "solAmount": 1})
        ct.record({"traderPublicKey": "W", "mint": m, "txType": "sell", "solAmount": 0.5, "newTokenBalance": 0})
    assert not ct.is_active("W")[0]


def test_narrative_bonus_and_red_flags():
    assert NarrativeResult(matched=["ai"]).bonus(15) == 15
    assert NarrativeResult(claude={"fits_trending_narrative": True, "hype_score": 8, "red_flags": []}).bonus(15) == 12
    assert NarrativeResult(claude={"fits_trending_narrative": True, "hype_score": 9,
                                   "red_flags": ["impersonates a real project"]}).bonus(15) == -15


def test_whale_concentration_rejected():
    a = AnalystAgent(cfg())
    cv = Curve()
    t = TokenStats(mint=MINT)
    t.apply(cv.create())
    for i in range(15):
        t.apply(cv.buy(f"b{i}", 0.6))
    t.apply(cv.buy("whale", 25))
    v = a.evaluate(t)
    assert not v.ok and any("whale" in r for r in v.reasons)


def test_claude_narrative_parsing_and_refusal(monkeypatch):
    from types import SimpleNamespace as NS

    from agents.narrative import NarrativeAgent

    calls = {}

    class FakeMessages:
        def __init__(self, stop, text):
            self.stop, self.text = stop, text

        async def create(self, **kw):
            calls.update(kw)
            return NS(stop_reason=self.stop, content=[NS(type="thinking"), NS(type="text", text=self.text)])

    agent = NarrativeAgent(cfg())
    good = '{"fits_trending_narrative": true, "narrative": "AI agents", "hype_score": 7, "red_flags": [], "reason": "x"}'
    agent.client = NS(beta=NS(messages=FakeMessages("end_turn", good)))
    t = TokenStats(mint="m1", name="Agent Cat", symbol="ACAT")
    res = asyncio.run(agent.analyze(t))
    assert res.is_narrative and abs(res.bonus(15) - 10.5) < 1e-9
    assert calls["output_config"]["format"]["type"] == "json_schema"
    assert "<coin>" in calls["messages"][0]["content"]

    agent.client = NS(beta=NS(messages=FakeMessages("refusal", "")))
    res2 = asyncio.run(agent.analyze(TokenStats(mint="m2", name="Doge AI", symbol="DAI")))
    assert res2.claude is None and res2.matched == ["ai", "doge"] or set(res2.matched) == {"ai", "doge"}


def test_prefilters_skip_other_pools_and_big_dev_buys(tmp_path):
    s = make(tmp_path, cfg())

    async def script():
        bonk = Curve("BonkMint").create()
        bonk["pool"] = "bonk"
        s.feed.handle(bonk)
        s.feed.handle(Curve("DevHeavy").create(dev_buy=10))   # dev buys ~25% at launch
        await asyncio.sleep(0.05)

    asyncio.run(run_swarm(s, script))
    assert not s.pending and "BonkMint" not in s.tokens and "DevHeavy" not in s.tokens
