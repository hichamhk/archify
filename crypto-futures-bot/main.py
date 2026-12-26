"""Crypto futures trading bot.

  python main.py run                      # paper / demo / live according to config.yaml
  python main.py backtest --days 90       # test the strategy on historical data
  python main.py backtest --csv data.csv  # backtest on your own OHLCV csv (ts,open,high,low,close,volume)
"""
import argparse
import logging
import sys

import pandas as pd
import yaml
from dotenv import load_dotenv

from bot.backtest import run_backtest


def main():
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["run", "backtest"])
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--symbol")
    ap.add_argument("--csv")
    ap.add_argument("--i-understand-the-risk", action="store_true", dest="accept_risk")
    a = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler("bot.log")])
    cfg = yaml.safe_load(open(a.config))

    if a.command == "backtest":
        if a.csv:
            df = pd.read_csv(a.csv)
            df["ts"] = pd.to_datetime(df["ts"], utc=True, unit="ms" if df["ts"].dtype != object else None)
            symbols = [a.csv]
        else:
            from bot.exchange import fetch_history, make_exchange
            ex = make_exchange(cfg["exchange"], "paper")
            symbols = [a.symbol] if a.symbol else cfg["symbols"]
        for s in symbols:
            data = df if a.csv else fetch_history(ex, s, cfg["timeframe"], a.days)
            r = run_backtest(data, cfg["strategy"], cfg["risk"], cfg["paper"]["starting_balance"])
            r.pop("trade_list")
            print(f"\n=== {s} {cfg['timeframe']} ===")
            for k, v in r.items():
                print(f"  {k:18} {v}")
        return

    if cfg["mode"] == "live" and not a.accept_risk:
        sys.exit("LIVE mode uses REAL money. Re-run with --i-understand-the-risk if you are sure.")
    from bot.trader import Trader
    Trader(cfg).run()


if __name__ == "__main__":
    main()
