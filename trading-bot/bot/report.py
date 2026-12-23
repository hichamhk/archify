"""Performance summary, and the gate that says whether real money is even worth discussing."""
import random


def summarise(trades, state, equity, start_cash, now):
    pnl = [t["pnl"] for t in trades]
    wins, losses = sum(x for x in pnl if x > 0), -sum(x for x in pnl if x < 0)
    n, days = len(pnl), (now - state.started_at) / 86400
    low = 0.0
    if n:
        rng = random.Random(1)
        means = sorted(sum(rng.choices(pnl, k=n)) / n for _ in range(1000))
        low = means[50]  # 95% one-sided lower bound
    without_best = sum(sorted(pnl)[:-max(1, n // 50)]) if n else 0
    gate = [
        ("200+ closed trades", n >= 200),
        ("21+ days", days >= 21),
        ("profit factor above 1.3", wins > 1.3 * losses),
        ("average profit is statistically above zero", low > 0),
        ("still profitable without the best 2% of trades", without_best > 0),
        ("max drawdown below 15%", n > 0 and state.max_drawdown < .15),
    ]
    return {
        "days": days, "trades": n, "equity": equity, "return": equity / start_cash - 1,
        "win_rate": sum(x > 0 for x in pnl) / n if n else 0,
        "profit_factor": wins / losses if losses else (float("inf") if wins else 0),
        "average_pnl": sum(pnl) / n if n else 0,
        "worst": min(pnl, default=0), "max_drawdown": state.max_drawdown,
        "halted": state.halted, "open": len(state.positions), "gate": gate}


def render(r):
    lines = [
        f"Days running     {r['days']:.1f}",
        f"Equity           ${r['equity']:.2f} ({r['return']:+.2%})",
        f"Closed / open    {r['trades']} / {r['open']}",
        f"Win rate         {r['win_rate']:.1%}",
        f"Profit factor    {r['profit_factor']:.2f}",
        f"Average trade    ${r['average_pnl']:+.3f}",
        f"Worst trade      ${r['worst']:+.2f}",
        f"Max drawdown     {r['max_drawdown']:.2%}",
        f"Halted           {r['halted'] or 'no'}", "", "Ready to consider real money?"]
    lines += [f"  [{'x' if ok else ' '}] {name}" for name, ok in r["gate"]]
    ready = all(ok for _, ok in r["gate"])
    lines.append("  => " + ("All checks passed (not a guarantee)." if ready else "NOT YET."))
    return "\n".join(lines)
