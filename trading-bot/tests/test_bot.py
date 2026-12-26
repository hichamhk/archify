import tempfile
import unittest
from dataclasses import replace

from bot.agents import RiskManager
from bot.broker import PaperBroker
from bot.config import Config
from bot.engine import Engine
from bot.models import Safety, Snapshot
from bot.report import summarise
from bot.simulated import SimulatedMarket
from bot.sources import SOL, SourceError, parse_pairs, parse_safety
from bot.store import Store

T0 = 1_800_000_000.0


class FakeMarket:
    def __init__(self):
        self.coin = Snapshot("M", "M", 1.0, 200_000, 1e6, 2e5, 200, 100, 20, 1, T0 - 86400)
        self.safe = Safety(6, False, False, False, 10)
        self.down = self.gone = self.no_route = False

    def discover(self):
        return ["M"], []

    def snapshots(self, mints):
        if self.down:
            raise SourceError("down")
        return {} if self.gone else {"M": self.coin}

    def safety(self, mint):
        return self.safe

    def sell_impact_pct(self, *a):
        if self.no_route:
            raise SourceError("no route")
        return .1


class BotTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir, self.market = tmp.name, FakeMarket()

    def engine(self, market=None, **cfg):
        return Engine(Config(**cfg), market or self.market, Store(self.dir), T0, log=lambda *_: 0)

    def opened(self):
        e = self.engine()
        e.tick(T0)
        self.assertIn("M", e.state.positions)
        return e

    def test_buy_size_and_restart(self):
        e = self.opened()
        self.assertAlmostEqual(e.state.cash, 980)
        self.assertEqual(self.engine().state, e.state)

    def test_round_trip_costs_money(self):
        b = PaperBroker(Config())
        self.assertLess(b.sell(b.buy(20, 1, 2e5), 1, 2e5), 19.4)

    def test_unsafe_tokens_rejected(self):
        for safe in (Safety(6, True, False, False, 10), Safety(6, False, True, False, 10),
                     Safety(6, False, False, True, 10), Safety(6, False, False, False, 50),
                     Safety(6, False, False, False, 10, ["LP unlocked"])):
            self.market.safe = safe
            e = self.engine()
            e.tick(T0)
            self.assertFalse(e.state.positions, safe)

    def test_pump_coins_use_own_thresholds_and_half_size(self):
        coin = self.market.coin
        coin.liquidity, coin.created_at, coin.has_social = 30_000, T0 - 2 * 3600, True
        coin.change_h1, coin.buys_h1, coin.sells_h1 = 30, 260, 100
        e = self.engine()
        e.tick(T0)
        self.assertFalse(e.state.positions)
        coin.is_pump = True
        e.tick(T0 + 3600)
        self.assertEqual(e.state.positions["M"].initial_cost, 10)

    def test_market_filter(self):
        e = self.engine()
        self.assertEqual(e.analyst.screen(self.market.coin, T0), "")
        for field, value, reason in (
                ("volume_h1", 500, "tiny trades"), ("fdv", 9e7, "valuation"),
                ("change_h6", -70, "crashing"), ("sells_h1", 3, "almost no sells"),
                ("change_h1", 300, "already pumped")):
            coin = replace(self.market.coin, **{field: value})
            self.assertIn(reason, e.analyst.screen(coin, T0))
        self.assertIn("Pump.fun", self.engine(universe="pump").analyst.screen(self.market.coin, T0))

    def test_unverifiable_sell_route_rejected(self):
        self.market.no_route = True
        e = self.engine()
        e.tick(T0)
        self.assertFalse(e.state.positions)

    def test_stop_loss_and_cooldown(self):
        e = self.opened()
        self.market.coin.price = .6  # a deep dip must not shake us out
        e.tick(T0 + 100)
        self.assertIn("M", e.state.positions)
        self.market.coin.price = .5
        e.tick(T0 + 200)
        self.assertFalse(e.state.positions)
        self.assertEqual(e.store.trades()[0]["reason"], "stop loss")
        self.market.coin.price = 1
        e.tick(T0 + 7200)
        self.assertFalse(e.state.positions)

    def test_take_profit_then_trailing(self):
        e = self.opened()
        self.market.coin.price = 1.5
        e.tick(T0 + 15)
        self.assertTrue(e.state.positions["M"].took_profit)
        self.market.coin.price = 1.25
        e.tick(T0 + 30)
        trade, = e.store.trades()
        self.assertEqual(trade["reason"], "trailing stop")
        self.assertAlmostEqual(e.state.cash, 1000 + trade["pnl"])
        self.assertGreater(trade["pnl"], 0)

    def test_price_glitch_needs_confirmation(self):
        e = self.opened()
        self.market.coin.price = 50
        e.tick(T0 + 15)
        self.assertEqual(e.state.cash, 980)
        self.market.coin.price = 1
        e.tick(T0 + 30)
        self.assertFalse(e.state.positions["M"].took_profit)
        self.market.coin.price = 50
        e.tick(T0 + 45)
        e.tick(T0 + 60)
        self.assertTrue(e.state.positions["M"].took_profit)

    def test_outage_keeps_position_but_vanished_pool_is_total_loss(self):
        e = self.opened()
        self.market.down = True
        e.tick(T0 + 3600)
        self.assertIn("M", e.state.positions)
        self.market.down, self.market.gone = False, True
        e.tick(T0 + 3615)
        e.tick(T0 + 3615 + 600)
        self.assertAlmostEqual(e.store.trades()[0]["pnl"], -20)

    def test_loss_floor_holds_under_constant_rugs(self):
        """Even at absurd rug rates and sizing, cash stays above the 15% floor."""
        halted = 0
        for seed in range(12):
            with tempfile.TemporaryDirectory() as tmp:
                cfg = Config(max_open_positions=20, position_pct=.04, pump_position_pct=.04, daily_loss_pct=.99)
                market, now = SimulatedMarket(seed, rug_rate=.02), T0
                market.advance(now)
                store = Store(tmp)
                store.save = lambda state: None  # disk syncs only slow this test down
                e = Engine(cfg, market, store, now, log=lambda *_: 0)
                for _ in range(1500):
                    now += 60
                    market.advance(now)
                    e.tick(now)
                    self.assertGreaterEqual(e.state.cash, RiskManager(cfg).floor(e.state) - 1e-6)
                    self.assertGreaterEqual(e.equity(), 850 - 1e-6)
                halted += bool(e.state.halted)
        self.assertGreater(halted, 0)

    def test_daily_limit(self):
        e = self.engine()
        e.state.day, e.state.day_pnl = int(T0 // 86400), -60
        e.tick(T0)
        self.assertFalse(e.state.positions)

    def test_live_mode_and_bad_config_refused(self):
        for bad in ({"mode": "live"}, {"stop_loss_pct": 10}, {"max_loss_pct": 0}):
            with self.assertRaises(ValueError):
                Config(**bad)

    def test_parsers(self):
        def pair(liq, quote=SOL):
            return {"baseToken": {"address": "A", "symbol": "A"}, "quoteToken": {"address": quote},
                    "priceUsd": "2", "liquidity": {"usd": liq}, "pairCreatedAt": 1000}
        self.assertEqual(parse_pairs([pair(5), pair(9), pair(99, "FAKE")])["A"].liquidity, 9)
        with self.assertRaises(KeyError):
            parse_safety({"token": {"decimals": 6}})

    def test_report_not_ready_early(self):
        e = self.engine()
        r = summarise([{"pnl": 5}], e.state, 1005, 1000, T0 + 60)
        self.assertFalse(all(ok for _, ok in r["gate"]))


if __name__ == "__main__":
    unittest.main()
