"""Multi-agent memecoin trading bot for Pump.fun (Solana).

  python main.py                          # paper / live according to config.yaml
  python main.py --i-understand-the-risk  # required for live mode
  Create a file named STOP in this folder to stop all new buys immediately.
"""
import argparse
import asyncio
import logging
import sys

import yaml
from dotenv import load_dotenv

from agents.swarm import Swarm


def main():
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--i-understand-the-risk", action="store_true", dest="accept_risk")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s",
                        handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler("bot.log", encoding="utf-8")])
    cfg = yaml.safe_load(open(a.config, encoding="utf-8"))
    if cfg["mode"] == "live" and not a.accept_risk:
        sys.exit("LIVE mode uses REAL SOL. Re-run with --i-understand-the-risk if you are sure.")
    try:
        asyncio.run(Swarm(cfg).run())
    except KeyboardInterrupt:
        print("stopped")


if __name__ == "__main__":
    main()
