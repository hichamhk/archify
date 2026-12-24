import argparse
import tempfile
import time
from collections import Counter

from .agents import Analyst
from .config import load
from .engine import Engine
from .report import render, summarise
from .simulated import SimulatedMarket
from .sources import LiveMarket
from .store import Store


def show(engine, now):
    print("\n" + render(summarise(engine.store.trades(), engine.state, engine.equity(),
                                  engine.cfg.starting_cash, now)))


def scan(cfg):
    """Rank what is on the market right now. Buys nothing and touches no saved state."""
    market, now = LiveMarket(cfg), time.time()
    analyst = Analyst(cfg, market)
    mints, errors = market.discover(every_feed=True)
    snaps = sorted(market.snapshots(mints).values(), key=analyst.score, reverse=True)
    passed, rejected = [], Counter()
    for s in snaps:
        reason = analyst.screen(s, now)
        if reason:
            rejected[reason] += 1
        else:
            passed.append(s)
    print(f"{len(mints)} found, {len(snaps)} with usable data, {len(passed)} passed the market filter\n")
    for s in passed[:10]:
        pct = cfg.pump_position_pct if s.is_pump else cfg.position_pct
        ok, _, reason = analyst.analyse(s, cfg.starting_cash * pct, now)
        print(f"{'BUY ' if ok else 'SKIP'} {analyst.score(s):5.1f}  {s.symbol:<12} "
              f"{'pump' if s.is_pump else '    '}  liq ${s.liquidity:>10,.0f}  "
              f"1h {s.change_h1:+6.1f}%  {reason}\n     {s.mint}")
    print("\nRejected: " + ", ".join(f"{r} ({n})" for r, n in rejected.most_common()))
    for e in errors:
        print("Feed problem:", e)


def main():
    ap = argparse.ArgumentParser(prog="python -m bot", description="Solana paper-trading bot")
    ap.add_argument("command", choices=["run", "scan", "report", "demo"])
    ap.add_argument("--config", help="path to a JSON settings file")
    ap.add_argument("--ticks", type=int, default=0, help="run: stop after this many cycles")
    ap.add_argument("--seed", type=int, default=1, help="demo: random seed")
    args = ap.parse_args()
    cfg = load(args.config)

    if args.command == "scan":
        scan(cfg)
        return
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
