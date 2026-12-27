import os
import tempfile
import unittest

from bot.config import Config
from bot.sources import SOL
from bot.wallets import Book, Tracker, parse_swaps, parse_wallets, popular


def tx(sol=0.0, token=0.0, wsol=0.0, err=None):
    def bal(mint, amount):
        return {"owner": "W", "mint": mint, "uiTokenAmount": {"uiAmountString": str(amount)}}
    return {"transaction": {"message": {"accountKeys": [{"pubkey": "W"}, {"pubkey": "P"}]}},
            "meta": {"err": err, "fee": 5000, "preBalances": [10**10, 0],
                     "postBalances": [10**10 + round(sol * 1e9) - 5000, 0],
                     "preTokenBalances": [bal("M", 100), bal(SOL, 5)],
                     "postTokenBalances": [bal("M", 100 + token), bal(SOL, 5 + wsol)]}}


class WalletTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def test_parse_swaps(self):
        self.assertEqual(parse_swaps(tx(-1, 50), "W"), [("buy", "M", 50, 1, "SOL")])
        self.assertEqual(parse_swaps(tx(0, -50, 2), "W"), [("sell", "M", 50, 2, "SOL")])
        self.assertEqual(parse_swaps(tx(-.002, 50), "W"), [])  # airdrop plus rent
        self.assertEqual(parse_swaps(tx(-1, 50, err="x"), "W"), [])
        self.assertEqual(parse_swaps(None, "W"), [])

    def test_parse_wallets(self):
        text = f"Whale one, {SOL}\nhttps://pump.fun/profile/{SOL[:-1]}1\nnot an address\n" + "z" * 44
        got = parse_wallets(text)
        self.assertEqual(got[SOL], "Whale one")
        self.assertEqual(len(got), 2)

    def test_group_survives_reload_without_duplicates(self):
        path = os.path.join(self.dir, "w.json")
        self.assertEqual(Book(path).add("هشام واليت", {"A": "a", "B": "b"}), 2)
        self.assertEqual(Book(path).add("هشام واليت", {"B": "b2", "C": "c"}), 1)
        self.assertEqual(Book(path).members("هشام واليت"), {"A": "a", "B": "b2", "C": "c"})

    def test_only_new_trades_once_and_retry_when_not_ready(self):
        chain, ready = ["s1"], {"s2"}

        def call(method, params):
            if method == "getTransaction":
                return tx(-1, 50) if params[0] in ready else None
            until = params[1].get("until")
            new = chain[chain.index(until) + 1:] if until else chain
            return [{"signature": s, "blockTime": 1000} for s in reversed(new)]

        t = Tracker(Config(data_dir=self.dir), {"W": "whale"}, log=lambda *_: 0, call=call)
        self.assertEqual(t.poll(), [])
        chain.extend(["s2", "s3"])
        self.assertEqual([x["sig"] for x in t.poll()], ["s2"])
        ready.add("s3")
        self.assertEqual([x["sig"] for x in t.poll()], ["s3"])
        self.assertEqual(t.poll(), [])
        self.assertEqual(popular(t.trades_path, 2000), [("M", 1, 0)])


if __name__ == "__main__":
    unittest.main()
