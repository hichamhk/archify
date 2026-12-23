import argparse
import tempfile
import time

from .config import load
from .engine import Engine
from .report import render, summarise
from .simulated import SimulatedMarket
from .sources import LiveMarket
from .store import Store


def show(engine, now):
    print("\n" + render(summarise(engine.store.trades(), engine.state, engine.equity(),
                                  engine.cfg.starting_cash, now)))


def main():
    ap = argparse.ArgumentParser(prog="python -m bot", description="Solana paper-trading bot")
    ap.add_argument("command", choices=["run", "report", "demo"])
    ap.add_argument("--config", help="path to a JSON settings file")
    ap.add_argument("--ticks", type=int, default=0, help="run: stop after this many cycles")
    ap.add_argument("--seed", type=int, default=1, help="demo: random seed")
    args = ap.parse_args()
    cfg = load(args.config)

    if args.command == "demo":
        print("DEMO: invented prices, only to exercise the bot.\n")
        with tempfile.TemporaryDirectory() as tmp:
            now, market = 1_800_000_000.0, SimulatedMarket(args.seed)
            market.advance(now)
            engine = Engine(cfg, market, Store(tmp), now)
            for _ in range(3 * 24 * 60):
                now += 60
                market.advance(now)
                engine.tick(now)
            show(engine, now)
        return

    engine = Engine(cfg, LiveMarket(cfg), Store(cfg.data_dir), time.time())
    if args.command == "report":
        show(engine, time.time())
        return
    print("PAPER MODE: real prices, virtual money. Ctrl+C to stop.")
    done = 0
    try:
        while True:
            engine.tick(time.time())
            done += 1
            if args.ticks and done >= args.ticks:
                break
            time.sleep(cfg.poll_seconds)
    except KeyboardInterrupt:
        pass
    show(engine, time.time())


if __name__ == "__main__":
    main()
