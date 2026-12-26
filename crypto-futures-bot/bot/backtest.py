"""Simple, honest backtester: signal on closed candle, entry at next open, pessimistic SL/TP, fees included."""
import pandas as pd

from .risk import RiskManager
from .strategy import EmaTrendStrategy


def run_backtest(df: pd.DataFrame, strat_cfg: dict, risk_cfg: dict, balance: float = 1000.0) -> dict:
    strat, risk = EmaTrendStrategy(strat_cfg), RiskManager(risk_cfg)
    df = strat.prepare(df).reset_index(drop=True)
    fee = risk_cfg["fee_pct"] / 100
    equity, peak, max_dd = balance, balance, 0.0
    pos, trades, curve = None, [], []

    for i in range(len(df) - 1):
        row = df.iloc[i]
        if pos:
            long_ = pos["side"] == "long"
            hit_stop = row["low"] <= pos["stop"] if long_ else row["high"] >= pos["stop"]
            hit_tp = row["high"] >= pos["tp"] if long_ else row["low"] <= pos["tp"]
            if hit_stop or hit_tp:
                px = pos["stop"] if hit_stop else pos["tp"]
                pnl = ((px - pos["entry"]) if long_ else (pos["entry"] - px)) * pos["qty"]
                pnl -= (pos["entry"] + px) * pos["qty"] * fee
                equity += pnl
                trades.append({**pos, "exit": px, "pnl": pnl, "exit_time": row.get("ts", i)})
                pos = None
        if pos is None:
            ok, _ = risk.can_open(equity, 0, now=row["ts"] if "ts" in df else None)
            sig = strat.signal_at(df, i) if ok else None
            if sig:
                nxt = float(df.iloc[i + 1]["open"])            # realistic fill
                shift = nxt - sig.entry
                stop, tp = sig.stop + shift, sig.take_profit + shift
                qty = risk.size(equity, nxt, stop)
                if qty > 0:
                    pos = {"side": sig.side, "entry": nxt, "stop": stop, "tp": tp, "qty": qty,
                           "entry_time": df.iloc[i + 1].get("ts", i + 1)}
        peak = max(peak, equity)
        max_dd = max(max_dd, (peak - equity) / peak * 100)
        curve.append(equity)

    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    gross_loss = -sum(t["pnl"] for t in losses)
    return {
        "trades": len(trades),
        "win_rate_pct": round(len(wins) / len(trades) * 100, 1) if trades else 0.0,
        "start_balance": balance,
        "end_balance": round(equity, 2),
        "return_pct": round((equity / balance - 1) * 100, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "profit_factor": round(sum(t["pnl"] for t in wins) / gross_loss, 2) if gross_loss else float("inf"),
        "trade_list": trades,
    }
